"""Encrypted, verifiable local backups and safe restores."""

import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zlib
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import IO, Literal

_CHUNK_SIZE = 1024 * 1024
_MAX_MANIFEST_BYTES = 64 * 1024 * 1024
_MANIFEST_NAME = ".wikipulse-manifest.json"
_BACKUP_PREFIX = "wikipulse-backup-"
_OWN_BACKUP = re.compile(r"^wikipulse-backup-\d{8}T\d{6}Z-[0-9a-f]{12}\.gpg$")
_PARTIAL_BACKUP = re.compile(
    r"^\.wikipulse-backup-\d{8}T\d{6}Z-[0-9a-f]{12}\.gpg\.[A-Za-z0-9_]+\.tmp$"
)
_EXCLUDED_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("cache",),
    ("lab", "weights"),
    ("lab", "minilm"),
    ("backups",),
    ("deployments",),
    ("releases",),
    ("operations", "locks"),
)
_HEX = frozenset("0123456789abcdef")


class RecoveryError(ValueError):
    """Raised when a backup cannot be created, verified, or restored safely."""


@dataclass(frozen=True)
class _Entry:
    path: str
    kind: Literal["file", "dir"]
    mode: int
    size: int
    sha256: str | None


def _is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _validate_secret(secret: Path, data: Path | None = None) -> None:
    try:
        info = secret.lstat()
    except OSError as exc:
        raise RecoveryError("Passphrase file does not exist") from exc
    if not stat.S_ISREG(info.st_mode):
        raise RecoveryError("Passphrase file must be a regular file")
    if stat.S_IMODE(info.st_mode) & ~0o600:
        raise RecoveryError("Passphrase file must have mode 0600 or stricter")
    if data is not None and _is_within(secret.resolve(), data.resolve()):
        raise RecoveryError("Passphrase file must be outside the data directory")


def _is_excluded(parts: tuple[str, ...]) -> bool:
    if parts[-1].endswith(".lock"):
        return True
    return any(parts[: len(prefix)] == prefix for prefix in _EXCLUDED_PREFIXES)


def _hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def _walk(
    directory: Path,
    parts: tuple[str, ...],
    entries: list[_Entry],
    secret_id: tuple[int, int] | None = None,
) -> None:
    try:
        with os.scandir(directory) as scan:
            names = sorted(child.name for child in scan)
    except OSError as exc:
        raise RecoveryError(f"Cannot list data directory: {directory}") from exc
    for name in names:
        child_parts = (*parts, name)
        if _is_excluded(child_parts):
            continue
        if not parts and name == _MANIFEST_NAME:
            raise RecoveryError(f"Reserved backup manifest name in data: {name}")
        path = directory / name
        try:
            info = path.lstat()
        except OSError as exc:
            raise RecoveryError(f"Cannot inspect data entry: {path}") from exc
        if stat.S_ISLNK(info.st_mode):
            continue
        relative = PurePosixPath(*child_parts).as_posix()
        if stat.S_ISDIR(info.st_mode):
            entries.append(_Entry(relative, "dir", info.st_mode & 0o777, 0, None))
            _walk(path, child_parts, entries, secret_id)
        elif stat.S_ISREG(info.st_mode):
            if secret_id is not None and (info.st_dev, info.st_ino) == secret_id:
                raise RecoveryError("Passphrase file must be outside the data directory")
            try:
                size, digest = _hash_file(path)
            except OSError as exc:
                raise RecoveryError(f"Cannot read data file: {path}") from exc
            entries.append(_Entry(relative, "file", info.st_mode & 0o777, size, digest))


def _scan(data: Path, secret: Path | None = None) -> list[_Entry]:
    secret_id: tuple[int, int] | None = None
    if secret is not None:
        try:
            info = secret.lstat()
        except OSError as exc:
            raise RecoveryError("Passphrase file does not exist") from exc
        secret_id = (info.st_dev, info.st_ino)
    entries: list[_Entry] = []
    _walk(data, (), entries, secret_id)
    entries.sort(key=lambda entry: entry.path)
    return entries


def _manifest_bytes(entries: Sequence[_Entry]) -> bytes:
    rows: list[dict[str, object]] = [
        {
            "path": entry.path,
            "kind": entry.kind,
            "mode": entry.mode,
            "size": entry.size,
            "sha256": entry.sha256,
        }
        for entry in entries
    ]
    payload = {"format": 1, "entries": rows}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _validate_relative_path(path: str) -> None:
    if not path or "\x00" in path or "\\" in path or path.startswith("/"):
        raise RecoveryError(f"Unsafe path in backup: {path!r}")
    pure = PurePosixPath(path)
    if pure.is_absolute() or pure.as_posix() != path or path in (".", ".."):
        raise RecoveryError(f"Unsafe path in backup: {path!r}")
    if any(part in ("", ".", "..") for part in pure.parts):
        raise RecoveryError(f"Unsafe path in backup: {path!r}")
    if path == _MANIFEST_NAME or path.startswith(f"{_MANIFEST_NAME}/"):
        raise RecoveryError(f"Reserved path in backup: {path!r}")


def _is_sha256(value: str) -> bool:
    return len(value) == 64 and all(character in _HEX for character in value)


def _parse_manifest(payload: bytes) -> list[_Entry]:
    try:
        raw: object = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RecoveryError("Invalid backup manifest") from exc
    if not isinstance(raw, dict):
        raise RecoveryError("Invalid backup manifest")
    version = raw.get("format")
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        raise RecoveryError("Unsupported backup manifest version")
    rows = raw.get("entries")
    if not isinstance(rows, list):
        raise RecoveryError("Invalid backup manifest entries")
    entries: list[_Entry] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise RecoveryError("Invalid backup manifest entry")
        path = row.get("path")
        kind = row.get("kind")
        mode = row.get("mode")
        size = row.get("size")
        digest = row.get("sha256")
        if not isinstance(path, str) or not isinstance(kind, str):
            raise RecoveryError("Invalid backup manifest entry")
        if not isinstance(mode, int) or isinstance(mode, bool):
            raise RecoveryError("Invalid backup manifest mode")
        if not isinstance(size, int) or isinstance(size, bool):
            raise RecoveryError("Invalid backup manifest size")
        if not 0 <= mode <= 0o777 or size < 0:
            raise RecoveryError("Invalid backup manifest metadata")
        _validate_relative_path(path)
        if path in seen:
            raise RecoveryError(f"Duplicate path in backup manifest: {path}")
        if kind == "file":
            if not isinstance(digest, str) or not _is_sha256(digest):
                raise RecoveryError(f"Invalid digest for {path}")
            entry = _Entry(path, "file", mode, size, digest)
        elif kind == "dir":
            if size != 0 or digest is not None:
                raise RecoveryError(f"Invalid directory entry for {path}")
            entry = _Entry(path, "dir", mode, 0, None)
        else:
            raise RecoveryError(f"Unsupported entry kind for {path}")
        seen.add(path)
        entries.append(entry)
    by_path = {entry.path: entry for entry in entries}
    for entry in entries:
        if "/" in entry.path:
            parent = entry.path.rsplit("/", 1)[0]
            parent_entry = by_path.get(parent)
            if parent_entry is None or parent_entry.kind != "dir":
                raise RecoveryError(f"Missing parent directory for {entry.path}")
    return entries


def _read_manifest(archive: tarfile.TarFile, member: tarfile.TarInfo) -> list[_Entry]:
    if member.name != _MANIFEST_NAME or not member.isreg():
        raise RecoveryError("Backup archive is missing its manifest")
    if member.size > _MAX_MANIFEST_BYTES:
        raise RecoveryError("Backup manifest is too large")
    stream = archive.extractfile(member)
    if stream is None:
        raise RecoveryError("Backup manifest cannot be read")
    payload = stream.read()
    if len(payload) != member.size:
        raise RecoveryError("Truncated backup manifest")
    return _parse_manifest(payload)


def _private_mode(mode: int, *, directory: bool) -> int:
    writable = bool(mode & 0o222)
    if directory:
        return 0o700 if writable else 0o500
    executable = bool(mode & 0o111)
    base = 0o600 if writable else 0o400
    return base | (0o100 if executable else 0)


def _extract_path(root: Path, relative: str) -> Path:
    return root.joinpath(*PurePosixPath(relative).parts)


def _ensure_parent_dirs(root: Path, relative: str) -> None:
    current = root
    for part in PurePosixPath(relative).parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            current.mkdir(mode=0o700)
            current.chmod(0o700)
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise RecoveryError(f"Unsafe path in backup: {relative}")


def _mkdir_private(path: Path, relative: str) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        path.mkdir(mode=0o700)
        path.chmod(0o700)
        return
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise RecoveryError(f"Unsafe path in backup: {relative}")
    path.chmod(0o700)


def _check_member(member: tarfile.TarInfo, by_path: dict[str, _Entry], seen: set[str]) -> _Entry:
    if member.issym() or member.islnk():
        raise RecoveryError(f"Backup archive contains a link: {member.name!r}")
    if not (member.isreg() or member.isdir()):
        raise RecoveryError(f"Unsupported entry in backup archive: {member.name!r}")
    _validate_relative_path(member.name)
    entry = by_path.get(member.name)
    if entry is None:
        raise RecoveryError(f"Unexpected entry in backup archive: {member.name!r}")
    if member.name in seen:
        raise RecoveryError(f"Duplicate entry in backup archive: {member.name!r}")
    if entry.kind == "file":
        if not member.isreg() or member.size != entry.size:
            raise RecoveryError(f"Invalid file entry in backup archive: {member.name!r}")
    elif not member.isdir() or member.size != 0:
        raise RecoveryError(f"Invalid directory entry in backup archive: {member.name!r}")
    seen.add(member.name)
    return entry


def _copy_and_hash(source: IO[bytes], entry: _Entry, target: IO[bytes] | None) -> None:
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(_CHUNK_SIZE):
        digest.update(chunk)
        size += len(chunk)
        if target is not None:
            target.write(chunk)
    if size != entry.size:
        raise RecoveryError(f"Size mismatch for {entry.path}")
    if digest.hexdigest() != entry.sha256:
        raise RecoveryError(f"Digest mismatch for {entry.path}")


def _consume_archive(stream: IO[bytes], extract_root: Path | None) -> list[tuple[Path, int]]:
    dir_modes: list[tuple[Path, int]] = []
    try:
        with tarfile.open(fileobj=stream, mode="r|gz") as archive:
            members = iter(archive)
            manifest_member = next(members, None)
            if manifest_member is None:
                raise RecoveryError("Backup archive is empty")
            entries = _read_manifest(archive, manifest_member)
            by_path = {entry.path: entry for entry in entries}
            seen: set[str] = set()
            for member in members:
                entry = _check_member(member, by_path, seen)
                if entry.kind == "file":
                    source = archive.extractfile(member)
                    if source is None:
                        raise RecoveryError(f"Missing content for {entry.path}")
                    if extract_root is None:
                        _copy_and_hash(source, entry, None)
                        continue
                    _ensure_parent_dirs(extract_root, entry.path)
                    destination = _extract_path(extract_root, entry.path)
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                    descriptor = os.open(destination, flags, 0o600)
                    with os.fdopen(descriptor, "wb") as target:
                        _copy_and_hash(source, entry, target)
                    destination.chmod(_private_mode(entry.mode, directory=False))
                else:
                    if extract_root is None:
                        continue
                    _ensure_parent_dirs(extract_root, entry.path)
                    destination = _extract_path(extract_root, entry.path)
                    _mkdir_private(destination, entry.path)
                    dir_modes.append((destination, _private_mode(entry.mode, directory=True)))
            if len(seen) != len(by_path) or any(path not in seen for path in by_path):
                raise RecoveryError("Backup archive is missing entries")
    except RecoveryError:
        raise
    except (tarfile.TarError, EOFError, OSError, zlib.error) as exc:
        raise RecoveryError("Invalid backup archive") from exc
    return dir_modes


def _apply_dir_modes(dir_modes: Sequence[tuple[Path, int]]) -> None:
    for directory, mode in sorted(dir_modes, key=lambda item: len(item[0].parts), reverse=True):
        directory.chmod(mode)


def _gpg_base() -> list[str]:
    return [
        "gpg",
        "--batch",
        "--yes",
        "--no-tty",
        "--no-options",
        "--no-symkey-cache",
        "--pinentry-mode",
        "loopback",
    ]


def _start_encrypt(output: Path, secret: Path) -> subprocess.Popen[bytes]:
    command = [
        *_gpg_base(),
        "--symmetric",
        "--cipher-algo",
        "AES256",
        "--passphrase-file",
        str(secret),
        "--output",
        str(output),
    ]
    try:
        return subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        raise RecoveryError("GnuPG is not available") from exc


def _start_decrypt(archive: Path, secret: Path) -> subprocess.Popen[bytes]:
    command = [
        *_gpg_base(),
        "--decrypt",
        "--output",
        "-",
        "--passphrase-file",
        str(secret),
        str(archive),
    ]
    try:
        return subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        raise RecoveryError("GnuPG is not available") from exc


def _terminate(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        with contextlib.suppress(OSError):
            process.kill()
    process.wait()


def _close_streams(process: subprocess.Popen[bytes]) -> None:
    for pipe in (process.stdin, process.stdout, process.stderr):
        if pipe is not None and not pipe.closed:
            with contextlib.suppress(OSError):
                pipe.close()


def _write_encrypted_archive(
    entries: Sequence[_Entry], data: Path, output: Path, secret: Path
) -> None:
    process = _start_encrypt(output, secret)
    if process.stdin is None:
        _terminate(process)
        _close_streams(process)
        raise RecoveryError("GnuPG pipe is unavailable")
    stdin = process.stdin
    failure: BaseException | None = None
    try:
        manifest = _manifest_bytes(entries)
        with tarfile.open(fileobj=stdin, mode="w|gz") as archive:
            info = tarfile.TarInfo(_MANIFEST_NAME)
            info.type = tarfile.REGTYPE
            info.mode = 0o600
            info.size = len(manifest)
            archive.addfile(info, io.BytesIO(manifest))
            for entry in entries:
                item = tarfile.TarInfo(entry.path)
                item.mode = entry.mode
                item.mtime = 0
                item.uid = 0
                item.gid = 0
                item.uname = ""
                item.gname = ""
                if entry.kind == "dir":
                    item.type = tarfile.DIRTYPE
                    item.size = 0
                    archive.addfile(item)
                else:
                    item.type = tarfile.REGTYPE
                    item.size = entry.size
                    with (data / entry.path).open("rb") as stream:
                        archive.addfile(item, stream)
    except BaseException as exc:
        failure = exc
    if not stdin.closed:
        with contextlib.suppress(OSError):
            stdin.close()
    code = process.wait()
    _close_streams(process)
    if code != 0:
        # Child diagnostics can include private paths or secrets. Report only the exit code.
        raise RecoveryError(f"GnuPG encryption failed (exit {code})") from failure
    if isinstance(failure, OSError):
        raise RecoveryError("Backup creation failed") from failure
    if failure is not None:
        raise failure


def _finish_decrypt(process: subprocess.Popen[bytes]) -> None:
    if process.stdout is not None:
        while process.stdout.read(_CHUNK_SIZE):
            pass
    code = process.wait()
    if code != 0:
        raise RecoveryError(f"GnuPG decryption failed (exit {code})")


def _decrypt_archive(archive: Path, secret: Path, extract_root: Path | None) -> None:
    process = _start_decrypt(archive, secret)
    if process.stdout is None:
        _terminate(process)
        _close_streams(process)
        raise RecoveryError("GnuPG pipe is unavailable")
    stdout = process.stdout
    dir_modes: list[tuple[Path, int]] = []
    try:
        try:
            dir_modes = _consume_archive(stdout, extract_root)
        except RecoveryError as exc:
            try:
                _finish_decrypt(process)
            except RecoveryError as gpg_exc:
                raise gpg_exc from exc
            raise
        _finish_decrypt(process)
    except BaseException:
        if process.poll() is None:
            _terminate(process)
        raise
    finally:
        _close_streams(process)
    if extract_root is not None:
        _apply_dir_modes(dir_modes)


def _verify_archive(archive: Path, secret: Path) -> None:
    _decrypt_archive(archive, secret, None)


def _discard(root: Path) -> None:
    if not root.exists():
        return
    for current, _, filenames in os.walk(root):
        with contextlib.suppress(OSError):
            os.chmod(current, 0o700)
        for name in filenames:
            with contextlib.suppress(OSError):
                os.chmod(Path(current, name), 0o600)
    shutil.rmtree(root, ignore_errors=True)


def _backup_name() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{_BACKUP_PREFIX}{timestamp}-{secrets.token_hex(6)}.gpg"


def _remove_partial_archives(destination: Path) -> None:
    for candidate in destination.iterdir():
        if _PARTIAL_BACKUP.fullmatch(candidate.name) is None:
            continue
        try:
            info = candidate.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        with contextlib.suppress(OSError):
            candidate.unlink()


@contextmanager
def _destination_lock(destination: Path) -> Generator[None]:
    try:
        descriptor = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise RecoveryError(f"Backup destination is not a directory: {destination}") from exc
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def _prune(destination: Path, secret: Path, keep: int, new_archive: Path) -> None:
    owned: list[tuple[int, Path]] = []
    for candidate in destination.iterdir():
        if _OWN_BACKUP.fullmatch(candidate.name) is None or candidate == new_archive:
            continue
        try:
            info = candidate.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        owned.append((info.st_mtime_ns, candidate))
    if len(owned) < keep:
        return
    owned.sort(key=lambda item: (item[0], item[1].name), reverse=True)
    retained = 1
    for _, candidate in owned:
        try:
            _verify_archive(candidate, secret)
        except (RecoveryError, OSError):
            continue
        if retained < keep:
            retained += 1
            continue
        try:
            info = candidate.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        with contextlib.suppress(OSError):
            candidate.unlink()


def create(data: Path, destination: Path, secret: Path, *, keep: int = 7) -> Path:
    """Create a verified encrypted backup of data and return its path."""
    if isinstance(keep, bool) or not isinstance(keep, int) or keep < 1:
        raise RecoveryError("keep must be at least 1")
    if not data.is_dir():
        raise RecoveryError(f"Data directory does not exist: {data}")
    _validate_secret(secret, data)
    resolved_data = data.resolve()
    resolved_destination = destination.resolve()
    if _is_within(resolved_destination, resolved_data):
        raise RecoveryError("Backup destination must be outside the data directory")
    if destination.is_symlink():
        raise RecoveryError("Backup destination must not be a symbolic link")
    if destination.exists() and not destination.is_dir():
        raise RecoveryError(f"Backup destination is not a directory: {destination}")
    entries = _scan(data, secret)
    try:
        destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise RecoveryError(f"Cannot create backup destination: {destination}") from exc
    if destination.is_symlink() or not destination.is_dir():
        raise RecoveryError(f"Backup destination is not a directory: {destination}")
    with _destination_lock(destination):
        _remove_partial_archives(destination)
        archive = destination / _backup_name()
        while os.path.lexists(archive):
            archive = destination / _backup_name()
        try:
            descriptor, temp_name = tempfile.mkstemp(
                prefix=f".{archive.name}.", suffix=".tmp", dir=destination
            )
            os.close(descriptor)
        except OSError as exc:
            raise RecoveryError("Cannot create temporary backup file") from exc
        temp = Path(temp_name)
        try:
            temp.chmod(0o600)
            _write_encrypted_archive(entries, data, temp, secret)
            _verify_archive(temp, secret)
            temp.chmod(0o600)
            try:
                with temp.open("rb") as stream:
                    os.fsync(stream.fileno())
                os.replace(temp, archive)
                directory = os.open(destination, os.O_DIRECTORY | os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except OSError as exc:
                raise RecoveryError(f"Cannot store backup archive: {archive}") from exc
        except BaseException:
            with contextlib.suppress(OSError):
                temp.unlink(missing_ok=True)
            raise
        _prune(destination, secret, keep, archive)
        return archive


def restore(archive: Path, target: Path, secret: Path) -> None:
    """Restore an encrypted backup into a new target directory after verification."""
    if os.path.lexists(target):
        raise RecoveryError(f"Restore target already exists: {target}")
    try:
        archive_info = archive.lstat()
    except OSError as exc:
        raise RecoveryError(f"Backup archive does not exist: {archive}") from exc
    if stat.S_ISLNK(archive_info.st_mode):
        raise RecoveryError(f"Backup archive must not be a symlink: {archive}")
    if not stat.S_ISREG(archive_info.st_mode):
        raise RecoveryError(f"Backup archive is not a regular file: {archive}")
    _validate_secret(secret)
    if _is_within(secret.resolve(), target.resolve()):
        raise RecoveryError("Passphrase file must be outside the restored data directory")
    if os.path.lexists(target.parent) and not target.parent.is_dir():
        raise RecoveryError(f"Restore parent is not a directory: {target.parent}")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RecoveryError(f"Cannot create restore parent: {target.parent}") from exc
    try:
        temp_root = Path(
            tempfile.mkdtemp(prefix=f".{target.name or 'restore'}.restore-", dir=target.parent)
        )
    except OSError as exc:
        raise RecoveryError(f"Cannot create restore directory: {target.parent}") from exc
    try:
        _decrypt_archive(archive, secret, temp_root)
        if os.path.lexists(target):
            raise RecoveryError(f"Restore target already exists: {target}")
        os.rename(temp_root, target)
    except BaseException:
        _discard(temp_root)
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    restore_command = commands.add_parser("restore", help="Restore an encrypted backup.")
    restore_command.add_argument("archive", type=Path)
    restore_command.add_argument("target", type=Path)
    restore_command.add_argument("--secret", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Run the recovery command line interface."""
    args = _parser().parse_args(argv)
    if args.command == "restore":
        restore(args.archive, args.target, args.secret)


if __name__ == "__main__":
    main(sys.argv[1:])
