import errno
import gzip
import hashlib
import json
import os
import uuid
from pathlib import Path
from typing import Any

import pytest

from wikipulse import releases
from wikipulse.releases import ReleaseError, publish, rollback, verify


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _write_json(path: Path, document: object) -> bytes:
    payload = (
        json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return payload


def _write_text(path: Path, text: str) -> bytes:
    payload = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return payload


def _entry(dist: Path, relative: str) -> dict[str, object]:
    payload = (dist / "data" / relative).read_bytes()
    return {
        "path": relative,
        "sha256": _sha256(payload),
        "bytes": len(payload),
        "gzip_bytes": len(gzip.compress(payload, compresslevel=9, mtime=0)),
    }


def _make_dist(tmp_path: Path, name: str = "dist") -> Path:
    dist = tmp_path / name
    data = dist / "data"
    _write_text(
        dist / "index.html",
        "<!doctype html><html><body><div id='root'></div></body></html>",
    )
    _write_text(dist / "assets" / "app-abc123.js", "console.log('wikipulse');\n")
    _write_text(dist / "_headers", "/*\n  X-Content-Type-Options: nosniff\n")
    _write_text(dist / "404.html", "<!doctype html><title>Not found</title>")
    _write_text(
        data / "bootstrap.js",
        'window.__EDITION__={"editions":[{"day":"2026-12-01","count":1,"excess":1200}]};\n',
    )
    _write_json(
        data / "editions" / "2026-12-01.json",
        {"day": "2026-12-01", "articles": [{"article": "Space_Mission", "views": 3200}]},
    )
    _write_json(
        data / "days" / "2026-12-01.json",
        {
            "day": "2026-12-01",
            "events": [
                {
                    "id": "evt-1",
                    "label": "Space Mission",
                    "score": 2.4,
                    "type": "Flash",
                    "members": [{"article": "Space_Mission", "views": 3200}],
                }
            ],
        },
    )
    _write_json(
        data / "articles" / "sp" / "space-mission.json",
        {
            "title": "Space Mission",
            "slug": "space-mission",
            "history": [{"d": "2026-12-01", "v": 3200}],
        },
    )
    _write_json(
        data / "search" / "sp.json",
        {"prefix": "sp", "items": [{"slug": "space-mission", "title": "Space Mission"}]},
    )
    _write_json(data / "methods.json", {"schema_version": 1, "text": "Methods"})
    _write_json(data / "models.json", {"schema_version": 1, "models": []})
    _write_json(
        data / "status.json",
        {
            "schema_version": 1,
            "last_run": "2026-12-01T01:02:03Z",
            "ok": True,
            "warnings": [],
            "data_through": "2026-12-01",
        },
    )

    original = _write_json(
        data / "pulse" / "original" / "issued-2026-12-01.json",
        {
            "id": "issued-2026-12-01",
            "mode": "issued",
            "issue": "2026-12-01",
            "pages": [
                {
                    "article": "Space_Mission",
                    "forecast": {"outlook": [{"days": 1, "actual": None}]},
                }
            ],
        },
    )
    scored = _write_json(
        data / "pulse" / "issued-2026-12-01.json",
        {
            "id": "issued-2026-12-01",
            "mode": "issued",
            "issue": "2026-12-01",
            "pages": [
                {
                    "article": "Space_Mission",
                    "forecast": {"outlook": [{"days": 1, "actual": 3200}]},
                }
            ],
        },
    )
    replay = _write_json(
        data / "pulse" / "replay-2026-11-30.json",
        {"id": "replay-2026-11-30", "mode": "replay", "issue": "2026-11-30", "pages": []},
    )
    _write_json(
        data / "pulse" / "index.json",
        [
            {
                "id": "issued-2026-12-01",
                "mode": "issued",
                "issue": "2026-12-01",
                "sha256": _sha256(scored),
                "originalSha256": _sha256(original),
            },
            {
                "id": "replay-2026-11-30",
                "mode": "replay",
                "issue": "2026-11-30",
                "sha256": _sha256(replay),
            },
        ],
    )
    timeline_days = ["2015-07-01", "2026-12-01"]
    for day in timeline_days:
        _write_json(
            data / "timeline" / f"{day}.json",
            {
                "day": day,
                "source": "api" if day >= "2015-07-01" else "desktop",
                "hours": 24,
                "articles": [],
            },
        )
    _write_json(data / "timeline" / "index.json", {"days": timeline_days, "gaps": []})

    manifest_files = [
        "articles/sp/space-mission.json",
        "days/2026-12-01.json",
        "methods.json",
        "models.json",
        "search/sp.json",
        "status.json",
    ]
    manifest = {
        "schema_version": 1,
        "generated_at": "2026-12-01T00:00:00Z",
        "data_through": "2026-12-01",
        "first_day": "2026-12-01",
        "last_day": "2026-12-01",
        "days": ["2026-12-01"],
        "counts": {"days": 1, "events": 1, "articles": 1, "search_shards": 1, "files": 6},
        "files": [_entry(dist, relative) for relative in manifest_files],
    }
    _write_json(data / "manifest.json", manifest)
    return dist


def _read_manifest(dist: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(
        (dist / "data" / "manifest.json").read_text(encoding="utf-8")
    )
    return document


def _write_manifest(dist: Path, manifest: dict[str, Any]) -> None:
    _write_json(dist / "data" / "manifest.json", manifest)


def _refresh_manifest_entry(dist: Path, relative: str) -> None:
    manifest = _read_manifest(dist)
    payload = (dist / "data" / relative).read_bytes()
    for entry in manifest["files"]:
        if entry["path"] == relative:
            entry["sha256"] = _sha256(payload)
            entry["bytes"] = len(payload)
            entry["gzip_bytes"] = len(gzip.compress(payload, compresslevel=9, mtime=0))
            break
    else:
        raise AssertionError(f"Missing manifest entry for {relative}")
    _write_manifest(dist, manifest)


def _assert_valid_release_id(release_id: str) -> None:
    assert release_id.startswith("edition-")
    uuid.UUID(release_id.removeprefix("edition-"))


def test_publish_switches_relative_symlinks_and_rolls_back(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    verify(dist)

    first = publish(dist, root)
    _assert_valid_release_id(first)
    assert os.readlink(root / "current") == f"releases/{first}"
    assert not (root / "previous").exists()
    assert not (root / "previous").is_symlink()
    verify(root / "current")
    assert (root / releases.STATE_DIR / releases.MANIFESTS_DIR / f"{first}.json").is_file()
    assert not (root / "releases" / first / f"{first}.json").exists()

    _write_json(
        dist / "data" / "days" / "2026-12-01.json",
        {"day": "2026-12-01", "events": []},
    )
    _refresh_manifest_entry(dist, "days/2026-12-01.json")
    second = publish(dist, root)
    assert second != first
    assert os.readlink(root / "current") == f"releases/{second}"
    assert os.readlink(root / "previous") == f"releases/{first}"
    verify(root / "current")

    assert rollback(root) == first
    assert os.readlink(root / "current") == f"releases/{first}"
    assert os.readlink(root / "previous") == f"releases/{second}"
    verify(root / "current")
    assert rollback(root) == second
    assert os.readlink(root / "current") == f"releases/{second}"
    verify(root / "current")


def test_prune_keeps_previous_and_unrelated_directories(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    (root / "keep-me").mkdir(parents=True)
    (root / "note.txt").write_text("keep", encoding="utf-8")
    (root / "releases" / "notes").mkdir(parents=True)
    (root / "releases" / "edition-not-a-uuid").mkdir()
    (root / "releases" / "notes" / "readme.txt").write_text("keep", encoding="utf-8")

    ids = [publish(dist, root, keep=2) for _ in range(3)]
    assert os.readlink(root / "current") == f"releases/{ids[2]}"
    assert os.readlink(root / "previous") == f"releases/{ids[1]}"
    managed = {
        entry.name
        for entry in (root / "releases").iterdir()
        if entry.name != "notes" and entry.name != "edition-not-a-uuid"
    }
    assert managed == {ids[1], ids[2]}
    assert not (root / releases.STATE_DIR / releases.MANIFESTS_DIR / f"{ids[0]}.json").exists()
    assert (root / "keep-me").is_dir()
    assert (root / "note.txt").read_text(encoding="utf-8") == "keep"
    assert (root / "releases" / "notes" / "readme.txt").is_file()
    assert (root / "releases" / "edition-not-a-uuid").is_dir()

    fourth = publish(dist, root, keep=1)
    assert os.readlink(root / "current") == f"releases/{fourth}"
    assert os.readlink(root / "previous") == f"releases/{ids[2]}"
    assert (root / "releases" / fourth).is_dir()
    assert (root / "releases" / ids[2]).is_dir()
    assert not (root / "releases" / ids[1]).exists()
    assert rollback(root) == ids[2]
    verify(root / "current")


def test_publish_rejects_tampered_manifest_and_tampered_data(tmp_path: Path) -> None:
    root = tmp_path / "root"
    good = publish(_make_dist(tmp_path, "good"), root)
    current = os.readlink(root / "current")
    assert current == f"releases/{good}"

    tampered = _make_dist(tmp_path, "tampered-data")
    (tampered / "data" / "days" / "2026-12-01.json").write_text(
        '{"day":"2026-12-01","events":[{"label":"tampered"}]}\n', encoding="utf-8"
    )
    with pytest.raises(ReleaseError, match="mismatch"):
        publish(tampered, root)
    assert os.readlink(root / "current") == current

    size = _make_dist(tmp_path, "bad-size")
    manifest = _read_manifest(size)
    manifest["files"][0]["bytes"] = int(manifest["files"][0]["bytes"]) + 1
    _write_manifest(size, manifest)
    with pytest.raises(ReleaseError, match="Byte size mismatch"):
        publish(size, root)

    digest = _make_dist(tmp_path, "bad-digest")
    manifest = _read_manifest(digest)
    manifest["files"][0]["sha256"] = "0" * 64
    _write_manifest(digest, manifest)
    with pytest.raises(ReleaseError, match="SHA-256 mismatch"):
        publish(digest, root)

    traversal = _make_dist(tmp_path, "traversal")
    manifest = _read_manifest(traversal)
    manifest["files"][0]["path"] = "../outside.json"
    _write_manifest(traversal, manifest)
    with pytest.raises(ReleaseError, match="Unsafe path"):
        publish(traversal, root)

    status = _make_dist(tmp_path, "status")
    status_file = status / "data" / "status.json"
    document: dict[str, Any] = json.loads(status_file.read_text(encoding="utf-8"))
    document["ok"] = False
    _write_json(status_file, document)
    _refresh_manifest_entry(status, "status.json")
    with pytest.raises(ReleaseError, match="not ok"):
        publish(status, root)

    mismatch = _make_dist(tmp_path, "through-mismatch")
    mismatch_file = mismatch / "data" / "status.json"
    document = json.loads(mismatch_file.read_text(encoding="utf-8"))
    document["data_through"] = "2026-11-30"
    _write_json(mismatch_file, document)
    _refresh_manifest_entry(mismatch, "status.json")
    with pytest.raises(ReleaseError, match="does not match"):
        publish(mismatch, root)

    missing_index = _make_dist(tmp_path, "missing-index")
    (missing_index / "index.html").unlink()
    with pytest.raises(ReleaseError, match="Missing required file"):
        publish(missing_index, root)

    empty_bootstrap = _make_dist(tmp_path, "empty-bootstrap")
    (empty_bootstrap / "data" / "bootstrap.js").write_bytes(b"")
    with pytest.raises(ReleaseError, match="must not be empty"):
        publish(empty_bootstrap, root)

    assert os.readlink(root / "current") == current
    verify(root / "current")
    staging = root / releases.STATE_DIR / releases.STAGING_DIR
    assert list(staging.iterdir()) == []


def test_publish_rejects_source_symlinks_dotfiles_and_special_entries(tmp_path: Path) -> None:
    root = tmp_path / "root"
    first = publish(_make_dist(tmp_path, "good"), root)
    current = os.readlink(root / "current")

    linked = _make_dist(tmp_path, "linked")
    outside = tmp_path / "outside.js"
    outside.write_text("console.log('outside');\n", encoding="utf-8")
    (linked / "assets" / "linked.js").symlink_to(outside)
    with pytest.raises(ReleaseError, match="symbolic link"):
        publish(linked, root)

    hidden = _make_dist(tmp_path, "hidden")
    (hidden / ".env").write_text("PRIVATE=1\n", encoding="utf-8")
    with pytest.raises(ReleaseError, match="hidden"):
        publish(hidden, root)

    nested_hidden = _make_dist(tmp_path, "nested-hidden")
    (nested_hidden / "data" / ".private").write_text("private", encoding="utf-8")
    with pytest.raises(ReleaseError, match="hidden"):
        publish(nested_hidden, root)

    symlink_root = tmp_path / "linked-dist"
    symlink_root.symlink_to(_make_dist(tmp_path, "real-dist"))
    with pytest.raises(ReleaseError, match="real directory"):
        publish(symlink_root, root)

    if hasattr(os, "mkfifo"):
        special = _make_dist(tmp_path, "special")
        os.mkfifo(special / "assets" / "pipe")
        with pytest.raises(ReleaseError, match="non-regular"):
            publish(special, root)

    assert os.readlink(root / "current") == current
    assert os.readlink(root / "current") == f"releases/{first}"
    verify(root / "current")
    staging = root / releases.STATE_DIR / releases.STAGING_DIR
    assert list(staging.iterdir()) == []


def test_verify_rejects_corrupt_pulse_timeline_and_tree(tmp_path: Path) -> None:
    score = _make_dist(tmp_path, "bad-pulse-score")
    (score / "data" / "pulse" / "issued-2026-12-01.json").write_text(
        '{"id":"issued-2026-12-01","mode":"issued","changed":true}\n', encoding="utf-8"
    )
    with pytest.raises(ReleaseError, match="SHA-256 mismatch"):
        verify(score)

    original = _make_dist(tmp_path, "bad-pulse-original")
    (original / "data" / "pulse" / "original" / "issued-2026-12-01.json").write_text(
        '{"id":"issued-2026-12-01","mode":"issued","changed":true}\n', encoding="utf-8"
    )
    with pytest.raises(ReleaseError, match="original"):
        verify(original)

    missing_original_digest = _make_dist(tmp_path, "missing-original-digest")
    index_path = missing_original_digest / "data" / "pulse" / "index.json"
    index: list[dict[str, Any]] = json.loads(index_path.read_text(encoding="utf-8"))
    del index[0]["originalSha256"]
    _write_json(index_path, index)
    with pytest.raises(ReleaseError, match="Missing originalSha256"):
        verify(missing_original_digest)

    unsafe_pulse = _make_dist(tmp_path, "unsafe-pulse")
    unsafe_index: list[dict[str, Any]] = json.loads(
        (unsafe_pulse / "data" / "pulse" / "index.json").read_text(encoding="utf-8")
    )
    unsafe_index[0]["id"] = "issued-../../escape"
    _write_json(unsafe_pulse / "data" / "pulse" / "index.json", unsafe_index)
    with pytest.raises(ReleaseError, match="Unsafe pulse id"):
        verify(unsafe_pulse)

    missing_day = _make_dist(tmp_path, "missing-timeline-day")
    (missing_day / "data" / "timeline" / "2026-12-01.json").unlink()
    with pytest.raises(ReleaseError, match="Missing required file"):
        verify(missing_day)

    wrong_day = _make_dist(tmp_path, "wrong-timeline-day")
    _write_json(
        wrong_day / "data" / "timeline" / "2026-12-01.json",
        {"day": "2026-12-02", "source": "api", "hours": 24, "articles": []},
    )
    with pytest.raises(ReleaseError, match="does not match index"):
        verify(wrong_day)

    symlinked = _make_dist(tmp_path, "symlinked-release")
    target = tmp_path / "outside.json"
    target.write_text("{}", encoding="utf-8")
    (symlinked / "data" / "timeline" / "2026-12-01.json").unlink()
    (symlinked / "data" / "timeline" / "2026-12-01.json").symlink_to(target)
    with pytest.raises(ReleaseError, match="symbolic link"):
        verify(symlinked)


def test_rollback_refuses_corrupt_previous_tree(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    first = publish(dist, root)
    second = publish(dist, root)
    assert os.readlink(root / "current") == f"releases/{second}"
    assert os.readlink(root / "previous") == f"releases/{first}"

    previous_dir = root / "releases" / first
    (previous_dir / "data" / "days" / "2026-12-01.json").write_text(
        '{"day":"2026-12-01","events":[{"label":"corrupt"}]}\n', encoding="utf-8"
    )
    with pytest.raises(ReleaseError, match="tampered"):
        rollback(root)
    assert os.readlink(root / "current") == f"releases/{second}"
    assert os.readlink(root / "previous") == f"releases/{first}"

    manifest = root / releases.STATE_DIR / releases.MANIFESTS_DIR / f"{first}.json"
    manifest.unlink()
    with pytest.raises(ReleaseError, match="manifest"):
        rollback(root)
    assert os.readlink(root / "current") == f"releases/{second}"

    single_root = tmp_path / "single"
    only = publish(_make_dist(tmp_path, "single-dist"), single_root)
    with pytest.raises(ReleaseError, match="No previous release"):
        rollback(single_root)
    assert os.readlink(single_root / "current") == f"releases/{only}"


def test_publish_keeps_or_restores_a_valid_rollback(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    first = publish(dist, root)
    second = publish(dist, root)
    assert os.readlink(root / "previous") == f"releases/{first}"

    tampered_first = root / "releases" / first / "index.html"
    tampered_first.write_text("corrupt", encoding="utf-8")
    third = publish(dist, root)
    assert os.readlink(root / "current") == f"releases/{third}"
    assert os.readlink(root / "previous") == f"releases/{second}"
    assert rollback(root) == second
    verify(root / "current")

    other_root = tmp_path / "other"
    one = publish(_make_dist(tmp_path, "other-dist"), other_root)
    two = publish(_make_dist(tmp_path, "other-dist-2"), other_root)
    (other_root / "releases" / two / "index.html").write_text("corrupt", encoding="utf-8")
    three = publish(_make_dist(tmp_path, "other-dist-3"), other_root)
    assert os.readlink(other_root / "current") == f"releases/{three}"
    assert os.readlink(other_root / "previous") == f"releases/{one}"
    assert rollback(other_root) == one
    verify(other_root / "current")


def test_restart_recovers_interrupted_staging_and_preserves_unrelated_dirs(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    (root / "unrelated").mkdir(parents=True)
    (root / "releases" / "notes").mkdir(parents=True)
    state = root / releases.STATE_DIR
    staging = state / releases.STAGING_DIR
    stale = staging / "stage-interrupted"
    (stale / "partial").mkdir(parents=True)
    (stale / "partial" / "index.html").write_text("partial", encoding="utf-8")
    (root / f"{releases.LINK_TMP_PREFIX}dead").symlink_to("releases/missing")
    (root / "current").symlink_to("releases/edition-00000000-0000-0000-0000-000000000000")
    (root / "releases" / "notes" / "readme.txt").write_text("keep", encoding="utf-8")

    dist = _make_dist(tmp_path)
    release_id = publish(dist, root)
    assert os.readlink(root / "current") == f"releases/{release_id}"
    assert not stale.exists()
    assert not (root / f"{releases.LINK_TMP_PREFIX}dead").exists()
    assert (root / "unrelated").is_dir()
    assert (root / "releases" / "notes" / "readme.txt").is_file()
    verify(root / "current")

    bad = _make_dist(tmp_path, "bad-restart")
    (bad / "data" / "bootstrap.js").unlink()
    with pytest.raises(ReleaseError, match="Missing required file"):
        publish(bad, root)
    assert os.readlink(root / "current") == f"releases/{release_id}"
    assert list(staging.iterdir()) == []

    second = publish(dist, root)
    assert os.readlink(root / "previous") == f"releases/{release_id}"
    assert os.readlink(root / "current") == f"releases/{second}"


def test_cli_publish_and_rollback_output_ids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    assert releases._main(["publish", str(dist), str(root)]) == 0
    first = capsys.readouterr().out.strip()
    _assert_valid_release_id(first)
    assert os.readlink(root / "current") == f"releases/{first}"

    assert releases._main(["publish", str(dist), str(root), "--keep", "2"]) == 0
    second = capsys.readouterr().out.strip()
    assert second != first

    assert releases._main(["rollback", str(root)]) == 0
    restored = capsys.readouterr().out.strip()
    assert restored == first
    assert os.readlink(root / "current") == f"releases/{first}"

    bad = _make_dist(tmp_path, "cli-bad")
    (bad / "index.html").unlink()
    assert releases._main(["publish", str(bad), str(root)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error:" in captured.err
    assert os.readlink(root / "current") == f"releases/{first}"


@pytest.mark.parametrize(
    "relative",
    [
        "data/operations/health.json",
        "data/pulse/ledger/issued-2026-12-01.json",
        "wikipulse.duckdb",
        "assets/recovery.key",
        "assets/app.js.map",
        "data/pulse/history.gpg",
        "data/.private",
    ],
)
def test_private_artifacts_never_go_live(tmp_path: Path, relative: str) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    good = publish(dist, root)
    _write_text(dist / relative, "not for publication")
    with pytest.raises(ReleaseError, match="Unexpected"):
        verify(dist)
    with pytest.raises(ReleaseError, match="Unexpected"):
        publish(dist, root)
    assert os.readlink(root / "current") == f"releases/{good}"
    assert not (root / "current" / relative).exists()


def test_optional_followups_remain_available(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    followup = "data/after/space-mission.json"
    content = _write_json(dist / followup, [{"actual": 420}])
    root = tmp_path / "root"
    publish(dist, root)
    assert (root / "current" / followup).read_bytes() == content


def test_privately_linked_asset_and_overlapping_output_are_rejected(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    with pytest.raises(ReleaseError, match="outside"):
        publish(dist, dist / "releases")
    private = tmp_path / "recovery.key"
    private.write_text("must not be copied")
    (dist / "assets/disguised.js").hardlink_to(private)
    with pytest.raises(ReleaseError, match="hard link"):
        publish(dist, tmp_path / "root")
    assert not (tmp_path / "root/current").exists()


def test_simultaneous_rollback_and_publish_do_not_touch_staging(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    initial = publish(dist, root)
    current = publish(dist, root)
    with releases._writer(root):
        active = root / releases.STATE_DIR / releases.STAGING_DIR / "stage-in-progress"
        active.mkdir()
        with pytest.raises(ReleaseError, match="running"):
            publish(dist, root)
        with pytest.raises(ReleaseError, match="running"):
            rollback(root)
        assert active.is_dir()
        assert os.readlink(root / "current") == f"releases/{current}"
    assert rollback(root) == initial


def test_disk_full_during_switch_preserves_both_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "root"
    dist = _make_dist(tmp_path)
    previous = publish(dist, root)
    current = publish(dist, root)
    replace = os.replace

    def fail_switch(source: Path, destination: Path) -> None:
        if destination == root / "current":
            raise OSError(errno.ENOSPC, "disk full")
        replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_switch)
        with pytest.raises(ReleaseError, match="disk full"):
            publish(dist, root)
    assert os.readlink(root / "current") == f"releases/{current}"
    assert {p.name for p in (root / "releases").iterdir()} == {previous, current}
    assert rollback(root) == previous


def test_operator_files_protected_and_unlisted_asset_damage_detected(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    live = root / "current"
    live.write_text("operator file")
    with pytest.raises(ReleaseError, match="managed symlink"):
        publish(dist, root)
    assert live.read_text() == "operator file"
    live.unlink()
    assert releases._main(["verify", str(dist)]) == 0
    publish(dist, root)
    assert releases._main(["audit", str(root)]) == 0
    (live / "assets/app-abc123.js").write_text("corrupt")
    assert releases._main(["audit", str(root)]) == 1
    publish(dist, root)
    assert releases._main(["audit", str(root)]) == 0


def test_publish_copies_full_tree_and_keeps_release_immutable(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    root = tmp_path / "root"
    first = publish(dist, root)
    release_dir = root / "releases" / first
    assert sorted(
        str(path.relative_to(release_dir)) for path in release_dir.rglob("*") if path.is_file()
    ) == sorted(str(path.relative_to(dist)) for path in dist.rglob("*") if path.is_file())
    # Source files remain intact and a later source change does not alter the release.
    (dist / "index.html").write_text("changed", encoding="utf-8")
    assert "changed" not in (release_dir / "index.html").read_text(encoding="utf-8")
    manifest = root / releases.STATE_DIR / releases.MANIFESTS_DIR / f"{first}.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["id"] == first
    assert {entry["path"] for entry in payload["files"]} == {
        str(path.relative_to(release_dir)) for path in release_dir.rglob("*") if path.is_file()
    }
