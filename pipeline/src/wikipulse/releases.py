"""Atomic static release publishing, integrity verification and rollback."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

RELEASES_DIR = "releases"
STATE_DIR = ".wikipulse-releases"
MANIFESTS_DIR = "manifests"
STAGING_DIR = "staging"
STAGE_PREFIX = "stage-"
LINK_TMP_PREFIX = ".wikipulse-link-"
MANIFEST_SCHEMA_VERSION = 1
RELEASE_ID = re.compile(r"^edition-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
PULSE_ID = re.compile(r"^(issued|replay)-(\d{4}-\d{2}-\d{2})$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
READ_CHUNK = 1024 * 1024
# Explicit public file contract for local serving, rollback and split hosting alike.
_PUBLIC_FILE = re.compile(
    r"(?:index|404)\.html|_headers|favicon\.svg|theme\.js|robots\.txt|(?:feed|sitemap)\.xml"
    r"|(?:accuracy|compare|history|pulse|status|[ade]/[a-z0-9-]+)/index\.html"
    r"|assets/[a-zA-Z0-9_-]+\.(?:js|css|woff2)"
    r"|data/(?:bootstrap\.js|(?:manifest|index|methods|models|status)\.json"
    r"|articles/[a-z0-9-]{1,2}/[a-z0-9-]+\.json|after/[a-z0-9-]+\.json|search/[a-z0-9-]{1,2}\.json"
    r"|(?:days|editions|timeline)/[0-9]{4}-[0-9]{2}-[0-9]{2}\.json|timeline/index\.json"
    r"|pulse/(?:(?:comparison|index|league)|(?:replay|(?:original/)?issued)-"
    r"[0-9]{4}-[0-9]{2}-[0-9]{2})\.json)"
)


class ReleaseError(ValueError):
    """A release cannot be staged, verified, switched or restored safely."""


@contextmanager
def _writer(root: Path) -> Iterator[None]:
    # CLI rollbacks must not compete with publication, pruning or crash recovery.
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ReleaseError("Another release operation is running") from exc
        yield
    finally:
        os.close(descriptor)


def publish(dist: Path, root: Path, *, keep: int = 3) -> str:
    """Stage and verify a static dist, then switch current and previous releases."""
    if isinstance(keep, bool) or not isinstance(keep, int) or keep < 1:
        raise ReleaseError("keep must be a positive integer")
    source = Path(dist)
    destination = Path(root)
    if destination.resolve().is_relative_to(source.resolve()):
        raise ReleaseError("Build releases outside the source tree")
    _ensure_root(destination)
    with _writer(destination):
        return _publish(source, destination, keep)


def _publish(source: Path, destination: Path, keep: int) -> str:
    _ensure_directory(destination / RELEASES_DIR, mode=0o755)
    state = _ensure_state(destination)
    staging = state / STAGING_DIR
    _recover_staging(staging)
    _recover_link_temps(destination)
    _recover_link_temps(state / MANIFESTS_DIR)
    _preflight_links(destination)

    release_id = f"edition-{uuid.uuid4()}"
    stage: Path | None = None
    try:
        stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=staging))
        os.chmod(stage, 0o700)
        _copy_source(source, stage)
        files = _tree_files(stage)
        _verify_static(stage, files)
        _make_public_readable(stage)
        target = destination / RELEASES_DIR / release_id
        try:
            stage.replace(target)
        except OSError as exc:
            raise ReleaseError(f"Cannot move staged release into place: {exc}") from exc
        stage = None
        try:
            _write_release_manifest(destination, release_id, files)
        except Exception:
            _remove_managed_release(destination, release_id)
            raise
        rollback_id = _find_valid_previous(destination, exclude=release_id)
        previous = _managed_link_id(destination, "previous")
        changed = rollback_id is not None and rollback_id != previous
        try:
            if changed:
                _atomic_symlink(destination / "previous", f"{RELEASES_DIR}/{rollback_id}")
            _atomic_symlink(destination / "current", f"{RELEASES_DIR}/{release_id}")
        except ReleaseError:
            _remove_managed_release(destination, release_id)
            if changed and _managed_link_id(destination, "previous") != previous:
                if previous is None:
                    _unlink(destination / "previous")
                else:
                    _atomic_symlink(destination / "previous", f"{RELEASES_DIR}/{previous}")
            raise
        _prune(
            destination,
            keep=keep,
            current_id=release_id,
            previous_id=rollback_id,
        )
        return release_id
    finally:
        if stage is not None:
            _remove_path(stage)


def rollback(root: Path) -> str:
    """Verify the previous release completely, then switch back to it."""
    destination = Path(root)
    if not _is_directory(destination):
        raise ReleaseError(f"Release root is not a directory: {destination}")
    with _writer(destination):
        _preflight_links(destination)
        previous_id = _required_link_id(destination, "previous")
        _verify_release(destination, previous_id)
        current_id = _managed_link_id(destination, "current")
        _atomic_symlink(destination / "current", f"{RELEASES_DIR}/{previous_id}")
        if current_id is not None and current_id != previous_id:
            _atomic_symlink(destination / "previous", f"{RELEASES_DIR}/{current_id}")
        return previous_id


def verify(folder: Path) -> None:
    """Verify the required static files, data manifest, pulse record and timeline."""
    base = _resolve_folder(Path(folder))
    _verify_static(base)


def _ensure_root(root: Path) -> None:
    if not root.exists():
        try:
            root.mkdir(parents=True)
        except OSError as exc:
            raise ReleaseError(f"Cannot create release root: {exc}") from exc
    if not _is_directory(root):
        raise ReleaseError(f"Release root is not a directory: {root}")


def _ensure_state(root: Path) -> Path:
    state = root / STATE_DIR
    _ensure_directory(state, mode=0o700)
    _ensure_directory(state / MANIFESTS_DIR, mode=0o700)
    _ensure_directory(state / STAGING_DIR, mode=0o700)
    return state


def _ensure_directory(path: Path, *, mode: int) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        try:
            path.mkdir(mode=mode)
        except OSError as exc:
            raise ReleaseError(f"Cannot create directory {path}: {exc}") from exc
        info = os.lstat(path)
    except OSError as exc:
        raise ReleaseError(f"Cannot inspect directory {path}: {exc}") from exc
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise ReleaseError(f"Expected a directory at {path}")
    if mode == 0o700:
        try:
            os.chmod(path, mode)
        except OSError as exc:
            raise ReleaseError(f"Cannot protect directory {path}: {exc}") from exc


def _is_directory(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)


def _recover_staging(staging: Path) -> None:
    try:
        with os.scandir(staging) as entries:
            names = sorted(entry.name for entry in entries)
    except OSError as exc:
        raise ReleaseError(f"Cannot scan staging directory: {exc}") from exc
    for name in names:
        if not name.startswith(STAGE_PREFIX):
            continue
        _remove_path(staging / name)


def _recover_link_temps(root: Path) -> None:
    try:
        with os.scandir(root) as entries:
            names = sorted(entry.name for entry in entries)
    except OSError as exc:
        raise ReleaseError(f"Cannot scan release root: {exc}") from exc
    for name in names:
        if not name.startswith(LINK_TMP_PREFIX):
            continue
        path = root / name
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISLNK(info.st_mode) or stat.S_ISREG(info.st_mode):
            _unlink(path)


def _preflight_links(root: Path) -> None:
    for name in ("current", "previous"):
        link = root / name
        try:
            info = os.lstat(link)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ReleaseError(f"Cannot inspect {name}: {exc}") from exc
        if not stat.S_ISLNK(info.st_mode) or _managed_link_id(root, name) is None:
            raise ReleaseError(f"Release link {name} is not a managed symlink")


def _copy_source(dist: Path, stage: Path) -> None:
    try:
        info = os.lstat(dist)
    except FileNotFoundError as exc:
        raise ReleaseError(f"Source dist does not exist: {dist}") from exc
    except OSError as exc:
        raise ReleaseError(f"Cannot inspect source dist: {exc}") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ReleaseError(f"Source dist must be a real directory: {dist}")

    stack: list[tuple[Path, Path]] = [(dist, stage)]
    while stack:
        source_dir, target_dir = stack.pop()
        try:
            with os.scandir(source_dir) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError as exc:
            raise ReleaseError(f"Cannot read source directory {source_dir}: {exc}") from exc
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                raise ReleaseError(f"Unexpected hidden source entry: {name}")
            if any(ord(character) < 0x20 for character in name) or "\\" in name:
                raise ReleaseError(f"Unsafe source entry name: {name}")
            try:
                source_stat = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise ReleaseError(f"Cannot inspect source entry {name}: {exc}") from exc
            source_path = Path(entry.path)
            target_path = target_dir / name
            if stat.S_ISLNK(source_stat.st_mode):
                raise ReleaseError(f"Source dist contains a symbolic link: {name}")
            if stat.S_ISDIR(source_stat.st_mode):
                os.mkdir(target_path, 0o700)
                stack.append((source_path, target_path))
            elif stat.S_ISREG(source_stat.st_mode):
                _check_public(source_path.relative_to(dist).as_posix(), source_stat)
                _copy_regular(source_path, target_path)
            else:
                raise ReleaseError(f"Source dist contains a non-regular entry: {name}")


def _copy_regular(source: Path, target: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(source, flags)
    except OSError as exc:
        raise ReleaseError(f"Cannot open source file {source.name}: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ReleaseError(f"Source entry is not a regular file: {source.name}")
        with os.fdopen(descriptor, "rb") as reader:
            descriptor = -1
            try:
                with target.open("xb") as writer:
                    shutil.copyfileobj(reader, writer, READ_CHUNK)
            except OSError as exc:
                raise ReleaseError(f"Cannot copy source file {source.name}: {exc}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    try:
        os.chmod(target, 0o644)
    except OSError as exc:
        raise ReleaseError(f"Cannot set permissions on {target.name}: {exc}") from exc


def _make_public_readable(folder: Path) -> None:
    try:
        os.chmod(folder, 0o755)  # noqa: S103 - public web root, not the private release store
        for directory, directories, names in os.walk(folder, followlinks=False):
            current = Path(directory)
            for name in directories:
                os.chmod(current / name, 0o755)  # noqa: S103 - read-only public routes
            for name in names:
                os.chmod(current / name, 0o644)
    except OSError as exc:
        raise ReleaseError(f"Cannot set release permissions: {exc}") from exc


def _resolve_folder(folder: Path) -> Path:
    try:
        resolved = folder.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ReleaseError(f"Release folder does not exist: {folder}") from exc
    if not resolved.is_dir():
        raise ReleaseError(f"Release folder is not a directory: {folder}")
    return resolved


def _safe_path(value: object, source: str) -> str:
    if not isinstance(value, str) or not value:
        raise ReleaseError(f"Invalid path in {source}")
    if value.startswith("/") or "\\" in value or "\x00" in value:
        raise ReleaseError(f"Unsafe path in {source}: {value!r}")
    if any(ord(character) < 0x20 for character in value):
        raise ReleaseError(f"Unsafe path in {source}: {value!r}")
    pure = PurePosixPath(value)
    if pure.is_absolute() or not pure.parts or pure.as_posix() != value:
        raise ReleaseError(f"Unsafe path in {source}: {value!r}")
    if any(part in (".", "..") or part.startswith(".") for part in pure.parts):
        raise ReleaseError(f"Unsafe path in {source}: {value!r}")
    return value


def _validate_digest(value: object, source: str) -> str:
    if not isinstance(value, str) or DIGEST.fullmatch(value) is None:
        raise ReleaseError(f"Invalid sha256 in {source}")
    return value


def _validate_size(value: object, source: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ReleaseError(f"Invalid byte size in {source}")
    return value


def _parse_manifest_files(raw: object, source: str) -> dict[str, tuple[int, str]]:
    if not isinstance(raw, list):
        raise ReleaseError(f"Missing file list in {source}")
    files: dict[str, tuple[int, str]] = {}
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ReleaseError(f"Invalid file entry {index} in {source}")
        label = f"{source} entry {index}"
        relative = _safe_path(item.get("path"), label)
        if relative in files:
            raise ReleaseError(f"Duplicate manifest entry in {source}: {relative}")
        digest = _validate_digest(item.get("sha256"), label)
        size = _validate_size(item.get("bytes"), label)
        files[relative] = (size, digest)
    return files


def _parse_json_object(data: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseError(f"Invalid JSON in {label}: {exc}") from exc
    if not isinstance(value, dict):
        raise ReleaseError(f"Expected a JSON object in {label}")
    return value


def _parse_json_value(data: bytes, label: str) -> Any:
    try:
        return json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseError(f"Invalid JSON in {label}: {exc}") from exc


def _is_day(value: object) -> bool:
    if not isinstance(value, str) or DAY.fullmatch(value) is None:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _regular_path(base: Path, relative: str, *, label: str | None = None) -> Path:
    safe = _safe_path(relative, label or relative)
    display = label or safe
    parts = PurePosixPath(safe).parts
    current = base
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError as exc:
            raise ReleaseError(f"Missing required file: {display}") from exc
        except OSError as exc:
            raise ReleaseError(f"Cannot inspect {display}: {exc}") from exc
        if stat.S_ISLNK(info.st_mode):
            raise ReleaseError(f"Unexpected symbolic link: {display}")
        if index < len(parts) - 1:
            if not stat.S_ISDIR(info.st_mode):
                raise ReleaseError(f"Expected a directory in path: {display}")
        elif not stat.S_ISREG(info.st_mode):
            raise ReleaseError(f"Expected a regular file: {display}")
    return current


def _read_regular(path: Path, label: str) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ReleaseError(f"Cannot open {label}: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ReleaseError(f"Expected a regular file: {label}")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            try:
                return stream.read()
            except OSError as exc:
                raise ReleaseError(f"Cannot read {label}: {exc}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _digest_regular(path: Path, label: str) -> tuple[int, str]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ReleaseError(f"Cannot open {label}: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ReleaseError(f"Expected a regular file: {label}")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            try:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError as exc:
                raise ReleaseError(f"Cannot hash {label}: {exc}") from exc
        return info.st_size, digest
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _check_public(relative: str, info: os.stat_result) -> None:
    if not _PUBLIC_FILE.fullmatch(relative) or info.st_nlink != 1:
        raise ReleaseError(f"Unexpected public file or hard link: {relative}")


def _walk_regular(base: Path, *, digest: bool) -> dict[str, tuple[int, str]]:
    files: dict[str, tuple[int, str]] = {}
    stack: list[tuple[Path, str]] = [(base, "")]
    while stack:
        directory, prefix = stack.pop()
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError as exc:
            raise ReleaseError(f"Cannot walk release directory {directory}: {exc}") from exc
        for entry in entries:
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise ReleaseError(f"Cannot inspect release entry {relative}: {exc}") from exc
            if stat.S_ISLNK(info.st_mode):
                raise ReleaseError(f"Release contains a symbolic link: {relative}")
            if stat.S_ISDIR(info.st_mode):
                stack.append((Path(entry.path), relative))
            elif stat.S_ISREG(info.st_mode):
                _check_public(relative, info)
                if digest:
                    size, sha256 = _digest_regular(Path(entry.path), relative)
                    files[relative] = (size, sha256)
            else:
                raise ReleaseError(f"Release contains a non-regular entry: {relative}")
    return files


def _tree_files(folder: Path) -> dict[str, tuple[int, str]]:
    return _walk_regular(folder, digest=True)


def _verify_static(base: Path, cached: dict[str, tuple[int, str]] | None = None) -> None:
    if cached is None:
        _walk_regular(base, digest=False)

    def digest_for(relative: str) -> tuple[int, str]:
        if cached is not None:
            try:
                return cached[relative]
            except KeyError as exc:
                raise ReleaseError(f"Missing required file: {relative}") from exc
        path = _regular_path(base, relative)
        return _digest_regular(path, relative)

    def read_for(relative: str) -> bytes:
        if cached is not None and relative not in cached:
            raise ReleaseError(f"Missing required file: {relative}")
        path = _regular_path(base, relative)
        return _read_regular(path, relative)

    def object_for(relative: str) -> dict[str, Any]:
        return _parse_json_object(read_for(relative), relative)

    if digest_for("index.html")[0] == 0:
        raise ReleaseError("index.html must not be empty")
    if digest_for("data/bootstrap.js")[0] == 0:
        raise ReleaseError("data/bootstrap.js must not be empty")

    manifest = object_for("data/manifest.json")
    if "data_through" not in manifest:
        raise ReleaseError("data/manifest.json is missing data_through")
    data_through = manifest["data_through"]
    if data_through is not None and not _is_day(data_through):
        raise ReleaseError("data/manifest.json has an invalid data_through")
    expected_files = _parse_manifest_files(manifest.get("files"), "data/manifest.json")
    for relative, (size, sha256) in expected_files.items():
        actual_size, actual_sha256 = digest_for(f"data/{relative}")
        if actual_size != size:
            raise ReleaseError(f"Byte size mismatch for data/{relative}")
        if actual_sha256 != sha256:
            raise ReleaseError(f"SHA-256 mismatch for data/{relative}")

    status = object_for("data/status.json")
    if status.get("ok") is not True:
        raise ReleaseError("data/status.json is not ok")
    if "data_through" not in status:
        raise ReleaseError("data/status.json is missing data_through")
    if status.get("data_through") != data_through:
        raise ReleaseError("data/status.json data_through does not match manifest")

    if _present(base, "data/pulse/index.json", cached):
        _verify_pulse(digest_for, read_for)
    if _present(base, "data/timeline/index.json", cached):
        _verify_timeline(read_for)


def _present(
    base: Path,
    relative: str,
    cached: dict[str, tuple[int, str]] | None,
) -> bool:
    _safe_path(relative, relative)
    path = base.joinpath(*PurePosixPath(relative).parts)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ReleaseError(f"Cannot inspect {relative}: {exc}") from exc
    if stat.S_ISDIR(info.st_mode):
        raise ReleaseError(f"Expected a regular file: {relative}")
    if cached is not None and relative not in cached:
        raise ReleaseError(f"Unexpected non-regular entry: {relative}")
    return True


def _verify_pulse(
    digest_for: Callable[[str], tuple[int, str]],
    read_for: Callable[[str], bytes],
) -> None:
    index = _parse_json_value(read_for("data/pulse/index.json"), "data/pulse/index.json")
    if not isinstance(index, list):
        raise ReleaseError("data/pulse/index.json must be a JSON array")
    seen: set[str] = set()
    for position, raw in enumerate(index):
        label = f"data/pulse/index.json entry {position}"
        if not isinstance(raw, dict):
            raise ReleaseError(f"Invalid pulse entry in {label}")
        issue_id = raw.get("id")
        if not isinstance(issue_id, str):
            raise ReleaseError(f"Invalid pulse id in {label}")
        match = PULSE_ID.fullmatch(issue_id)
        if match is None or not _is_day(match.group(2)):
            raise ReleaseError(f"Unsafe pulse id in {label}: {issue_id!r}")
        if issue_id in seen:
            raise ReleaseError(f"Duplicate pulse id in {label}: {issue_id}")
        seen.add(issue_id)
        mode = raw.get("mode")
        if mode not in ("issued", "replay"):
            raise ReleaseError(f"Invalid pulse mode in {label}: {mode!r}")
        if mode != match.group(1):
            raise ReleaseError(f"Pulse id and mode disagree in {label}: {issue_id}")
        sha256 = _validate_digest(raw.get("sha256"), label)
        scored_relative = f"data/pulse/{issue_id}.json"
        _, actual_sha256 = digest_for(scored_relative)
        if actual_sha256 != sha256:
            raise ReleaseError(f"SHA-256 mismatch for {scored_relative}")
        if mode == "issued":
            original_sha256 = raw.get("originalSha256")
            if original_sha256 is None:
                raise ReleaseError(f"Missing originalSha256 in {label}")
            expected = _validate_digest(original_sha256, label)
            original_relative = f"data/pulse/original/{issue_id}.json"
            _, actual_original = digest_for(original_relative)
            if actual_original != expected:
                raise ReleaseError(f"SHA-256 mismatch for {original_relative}")


def _verify_timeline(read_for: Callable[[str], bytes]) -> None:
    index = _parse_json_object(read_for("data/timeline/index.json"), "data/timeline/index.json")
    days = index.get("days")
    if not isinstance(days, list):
        raise ReleaseError("data/timeline/index.json is missing days")
    seen: set[str] = set()
    for day in days:
        if not _is_day(day):
            raise ReleaseError(f"Invalid day in timeline index: {day!r}")
        if day in seen:
            raise ReleaseError(f"Duplicate day in timeline index: {day}")
        seen.add(day)
        relative = f"data/timeline/{day}.json"
        document = _parse_json_object(read_for(relative), relative)
        if document.get("day") != day:
            raise ReleaseError(f"Timeline day file does not match index: {relative}")


def _load_release_manifest(root: Path, release_id: str) -> dict[str, Any]:
    manifests = root / STATE_DIR / MANIFESTS_DIR
    if not _is_directory(manifests):
        raise ReleaseError(f"Release manifest directory is missing: {manifests}")
    path = _regular_path(manifests, f"{release_id}.json", label=f"manifest for {release_id}")
    document = _parse_json_object(_read_regular(path, f"manifest for {release_id}"), release_id)
    if document.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise ReleaseError(f"Unsupported release manifest schema for {release_id}")
    if document.get("id") != release_id:
        raise ReleaseError(f"Release manifest id mismatch for {release_id}")
    return document


def _verify_release(root: Path, release_id: str) -> Path:
    if RELEASE_ID.fullmatch(release_id) is None:
        raise ReleaseError(f"Invalid release id: {release_id}")
    releases = root / RELEASES_DIR
    if not _is_directory(releases):
        raise ReleaseError(f"Releases directory is missing: {releases}")
    folder = releases / release_id
    if not _is_directory(folder):
        raise ReleaseError(f"Release directory is missing: {release_id}")
    document = _load_release_manifest(root, release_id)
    expected = _parse_manifest_files(document.get("files"), f"manifest for {release_id}")
    actual = _tree_files(folder)
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing:
        raise ReleaseError(f"Release {release_id} is missing files: {missing[:3]}")
    if extra:
        raise ReleaseError(f"Release {release_id} has extra files: {extra[:3]}")
    for relative, (size, sha256) in expected.items():
        actual_size, actual_sha256 = actual[relative]
        if actual_size != size or actual_sha256 != sha256:
            raise ReleaseError(f"Release {release_id} file was tampered: {relative}")
    _verify_static(folder, actual)
    return folder


def _write_release_manifest(
    root: Path,
    release_id: str,
    files: dict[str, tuple[int, str]],
) -> None:
    manifests = root / STATE_DIR / MANIFESTS_DIR
    _ensure_directory(manifests, mode=0o700)
    document = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "id": release_id,
        "created_ns": time.time_ns(),
        "files": [
            {"path": relative, "sha256": sha256, "bytes": size}
            for relative, (size, sha256) in sorted(files.items())
        ],
    }
    payload = (
        json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    temporary = manifests / f"{LINK_TMP_PREFIX}{uuid.uuid4().hex}"
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                descriptor = -1
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            if descriptor >= 0:
                os.close(descriptor)
        os.replace(temporary, manifests / f"{release_id}.json")
    except OSError as exc:
        _unlink(temporary)
        raise ReleaseError(f"Cannot write release manifest for {release_id}: {exc}") from exc


def _managed_link_id(root: Path, name: str) -> str | None:
    link = root / name
    try:
        info = os.lstat(link)
    except OSError:
        return None
    if not stat.S_ISLNK(info.st_mode):
        return None
    try:
        target = os.readlink(link)
    except OSError:
        return None
    if target.startswith("/"):
        return None
    pure = PurePosixPath(target)
    if pure.as_posix() != target:
        return None
    parts = pure.parts
    if len(parts) != 2 or parts[0] != RELEASES_DIR:
        return None
    if RELEASE_ID.fullmatch(parts[1]) is None:
        return None
    return parts[1]


def _required_link_id(root: Path, name: str) -> str:
    link = root / name
    try:
        info = os.lstat(link)
    except FileNotFoundError as exc:
        raise ReleaseError(f"No {name} release to switch to") from exc
    except OSError as exc:
        raise ReleaseError(f"Cannot inspect {name} link: {exc}") from exc
    if not stat.S_ISLNK(info.st_mode):
        raise ReleaseError(f"{name} is not a symbolic link")
    try:
        target = os.readlink(link)
    except OSError as exc:
        raise ReleaseError(f"Cannot read {name} link: {exc}") from exc
    if target.startswith("/"):
        raise ReleaseError(f"{name} must be a relative symbolic link")
    pure = PurePosixPath(target)
    if pure.as_posix() != target or len(pure.parts) != 2 or pure.parts[0] != RELEASES_DIR:
        raise ReleaseError(f"{name} does not point to a managed release")
    release_id = pure.parts[1]
    if RELEASE_ID.fullmatch(release_id) is None:
        raise ReleaseError(f"{name} does not point to a managed release")
    return release_id


def _atomic_symlink(link: Path, target: str) -> None:
    temporary = link.parent / f"{LINK_TMP_PREFIX}{uuid.uuid4().hex}"
    try:
        os.symlink(target, temporary)
        os.replace(temporary, link)
    except OSError as exc:
        _unlink(temporary)
        raise ReleaseError(f"Cannot atomically switch {link.name}: {exc}") from exc


def _find_valid_previous(root: Path, *, exclude: str) -> str | None:
    candidates: list[str] = []
    current = _managed_link_id(root, "current")
    if current is not None and current != exclude:
        candidates.append(current)
    previous = _managed_link_id(root, "previous")
    if previous is not None and previous != exclude and previous not in candidates:
        candidates.append(previous)
    managed = _managed_release_ids(root)
    for release_id in sorted(
        managed, key=lambda item: _release_order_key(root, item), reverse=True
    ):
        if release_id != exclude and release_id not in candidates:
            candidates.append(release_id)
    for release_id in candidates:
        try:
            _verify_release(root, release_id)
        except ReleaseError:
            continue
        return release_id
    return None


def _managed_release_ids(root: Path) -> list[str]:
    releases = root / RELEASES_DIR
    if not _is_directory(releases):
        return []
    found: list[str] = []
    try:
        with os.scandir(releases) as entries:
            for entry in entries:
                if RELEASE_ID.fullmatch(entry.name) is None:
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode):
                    found.append(entry.name)
    except OSError as exc:
        raise ReleaseError(f"Cannot list releases: {exc}") from exc
    return sorted(found)


def _release_order_key(root: Path, release_id: str) -> tuple[int, str]:
    try:
        document = _load_release_manifest(root, release_id)
    except ReleaseError:
        document = {}
    created = document.get("created_ns")
    if isinstance(created, int) and not isinstance(created, bool):
        return created, release_id
    try:
        info = os.lstat(root / RELEASES_DIR / release_id)
    except OSError:
        return 0, release_id
    return info.st_mtime_ns, release_id


def _prune(root: Path, *, keep: int, current_id: str, previous_id: str | None) -> None:
    managed = _managed_release_ids(root)
    protected = {current_id}
    if previous_id is not None:
        protected.add(previous_id)
    retain = set(protected)
    limit = max(keep, len(protected), 1)
    ordered = sorted(managed, key=lambda item: _release_order_key(root, item), reverse=True)
    for release_id in ordered:
        if len(retain) >= limit:
            break
        retain.add(release_id)
    for release_id in managed:
        if release_id not in retain:
            _remove_managed_release(root, release_id)
    manifests = root / STATE_DIR / MANIFESTS_DIR
    if _is_directory(manifests):
        try:
            with os.scandir(manifests) as entries:
                names = sorted(entry.name for entry in entries)
        except OSError as exc:
            raise ReleaseError(f"Cannot list release manifests: {exc}") from exc
        for name in names:
            if not name.endswith(".json"):
                continue
            release_id = name.removesuffix(".json")
            if RELEASE_ID.fullmatch(release_id) is None or release_id in retain:
                continue
            _unlink(manifests / name)


def _remove_managed_release(root: Path, release_id: str) -> None:
    _remove_path(root / RELEASES_DIR / release_id)
    _unlink(root / STATE_DIR / MANIFESTS_DIR / f"{release_id}.json")


def _remove_path(path: Path) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ReleaseError(f"Cannot inspect path to remove {path}: {exc}") from exc
    if stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode):
        try:
            shutil.rmtree(path)
        except OSError as exc:
            raise ReleaseError(f"Cannot remove directory {path}: {exc}") from exc
    else:
        _unlink(path)


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ReleaseError(f"Cannot remove {path}: {exc}") from exc


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    publish_command = commands.add_parser("publish", help="stage and publish a static dist")
    publish_command.add_argument("dist", type=Path)
    publish_command.add_argument("root", type=Path)
    publish_command.add_argument("--keep", type=int, default=3)
    rollback_command = commands.add_parser("rollback", help="restore the previous release")
    rollback_command.add_argument("root", type=Path)
    verify_command = commands.add_parser("verify", help="check a public distribution")
    verify_command.add_argument("folder", type=Path)
    audit_command = commands.add_parser("audit", help="check the live tree against its receipt")
    audit_command.add_argument("root", type=Path)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "verify":
            verify(arguments.folder)
            return 0
        if arguments.command == "audit":
            with _writer(arguments.root):
                _verify_release(arguments.root, _required_link_id(arguments.root, "current"))
            return 0
        if arguments.command == "publish":
            release_id = publish(arguments.dist, arguments.root, keep=arguments.keep)
        else:
            release_id = rollback(arguments.root)
    except (ReleaseError, OSError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    sys.stdout.write(f"{release_id}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
