import errno
import json
import multiprocessing
import os
import signal
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from multiprocessing.connection import Connection
from pathlib import Path
from threading import Thread
from typing import Any

import pytest

from wikipulse import automation as jobs
from wikipulse import pulse, timeline
from wikipulse.config import Settings

NOW = datetime(2026, 1, 10, 2, 15, tzinfo=UTC)


def _block_during_archive(settings: Settings, signal_ready: Connection) -> None:
    def stalled(_: Settings, *, legacy_bytes: int) -> None:
        signal_ready.send(legacy_bytes)
        signal.pause()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(timeline, "advance", stalled)
        patch.setattr(os, "getloadavg", lambda: (0, 0, 0))
        jobs.run(settings, "history")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_retries", "9999"),
        ("request_timeout_seconds", "inf"),
        ("request_delay_seconds", "nan"),
    ],
)
def test_invalid_network_limits_fail_at_startup(
    monkeypatch: pytest.MonkeyPatch, field: str, value: str
) -> None:
    monkeypatch.setenv("WIKIPULSE_" + field.upper(), value)
    with pytest.raises(ValueError, match=field):
        Settings()


def test_invalid_settings_do_not_print_supplied_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WIKIPULSE_MAX_RETRIES", "redacted-value-test")
    with pytest.raises(ValueError, match="max_retries") as error:
        Settings()
    assert "redacted-value-test" not in str(error.value)


def test_killed_writer_releases_locks_but_not_bandwidth_reservation(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.archive_daily_mb = 256
    settings.archive_legacy_hours = 1
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    worker = ctx.Process(target=_block_during_archive, args=(settings, writer))
    worker.start()
    writer.close()
    try:
        assert reader.poll(15)
        assert reader.recv() == 256 * jobs.MIB
        assert jobs.run(settings, "history") == "busy"
        assert jobs.run(settings, "backup") == "busy"
    finally:
        worker.kill()
        worker.join(timeout=10)
        reader.close()
    assert worker.exitcode == -signal.SIGKILL
    future = datetime.now(UTC) + timedelta(hours=2)
    assert "history interrupted" in jobs.health(settings, future)["alerts"]
    seen: list[int] = []
    monkeypatch.setattr(os, "getloadavg", lambda: (0, 0, 0))
    monkeypatch.setattr(timeline, "advance", lambda _, *, legacy_bytes: seen.append(legacy_bytes))
    jobs.run(settings, "history")
    assert seen == [0]
    assert "history interrupted" not in jobs.health(settings, future)["alerts"]


@pytest.mark.parametrize(
    "bad",
    [
        b"{",
        b"[]",
        b'{"status":"ok","success":"2026-01-10"}',
        b'{"status":"running","started":42}',
        b'{"status":"ok","success":"2026-02-30T12:31:03Z"}',
    ],
)
def test_bad_receipts_cannot_silence_monitor_or_permanently_stop_collection(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, bad: bytes
) -> None:
    settings.alert_url = ""
    ops = settings.data_dir / "operations"
    ops.mkdir(parents=True)
    for path in ("notified.json", "daily.json"):
        (ops / path).write_bytes(bad)
    jobs.run(settings, "monitor")
    assert "daily invalid receipt" in json.loads((ops / "notified.json").read_bytes())["alerts"]
    monkeypatch.setattr(jobs, "_execute", lambda *_: "completed")
    assert jobs.run(settings, "daily") == "completed"
    assert jobs.run(settings, "daily") == "not due"


@pytest.mark.parametrize("bad", [None, "bad", -1, True, 1.5])
def test_malformed_bandwidth_budget_fails_closed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, bad: object
) -> None:
    budget = settings.data_dir / "operations/legacy-budget.json"
    pulse._write(budget, {"date": str(datetime.now(UTC).date()), "reserved": bad})
    before = budget.read_bytes()
    monkeypatch.setattr(os, "getloadavg", lambda: (0, 0, 0))
    monkeypatch.setattr(timeline, "advance", lambda *_a, **_k: pytest.fail("unbounded download"))
    with pytest.raises(ValueError, match="reservation"):
        jobs.run(settings, "history")
    assert budget.read_bytes() == before
    assert "history failed" in jobs.health(settings, NOW)["alerts"]


@pytest.mark.parametrize("job", ["daily", "benchmark", "backup"])
def test_jobs_stop_at_disk_reserve(settings: Settings, job: str) -> None:
    settings.archive_reserve_mb = 10**12
    with pytest.raises(OSError, match="reserve"):
        jobs.run(settings, job)
    report = jobs.health(settings, NOW)
    assert "disk reserve reached" in report["alerts"]
    assert report["jobs"][job]["status"] == "failed"


def test_monitor_still_warns_when_state_volume_is_full(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    settings.alert_url = ""

    def full_disk(*args: Any) -> None:
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(pulse, "_write", full_disk)
    with pytest.raises(OSError, match="disk full"):
        jobs.run(settings, "monitor")
    assert "cannot save health report" in caplog.text


def test_monitor_rejects_future_dates_and_denies_cleartext_alerts(settings: Settings) -> None:
    data = settings.data_dir / "releases/current/data"
    settings.release_dir = settings.data_dir / "releases"
    pulse._write(data / "manifest.json", {"data_through": "2026-01-09"})
    pulse._write(
        data / "pulse/index.json", [{"mode": "issued", "issue": "2099-01-10", "advance": True}]
    )
    report = jobs.health(settings, NOW)
    assert "invalid public release" in report["alerts"]
    assert "advance issue overdue" in report["alerts"]
    pulse._write(data / "manifest.json", {"data_through": "2099-01-10"})
    assert "public rankings stale" in jobs.health(settings, NOW)["alerts"]
    settings.alert_url = "http://example.org/secret"
    with pytest.raises(ValueError, match="HTTPS"):
        jobs._monitor(settings, NOW)
    assert not (settings.data_dir / "operations/notified.json").exists()


def test_invalid_job_cannot_write_outside_private_directory(settings: Settings) -> None:
    with pytest.raises(ValueError, match="Unknown job"):
        jobs.run(settings, "../pulse/ledger/issued-2026-01-10")
    assert not (settings.data_dir / "pulse").exists()


def test_failed_ledger_flush_does_not_publish_or_leave_partial_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_disk(_: int) -> None:
        raise OSError(errno.ENOSPC, "disk full")

    issue = tmp_path / "ledger/issued-2026-01-10.json"
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", full_disk)
        with pytest.raises(OSError, match="disk full"):
            pulse._write(issue, {"id": "original"}, freeze=True)
    assert not list(issue.parent.iterdir())
    pulse._write(issue, {"id": "original"}, freeze=True)
    with pytest.raises(FileExistsError):
        pulse._write(issue, {"id": "changed"}, freeze=True)
    assert json.loads(issue.read_bytes()) == {"id": "original"}
    assert issue.stat().st_mode & 0o777 == 0o400


def test_slots_survive_restart_and_dont_backdate() -> None:
    prior = {"success": (NOW - timedelta(minutes=1)).isoformat(), "status": "ok"}
    assert jobs._due("daily", prior, NOW)
    assert not jobs._due("daily", prior, NOW - timedelta(seconds=1))
    assert not jobs._due("backup", prior, NOW)
    assert jobs._due("backup", prior, NOW + timedelta(days=1))
    assert not jobs._due("benchmark", prior, NOW + timedelta(days=6))
    assert jobs._due("benchmark", prior, NOW + timedelta(days=7))
    assert jobs._due("daily", {**prior, "status": "running"}, NOW - timedelta(seconds=1))


def test_locks_and_reservation_survive_a_failed_archive_pass(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = settings.data_dir
    settings.archive_daily_mb = 256
    settings.archive_legacy_hours = 2
    calls = []

    def advance(options: Settings, *, legacy_bytes: int) -> None:
        calls.append((options.archive_legacy_hours, legacy_bytes))
        if len(calls) == 1:
            raise OSError("simulated outage")

    monkeypatch.setattr(timeline, "advance", advance)
    monkeypatch.setattr(os, "getloadavg", lambda: (0, 0, 0))
    with jobs.exclusive(root / "publish.lock"):
        assert jobs.run(settings, "history") == "busy"
        assert jobs.run(settings, "backup") == "busy"
    with jobs.exclusive(root / "operations/locks/history.lock"):
        assert jobs.run(settings, "history") == "busy"
        assert jobs.run(settings, "backup") == "busy"
    with pytest.raises(OSError, match="outage"):
        jobs.run(settings, "history")
    assert "history failed" in jobs.health(settings, NOW)["alerts"]
    jobs.run(settings, "history")
    assert calls == [(1, 256 * 1024**2), (0, 0)]
    assert "history failed" not in jobs.health(settings, NOW)["alerts"]
    monkeypatch.setattr(os, "getloadavg", lambda: (1e8, 0, 0))
    assert jobs.run(settings, "history") == "paused: load"
    monkeypatch.setattr(os, "getloadavg", lambda: (0, 0, 0))
    settings.archive_reserve_mb = 10**12
    assert jobs.run(settings, "history") == "paused: disk"
    assert len(calls) == 2


def test_failed_publish_retries_before_next_slot_and_never_exposes_credentials(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    def publish(*args: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ValueError("private data")
        return "staged"

    monkeypatch.setattr(jobs, "_execute", publish)
    with pytest.raises(ValueError, match="private"):
        jobs.run(settings, "daily")
    assert "private" not in (settings.data_dir / "operations/daily.json").read_text()
    assert jobs.run(settings, "daily") == "staged"
    assert jobs.run(settings, "daily") == "not due"


def test_monitor_reports_real_served_watermark_and_notifies_on_recovery(settings: Settings) -> None:
    settings.heavy_challengers = False
    settings.mirror_dir = None
    settings.release_dir = settings.data_dir / "releases"
    messages: list[str] = []

    class Sink(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            messages.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))["text"]
            )
            self.send_response(503 if len(messages) == 1 else 204)
            self.end_headers()

    ops = settings.data_dir / "operations"
    ops.mkdir(parents=True)
    with HTTPServer(("127.0.0.1", 0), Sink) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            settings.alert_url = f"http://127.0.0.1:{server.server_port}/notify"
            with pytest.raises(RuntimeError, match="delivery"):
                jobs._monitor(settings, NOW)
            jobs._monitor(settings, NOW)
            jobs._monitor(settings, NOW)
            assert len(messages) == 2
            assert "public rankings stale" in messages[1]
            for job in ["daily", "backup", "history"]:
                pulse._write(ops / f"{job}.json", {"status": "ok", "success": NOW.isoformat()})
            data = settings.data_dir / "releases/current/data"
            pulse._write(data / "manifest.json", {"data_through": "2026-01-09"})
            pulse._write(
                data / "pulse/index.json",
                [{"issue": "2026-01-10", "mode": "issued", "advance": {"horizons": []}}],
            )
            jobs._monitor(settings, NOW)
            assert messages[-1] == "WikiPulse: recovered"
            assert jobs.health(settings, NOW)["ok"]
            assert not jobs.health(settings, NOW + timedelta(days=2))["ok"]
        finally:
            server.shutdown()
            thread.join()
