"""Unattended collector jobs. State is private; only a validated release is served."""

import argparse
import fcntl
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from wikipulse import mirror, pulse, recovery, timeline
from wikipulse.client import WikimediaError
from wikipulse.config import Settings

ROOT = Path(__file__).resolve().parents[3]
JOBS = ("daily", "history", "backup", "benchmark", "monitor", "mirror")
MIB = 1024 * 1024
logger = logging.getLogger(__name__)
type State = dict[str, Any]


class Busy(Exception):
    """Another worker owns this task or is snapshotting the database."""


def _read(path: Path) -> State:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("Expected a state object")
    return result


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Missing timestamp")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Expected timezone-aware timestamp")
    return stamp.astimezone(UTC)


def _job_state(path: Path) -> State:
    # Receipts are replaceable. Never use this recovery path for ledgers or byte budgets.
    try:
        row = _read(path)
        if row.get("status") == "running":
            _timestamp(row.get("started"))
        if row.get("status") == "ok" or row.get("success") is not None:
            _timestamp(row.get("success"))
        if row and row.get("status") not in ("running", "ok", "failed"):
            raise ValueError("Invalid job status")
    except (ValueError, OverflowError, RecursionError):
        logger.warning("Invalid scheduler receipt: %s", path.name)
        return {"status": "invalid"}
    return row


@contextmanager
def exclusive(path: Path) -> Generator[None]:
    """A kernel-owned lock releases automatically after interruption, including SIGKILL."""
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Busy(path.name) from exc
        yield


def _due(job: str, last: State, now: datetime) -> bool:
    if not last.get("success") or last.get("status") != "ok":
        return True
    previous = _timestamp(last["success"])
    if previous > now:
        return True
    if job == "daily":
        # Stick to the same UTC slots across restarts, not two hours after completion.
        return int((previous.timestamp() - 900) // 7200) < int((now.timestamp() - 900) // 7200)
    if job == "backup":
        return previous.date() < now.date()
    if job == "benchmark":
        return previous.date() + timedelta(days=7) <= now.date()
    return True


def health(s: Settings, now: datetime) -> State:
    """Report scheduler and *served* data age separately from pending private work."""
    root = s.data_dir
    ops = root / "operations"
    jobs = {j: _job_state(ops / f"{j}.json") for j in JOBS if j != "monitor"}
    issues = []
    for job, minutes in [
        ("daily", 180),
        ("history", 120),
        ("backup", 1560),
        ("benchmark", 11520),
        ("mirror", 180),
    ]:
        row = jobs[job]
        if (job == "benchmark" and not s.heavy_challengers) or (
            job == "mirror" and not s.mirror_dir
        ):
            continue
        if row.get("detail") in ("paused: disk", "paused: load") and row.get("status") == "ok":
            issues.append(f"{job} {row['detail']}")
        if row.get("status") == "invalid":
            issues.append(f"{job} invalid receipt")
        elif row.get("status") == "failed":
            issues.append(f"{job} failed")
        elif row.get("status") == "running" and now - _timestamp(row["started"]) > timedelta(
            minutes=110
        ):
            issues.append(f"{job} interrupted")
        elif not row.get("success") or not timedelta(0) <= now - _timestamp(
            row["success"]
        ) <= timedelta(minutes=minutes):
            issues.append(f"{job} overdue")
    release = (s.release_dir or root / "releases") / "current/data"
    day = issued = None
    try:
        through = date.fromisoformat(_read(release / "manifest.json")["data_through"])
        if through >= now.date():
            raise ValueError("Incomplete day")
        day = through.isoformat()
        records = json.loads((release / "pulse/index.json").read_bytes())
        if not isinstance(records, list):
            raise ValueError("Invalid watchlist index")
        issued = max(
            (
                date.fromisoformat(r["issue"]).isoformat()
                for r in records
                if r["mode"] == "issued" and r.get("advance")
            ),
            default=None,
        )
        if issued and issued > now.date().isoformat():
            issued = None
            raise ValueError("Future issue")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        issues.append("invalid public release")
    yesterday = now.date() - timedelta(days=1)
    # Allow publication lag, but never mistake an older successful release for fresh data.
    if not isinstance(day, str) or day < str(yesterday - timedelta(days=int(now.hour < 12))):
        issues.append("public rankings stale")
    if not isinstance(issued, str) or issued < str(yesterday + timedelta(days=int(now.hour >= 20))):
        issues.append("advance issue overdue")
    free = shutil.disk_usage(root if root.exists() else root.parent).free // MIB
    if free <= s.archive_reserve_mb:
        issues.append("disk reserve reached")
    return {
        "checked": now.isoformat(),
        "ok": not issues,
        "alerts": issues,
        "dataThrough": day,
        "issued": issued,
        "freeMiB": free,
        "jobs": jobs,
    }


def _monitor(s: Settings, now: datetime) -> None:
    ops = s.data_dir / "operations"
    report = health(s, now)
    # Alert even if the local health receipt cannot be written (for example ENOSPC).
    try:
        pulse._write(ops / "health.json", report)
    except OSError:
        report["alerts"].append("cannot save health report")
    path = ops / "notified.json"
    try:
        last = _read(path)
        sent = _timestamp(last.get("at")) if last else None
    except (ValueError, RecursionError, OverflowError):
        last, sent = {}, None
    alerts = report["alerts"]
    changed = alerts != last.get("alerts", [])
    repeat = alerts and (sent is None or sent > now or now - sent >= timedelta(days=1))
    if not (changed or repeat):
        return
    message = "WikiPulse: " + (", ".join(alerts) or "recovered")
    logger.warning("%s", message)
    if s.alert_url:
        url = urlparse(s.alert_url)
        local = url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")
        if not url.hostname or url.username is not None or (url.scheme != "https" and not local):
            raise ValueError("Use HTTPS or a loopback alert sink")
        try:
            with requests.post(
                s.alert_url, json={"text": message}, timeout=8, allow_redirects=False, stream=True
            ) as response:
                if not 200 <= response.status_code < 300:
                    raise RuntimeError("Alert delivery failed")
        except requests.RequestException:
            raise RuntimeError("Alert delivery failed") from None
    pulse._write(path, {"at": now.isoformat(), "alerts": alerts})


def _history(s: Settings, now: datetime) -> str:
    ops = s.data_dir / "operations"
    load = os.getloadavg()[0] / max(1, len(os.sched_getaffinity(0)))
    if load > s.archive_load_per_cpu:
        return "paused: load"
    if shutil.disk_usage(s.data_dir).free // MIB < s.archive_reserve_mb + 512:
        return "paused: disk"
    # Do not start a background download if the daily writer is active. It can
    # start at any time during an archive batch; the two stores are disjoint.
    with exclusive(s.data_dir / "publish.lock"):
        budget = ops / "legacy-budget.json"
        old = _read(budget)
        used = 0
        if budget.exists():
            if not isinstance(old.get("date"), str):
                raise ValueError("Invalid archive reservation")
            booked = date.fromisoformat(old["date"])
            amount = old.get("reserved")
            if booked > now.date() or type(amount) is not int or amount < 0:
                raise ValueError("Invalid archive reservation")
            if booked == now.date():
                used = amount
        limit = max(0, min(s.archive_daily_mb - used, s.archive_legacy_hours * 256))
        if limit >= 256:
            # Reserve before network I/O. A crash can lose allowance, never multiply it.
            pulse._write(budget, {"date": str(now.date()), "reserved": used + limit})
        else:
            limit = 0
    adjusted = s.model_copy(update={"archive_legacy_hours": limit // 256})
    timeline.advance(adjusted, legacy_bytes=limit * MIB)
    return f"archive pass; reserved {limit} MiB for legacy"


def _execute(s: Settings, job: str, now: datetime) -> str:
    root = s.data_dir
    if job in ("daily", "backup", "benchmark") and (
        shutil.disk_usage(root).free // MIB <= s.archive_reserve_mb
    ):
        raise OSError("Disk reserve reached")
    if job == "history":
        return _history(s, now)
    if job == "mirror":
        if os.getloadavg()[0] > s.archive_load_per_cpu * len(os.sched_getaffinity(0)):
            return "paused: load"
        return mirror.advance(s)
    if job == "backup":
        if not s.backup_secret or not s.backup_dir:
            raise ValueError("Set WIKIPULSE_BACKUP_DIR and WIKIPULSE_BACKUP_SECRET")
        return recovery.create(root, s.backup_dir, s.backup_secret, keep=s.backup_keep).name
    env = {
        **os.environ,
        "WIKIPULSE_DATA_DIR": str(root.resolve()),
        "OMP_NUM_THREADS": "2",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
    }
    if job == "daily":
        env["WIKIPULSE_HEAVY_CHALLENGERS"] = str(s.heavy_challengers)
        env["WIKIPULSE_RELEASE_DIR"] = str((s.release_dir or root / "releases").resolve())
        env["WIKIPULSE_SITE_URL"] = s.site_url or "http://127.0.0.1:4180"
        # The publisher holds the same lock as the one-shot collector.
        result = subprocess.run(  # noqa: S603 - fixed local script and flags
            [str(ROOT / "scripts/publish-daily.sh"), "--self-hosted", "--scheduled"],
            cwd=ROOT,
            env=env,
            check=False,
        )
        if result.returncode == 75:
            raise Busy("publish")
        result.check_returncode()
        return "daily check completed"
    if job == "benchmark":
        if not s.heavy_challengers:
            return "disabled"
        env["HF_HUB_OFFLINE"] = "1"
        for task in ("challengers", "pulse_trial"):
            subprocess.run(  # noqa: S603 - fixed modules in this environment
                [sys.executable, "-m", f"wikipulse.{task}"], cwd=ROOT, env=env, check=True
            )
        return "historical trials refreshed"
    raise ValueError("Unknown job")


def run(s: Settings, job: str, *, force: bool = False) -> str:
    """Execute a due job once, safely retrying interrupted and failed work."""
    if job not in JOBS:
        raise ValueError("Unknown job")
    ops = s.data_dir / "operations"
    ops.mkdir(exist_ok=True, parents=True, mode=0o700)
    now = datetime.now(UTC)
    state = ops / (job + ".json")
    try:
        with ExitStack() as stack:
            stack.enter_context(exclusive(ops / "locks" / (job + ".lock")))
            if job == "monitor":
                # Don't require a fresh "started" receipt before warning about a full disk.
                _monitor(s, now)
                return "health report updated"
            last = _job_state(state)
            if not force and not _due(job, last, now):
                return "not due"
            if job == "backup":
                for name in ("history", "benchmark", "monitor", "daily", "mirror"):
                    stack.enter_context(exclusive(ops / "locks" / (name + ".lock")))
                stack.enter_context(exclusive(s.data_dir / "publish.lock"))
            record = {
                "started": now.isoformat(),
                "success": last.get("success"),
                "status": "running",
            }
            pulse._write(state, record)
            try:
                detail = _execute(s, job, now)
            except Busy:
                pulse._write(state, last)
                raise
            except Exception as exc:
                pulse._write(state, {**record, "status": "failed", "error": type(exc).__name__})
                raise
            pulse._write(
                state,
                {
                    **record,
                    "status": "ok",
                    "detail": detail,
                    "success": now.isoformat(),
                    "finished": datetime.now(UTC).isoformat(),
                },
            )
            return detail
    except Busy:
        return "busy"


def main() -> None:
    """Run local jobs with no public network listeners or deployment credentials."""
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", choices=(*JOBS, "health", "init-key"))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    s = Settings()
    if args.job == "init-key":
        if not s.backup_secret or s.backup_secret.resolve().is_relative_to(s.data_dir.resolve()):
            parser.error("Choose a new WIKIPULSE_BACKUP_SECRET outside the data tree")
        s.backup_secret.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(s.backup_secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as output:
            output.write(secrets.token_hex(32) + "\n")
        return
    if args.job == "health":
        report = health(s, datetime.now(UTC))
        logger.info("%s", json.dumps(report, indent=2))
        if not report["ok"]:
            raise SystemExit(1)
        return
    try:
        result = run(s, args.job, force=args.force)
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.CalledProcessError,
        WikimediaError,
    ) as exc:
        # Do not echo an endpoint, request body or secret passed by a library.
        logger.error("%s failed: %s", args.job, type(exc).__name__)
        raise SystemExit(1) from None
    logger.info("%s: %s", args.job, result)


if __name__ == "__main__":
    main()
