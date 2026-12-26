import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

import pytest

from wikipulse import recovery

_PHRASE = "correct horse battery staple"
DUCKDB_BYTES = b"duckdb-content\x00\x01"


@pytest.fixture
def gpg_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    home.chmod(0o700)
    monkeypatch.setenv("GNUPGHOME", str(home))
    return home


def _secret(tmp_path: Path, name: str = "backup.secret", value: str = _PHRASE) -> Path:
    path = tmp_path / name
    path.write_text(f"{value}\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def _build_data(root: Path) -> Path:
    data = root / "data"
    (data / "models").mkdir(parents=True)
    (data / "models" / "classifier.joblib").write_bytes(b"model-bytes")
    (data / "reports").mkdir()
    (data / "reports" / "classifier.md").write_text("report\n", encoding="utf-8")
    (data / "pulse" / "ledger").mkdir(parents=True)
    (data / "pulse" / "ledger" / "issued-2026-12-14.json").write_text("{}\n", encoding="utf-8")
    (data / "pulse" / "public" / "original").mkdir(parents=True)
    (data / "pulse" / "public" / "original" / "issued-2026-12-14.json").write_text(
        "{}\n", encoding="utf-8"
    )
    (data / "timeline" / "public").mkdir(parents=True)
    (data / "timeline" / "public" / "index.json").write_text("{}\n", encoding="utf-8")
    (data / "empty" / "nested").mkdir(parents=True)

    (data / "wikipulse.duckdb").write_bytes(DUCKDB_BYTES)
    readonly = data / "readonly.txt"
    readonly.write_text("read only\n", encoding="utf-8")
    readonly.chmod(0o444)
    executable = data / "run.sh"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)

    (data / "lab" / "weights").mkdir(parents=True)
    (data / "lab" / "weights" / "model.bin").write_bytes(b"weights")
    (data / "lab" / "minilm").mkdir()
    (data / "lab" / "minilm" / "tokenizer.json").write_text("{}", encoding="utf-8")
    (data / "lab" / "keep.json").write_text("{}\n", encoding="utf-8")

    (data / "cache").mkdir()
    (data / "cache" / "pageviews.json").write_text("{}", encoding="utf-8")
    (data / "backups").mkdir()
    (data / "backups" / "before.tar.gz").write_bytes(b"old")
    (data / "deployments").mkdir()
    (data / "deployments" / "current").write_text("deploy", encoding="utf-8")
    (data / "releases").mkdir()
    (data / "releases" / "edition-1").write_text("release", encoding="utf-8")
    (data / "operations" / "locks").mkdir(parents=True)
    (data / "operations" / "locks" / "publish.lock").write_text("lock", encoding="utf-8")
    (data / "operations" / "keep.json").write_text("{}\n", encoding="utf-8")
    (data / "publish.lock").write_text("lock", encoding="utf-8")
    (data / "pulse" / "worker.lock").write_text("lock", encoding="utf-8")

    outside = root / "outside"
    (outside / "dir").mkdir(parents=True)
    (outside / "secret.txt").write_text("outside\n", encoding="utf-8")
    os.symlink(outside / "secret.txt", data / "link.txt")
    os.symlink(outside / "dir", data / "linked-dir")
    os.symlink(data / "models" / "classifier.joblib", data / "models" / "alias")
    return data


def _file_entry(path: str, data: bytes = b"") -> dict[str, object]:
    return {
        "path": path,
        "kind": "file",
        "mode": 0o600,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _tar_info(name: str, kind: bytes = tarfile.REGTYPE, linkname: str = "") -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.mode = 0o600
    info.linkname = linkname
    return info


def _tar_payload(
    manifest_entries: list[dict[str, object]],
    members: list[tuple[tarfile.TarInfo, bytes | None]],
) -> bytes:
    manifest = json.dumps({"format": 1, "entries": manifest_entries}, separators=(",", ":")).encode(
        "utf-8"
    )
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = _tar_info(".wikipulse-manifest.json")
        info.size = len(manifest)
        archive.addfile(info, io.BytesIO(manifest))
        for member, data in members:
            if data is None:
                archive.addfile(member)
            else:
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


def _encrypt_payload(archive: Path, payload: bytes, secret: Path) -> None:
    command = [
        "gpg",
        "--batch",
        "--yes",
        "--no-tty",
        "--no-options",
        "--pinentry-mode",
        "loopback",
        "--symmetric",
        "--cipher-algo",
        "AES256",
        "--passphrase-file",
        str(secret),
        "--output",
        str(archive),
    ]
    subprocess.run(command, input=payload, check=True, capture_output=True)  # noqa: S603


def test_roundtrip_preserves_included_data_modes_and_exclusions(
    tmp_path: Path, gpg_home: Path
) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    backups = tmp_path / "backups-out"
    archive = recovery.create(data, backups, secret, keep=2)
    assert archive.parent == backups
    assert archive.suffix == ".gpg"
    assert archive.is_file()
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    assert not [entry for entry in backups.iterdir() if entry.name.startswith(".")]
    encrypted = archive.read_bytes()
    assert DUCKDB_BYTES not in encrypted
    assert _PHRASE.encode() not in encrypted
    assert encrypted[:2] != b"\x1f\x8b"

    target = tmp_path / "restored"
    recovery.restore(archive, target, secret)
    assert (target / "wikipulse.duckdb").read_bytes() == DUCKDB_BYTES
    assert (target / "models" / "classifier.joblib").read_bytes() == b"model-bytes"
    assert (target / "reports" / "classifier.md").read_text(encoding="utf-8") == "report\n"
    assert (target / "pulse" / "ledger" / "issued-2026-12-14.json").exists()
    assert (target / "pulse" / "public" / "original" / "issued-2026-12-14.json").exists()
    assert (target / "timeline" / "public" / "index.json").exists()
    assert (target / "lab" / "keep.json").exists()
    assert (target / "operations" / "keep.json").exists()
    assert (target / "empty" / "nested").is_dir()

    excluded = [
        "cache",
        "lab/weights",
        "lab/minilm",
        "backups",
        "deployments",
        "releases",
        "operations/locks",
        "publish.lock",
        "pulse/worker.lock",
        "link.txt",
        "linked-dir",
        "models/alias",
    ]
    for relative in excluded:
        assert not (target / relative).exists(), relative
    assert not any(path.is_symlink() for path in target.rglob("*"))

    assert stat.S_IMODE((target / "readonly.txt").stat().st_mode) == 0o400
    assert stat.S_IMODE((target / "run.sh").stat().st_mode) == 0o700
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    for path in [target, *target.rglob("*")]:
        assert stat.S_IMODE(path.lstat().st_mode) & 0o077 == 0


def test_secret_must_be_private_regular_and_outside_data(tmp_path: Path, gpg_home: Path) -> None:
    assert gpg_home.is_dir()
    data = _build_data(tmp_path)
    backups = tmp_path / "backups-out"
    secret = _secret(tmp_path)
    secret.chmod(0o640)
    with pytest.raises(recovery.RecoveryError, match="0600"):
        recovery.create(data, backups, secret)
    assert not backups.exists()

    secret.chmod(0o600)
    inside = data / "secret.key"
    inside.write_text("inside\n", encoding="utf-8")
    inside.chmod(0o600)
    with pytest.raises(recovery.RecoveryError, match="outside"):
        recovery.create(data, backups, inside)
    inside.unlink()
    assert not backups.exists()

    with pytest.raises(recovery.RecoveryError, match="outside"):
        recovery.create(data, data / "backups-new", secret)
    assert not (data / "backups-new").exists()

    secret.chmod(0o400)
    archive = recovery.create(data, backups, secret, keep=1)
    assert archive.is_file()


def test_restore_refuses_existing_target(tmp_path: Path, gpg_home: Path) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    archive = recovery.create(data, tmp_path / "backups-out", secret)
    target = tmp_path / "existing"
    target.mkdir()
    marker = target / "keep.txt"
    marker.write_text("original\n", encoding="utf-8")
    with pytest.raises(recovery.RecoveryError, match="exists"):
        recovery.restore(archive, target, secret)
    assert marker.read_text(encoding="utf-8") == "original\n"
    assert not list(tmp_path.glob(".existing.restore-*"))

    broken_link = tmp_path / "dangling-target"
    os.symlink(tmp_path / "missing-target", broken_link)
    with pytest.raises(recovery.RecoveryError, match="exists"):
        recovery.restore(archive, broken_link, secret)
    assert not (tmp_path / "missing-target").exists()
    assert not list(tmp_path.glob(".dangling-target.restore-*"))


def test_restore_rejects_corrupt_truncated_and_wrong_secret(tmp_path: Path, gpg_home: Path) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    archive = recovery.create(data, tmp_path / "backups-out", secret)
    raw = archive.read_bytes()

    corrupted = tmp_path / "corrupted.gpg"
    damaged = bytearray(raw)
    damaged[len(damaged) // 2] ^= 0x5A
    corrupted.write_bytes(damaged)

    truncated = tmp_path / "truncated.gpg"
    truncated.write_bytes(raw[: max(1, len(raw) // 2)])

    empty = tmp_path / "empty.gpg"
    empty.write_bytes(b"")

    wrong_secret = _secret(tmp_path, "wrong.secret", "wrong passphrase")
    for bad_archive, bad_secret in [
        (corrupted, secret),
        (truncated, secret),
        (empty, secret),
        (archive, wrong_secret),
    ]:
        target = tmp_path / f"restore-{bad_archive.stem}"
        with pytest.raises(recovery.RecoveryError):
            recovery.restore(bad_archive, target, bad_secret)
        assert not target.exists()
        assert not list(tmp_path.glob(f".{target.name}.restore-*"))


def test_interrupted_create_is_cleaned_and_prune_only_removes_verified_owned(
    tmp_path: Path, gpg_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    destination = tmp_path / "backups-out"
    first = recovery.create(data, destination, secret, keep=3)
    second = recovery.create(data, destination, secret, keep=3)
    third = recovery.create(data, destination, secret, keep=3)
    for archive, stamp in [
        (first, 1_700_000_000),
        (second, 1_700_000_100),
        (third, 1_700_000_200),
    ]:
        os.utime(archive, (stamp, stamp))
    foreign = destination / "keep-me.txt"
    foreign.write_text("foreign\n", encoding="utf-8")
    corrupt = destination / "wikipulse-backup-20200101T000000Z-deadbeefcafe.gpg"
    corrupt.write_bytes(b"not a gpg file")
    os.utime(corrupt, (1_600_000_000, 1_600_000_000))

    original_verify = recovery._verify_archive

    def interrupted_verify(archive_path: Path, secret_path: Path) -> None:
        del archive_path, secret_path
        raise recovery.RecoveryError("interrupted")

    monkeypatch.setattr(recovery, "_verify_archive", interrupted_verify)
    with pytest.raises(recovery.RecoveryError, match="interrupted"):
        recovery.create(data, destination, secret, keep=2)
    assert sorted(path.name for path in destination.iterdir()) == sorted(
        [first.name, second.name, third.name, foreign.name, corrupt.name]
    )

    monkeypatch.setattr(recovery, "_verify_archive", original_verify)
    fourth = recovery.create(data, destination, secret, keep=2)
    assert fourth.exists()
    assert third.exists()
    assert corrupt.exists()
    assert foreign.exists()
    assert not second.exists()
    assert not first.exists()
    assert not list(destination.glob(".*.tmp"))


def test_restore_rejects_unsafe_tar_members(tmp_path: Path, gpg_home: Path) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)

    traversal = tmp_path / "traversal.gpg"
    _encrypt_payload(
        traversal,
        _tar_payload(
            [_file_entry("safe.txt", b"safe")],
            [(_tar_info("../evil.txt"), b"evil")],
        ),
        secret,
    )
    traversal_target = tmp_path / "restore-traversal"
    with pytest.raises(recovery.RecoveryError):
        recovery.restore(traversal, traversal_target, secret)
    assert not traversal_target.exists()
    assert not (tmp_path / "evil.txt").exists()
    assert not list(tmp_path.glob(".restore-traversal.restore-*"))

    symlink = tmp_path / "symlink.gpg"
    link_info = _tar_info("link", tarfile.SYMTYPE, str(tmp_path / "escaped"))
    _encrypt_payload(
        symlink,
        _tar_payload([_file_entry("link")], [(link_info, None)]),
        secret,
    )
    symlink_target = tmp_path / "restore-symlink"
    with pytest.raises(recovery.RecoveryError):
        recovery.restore(symlink, symlink_target, secret)
    assert not symlink_target.exists()
    assert not (tmp_path / "escaped").exists()
    assert not list(tmp_path.glob(".restore-symlink.restore-*"))

    hardlink = tmp_path / "hardlink.gpg"
    hard_info = _tar_info("copy", tarfile.LNKTYPE, "safe.txt")
    _encrypt_payload(
        hardlink,
        _tar_payload([_file_entry("copy")], [(hard_info, None)]),
        secret,
    )
    hardlink_target = tmp_path / "restore-hardlink"
    with pytest.raises(recovery.RecoveryError):
        recovery.restore(hardlink, hardlink_target, secret)
    assert not hardlink_target.exists()
    assert not list(tmp_path.glob(".restore-hardlink.restore-*"))

    duplicate = tmp_path / "duplicate.gpg"
    _encrypt_payload(
        duplicate,
        _tar_payload(
            [_file_entry("dup", b"one")],
            [(_tar_info("dup"), b"one"), (_tar_info("dup"), b"one")],
        ),
        secret,
    )
    duplicate_target = tmp_path / "restore-duplicate"
    with pytest.raises(recovery.RecoveryError):
        recovery.restore(duplicate, duplicate_target, secret)
    assert not duplicate_target.exists()
    assert not list(tmp_path.glob(".restore-duplicate.restore-*"))

    manifest_traversal = tmp_path / "manifest-traversal.gpg"
    _encrypt_payload(
        manifest_traversal,
        _tar_payload([_file_entry("../escape", b"x")], []),
        secret,
    )
    manifest_target = tmp_path / "restore-manifest-traversal"
    with pytest.raises(recovery.RecoveryError):
        recovery.restore(manifest_traversal, manifest_target, secret)
    assert not manifest_target.exists()
    assert not (tmp_path / "escape").exists()


def test_cli_restore(tmp_path: Path, gpg_home: Path) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    archive = recovery.create(data, tmp_path / "backups-out", secret)
    target = tmp_path / "cli-restored"
    pipeline_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(pipeline_root / "src") + (os.pathsep + existing if existing else "")
    result = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "wikipulse.recovery",
            "restore",
            str(archive),
            str(target),
            "--secret",
            str(secret),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (target / "wikipulse.duckdb").read_bytes() == DUCKDB_BYTES
    assert _PHRASE not in result.stdout
    assert _PHRASE not in result.stderr


def test_corrupt_newest_archive_does_not_consume_retention(tmp_path: Path, gpg_home: Path) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    destination = tmp_path / "backups-out"
    first = recovery.create(data, destination, secret, keep=5)
    second = recovery.create(data, destination, secret, keep=5)
    third = recovery.create(data, destination, secret, keep=5)
    for archive, stamp in [
        (first, 1_700_000_000),
        (second, 1_700_000_100),
        (third, 1_700_000_200),
    ]:
        os.utime(archive, (stamp, stamp))
    corrupt = destination / "wikipulse-backup-20200101T000000Z-deadbeefcafe.gpg"
    corrupt.write_bytes(b"partial archive")
    os.utime(corrupt, (1_800_000_000, 1_800_000_000))

    fourth = recovery.create(data, destination, secret, keep=2)
    assert fourth.exists()
    assert third.exists()
    assert corrupt.exists()
    assert corrupt.read_bytes() == b"partial archive"
    assert not second.exists()
    assert not first.exists()


def test_create_cleans_stale_partial_files_and_preserves_foreign_files(
    tmp_path: Path, gpg_home: Path
) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    destination = tmp_path / "backups-out"
    destination.mkdir()
    stale = destination / ".wikipulse-backup-20200101T000000Z-deadbeefcafe.gpg.abcdefgh.tmp"
    stale.write_bytes(b"partial archive")
    foreign = destination / ".keep.tmp"
    foreign.write_bytes(b"foreign")

    archive = recovery.create(data, destination, secret, keep=1)
    assert archive.is_file()
    assert not stale.exists()
    assert foreign.exists()


def test_rejects_secret_hardlinked_into_data(tmp_path: Path, gpg_home: Path) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    os.link(secret, data / "leaked-secret.txt")

    with pytest.raises(recovery.RecoveryError, match="outside"):
        recovery.create(data, tmp_path / "backups-out", secret)
    assert not (tmp_path / "backups-out").exists()


def test_symlink_destinations_archives_and_backup_entries(tmp_path: Path, gpg_home: Path) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)

    real_destination = tmp_path / "real-backups"
    real_destination.mkdir()
    linked_destination = tmp_path / "linked-backups"
    os.symlink(real_destination, linked_destination)
    with pytest.raises(recovery.RecoveryError, match="symbolic link"):
        recovery.create(data, linked_destination, secret)
    assert not list(real_destination.iterdir())

    dangling_destination = tmp_path / "dangling-backups"
    os.symlink(tmp_path / "missing-backups", dangling_destination)
    with pytest.raises(recovery.RecoveryError, match="symbolic link"):
        recovery.create(data, dangling_destination, secret)
    assert not (tmp_path / "missing-backups").exists()

    into_data = tmp_path / "into-data"
    os.symlink(data, into_data)
    with pytest.raises(recovery.RecoveryError, match="outside"):
        recovery.create(data, into_data / "new-backups", secret)
    assert not (data / "new-backups").exists()
    assert (data / "backups/before.tar.gz").read_bytes() == b"old"

    destination = tmp_path / "backups-out"
    archive = recovery.create(data, destination, secret, keep=2)
    archive_link = tmp_path / "archive-link.gpg"
    os.symlink(archive, archive_link)
    restore_target = tmp_path / "restore-linked-archive"
    with pytest.raises(recovery.RecoveryError, match="symlink"):
        recovery.restore(archive_link, restore_target, secret)
    assert not restore_target.exists()
    assert not list(tmp_path.glob(".restore-linked-archive.restore-*"))

    outside = tmp_path / "outside-file"
    outside.write_bytes(b"outside")
    fake_entry = destination / "wikipulse-backup-20200101T000000Z-deadbeefcafe.gpg"
    os.symlink(outside, fake_entry)
    os.utime(fake_entry, (1_600_000_000, 1_600_000_000), follow_symlinks=False)
    replacement = recovery.create(data, destination, secret, keep=1)
    assert replacement.exists()
    assert fake_entry.is_symlink()
    assert outside.read_bytes() == b"outside"


def _install_failing_gpg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    script = bin_dir / "gpg"
    script.write_text(
        f"#!{sys.executable}\n"
        "import pathlib\n"
        "import sys\n"
        "args = sys.argv[1:]\n"
        "secret = pathlib.Path(args[args.index('--passphrase-file') + 1])\n"
        "if '--output' in args:\n"
        "    output = args[args.index('--output') + 1]\n"
        "    if output != '-':\n"
        "        pathlib.Path(output).write_bytes(b'partial archive')\n"
        "sys.stderr.write('x' * 200_000 + '\\n')\n"
        "sys.stderr.write(\n"
        "    'gpg: failed for ' + str(secret) + ' with ' + secret.read_text() + '\\n'\n"
        ")\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))


def test_gpg_failures_are_clean_and_do_not_leak_key(
    tmp_path: Path, gpg_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    real_archive = recovery.create(data, tmp_path / "real-backups", secret, keep=1)

    _install_failing_gpg(tmp_path, monkeypatch)

    destination = tmp_path / "backups-out"
    with pytest.raises(recovery.RecoveryError) as create_error:
        recovery.create(data, destination, secret)
    create_message = str(create_error.value)
    assert "GnuPG encryption failed" in create_message
    assert _PHRASE not in create_message
    assert str(secret) not in create_message
    assert list(destination.iterdir()) == []

    restore_target = tmp_path / "restore-gpg-error"
    with pytest.raises(recovery.RecoveryError) as restore_error:
        recovery.restore(real_archive, restore_target, secret)
    restore_message = str(restore_error.value)
    assert "GnuPG decryption failed" in restore_message
    assert _PHRASE not in restore_message
    assert str(secret) not in restore_message
    assert not restore_target.exists()
    assert not list(tmp_path.glob(f".{restore_target.name}.restore-*"))


def test_overlapping_backups_serialize_and_retention_keeps_verified(
    tmp_path: Path, gpg_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert gpg_home.is_dir()
    secret = _secret(tmp_path)
    data = _build_data(tmp_path)
    destination = tmp_path / "backups-out"
    old = recovery.create(data, destination, secret, keep=3)
    os.utime(old, (1_700_000_000, 1_700_000_000))

    original_verify = recovery._verify_archive
    original_scan = recovery._scan
    first_entered = threading.Event()
    first_release = threading.Event()
    second_scanned = threading.Event()
    second_entered_verify = threading.Event()
    guard = threading.Lock()
    active = 0
    peak = 0
    created: list[Path] = []
    failures: list[BaseException] = []

    def verify(archive_path: Path, secret_path: Path) -> None:
        nonlocal active, peak
        name = threading.current_thread().name
        with guard:
            active += 1
            peak = max(peak, active)
        try:
            if name == "first-backup" and not first_entered.is_set():
                first_entered.set()
                if not first_release.wait(10):
                    raise recovery.RecoveryError("timed out")
            if name == "second-backup":
                second_entered_verify.set()
            original_verify(archive_path, secret_path)
        finally:
            with guard:
                active -= 1

    def scan(data_path: Path, secret_path: Path | None = None) -> list[recovery._Entry]:
        entries = original_scan(data_path, secret_path)
        if threading.current_thread().name == "second-backup":
            second_scanned.set()
        return entries

    def worker() -> None:
        try:
            created.append(recovery.create(data, destination, secret, keep=2))
        except BaseException as exc:
            failures.append(exc)

    monkeypatch.setattr(recovery, "_verify_archive", verify)
    monkeypatch.setattr(recovery, "_scan", scan)
    first = threading.Thread(target=worker, name="first-backup")
    second = threading.Thread(target=worker, name="second-backup")
    blocked = False
    first.start()
    try:
        assert first_entered.wait(10)
        second.start()
        assert second_scanned.wait(10)
        blocked = not second_entered_verify.wait(0.5)
    finally:
        first_release.set()
        if second.ident is not None:
            second.join(timeout=30)
        first.join(timeout=30)

    assert blocked
    assert not first.is_alive()
    assert not second.is_alive()
    assert not failures
    assert len(created) == 2
    assert peak == 1
    assert second_entered_verify.is_set()
    owned = sorted(
        path
        for path in destination.iterdir()
        if recovery._OWN_BACKUP.fullmatch(path.name) is not None
    )
    assert len(owned) == 2
    assert old not in owned
    for archive in owned:
        original_verify(archive, secret)
    assert not [path for path in destination.iterdir() if path.name.startswith(".")]
