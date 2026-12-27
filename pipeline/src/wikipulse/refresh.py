"""Prepare one coherent UTC edition. Only the publisher may mark it released."""

import hashlib
import json
import logging
import sys
from datetime import date, timedelta

from wikipulse import db, pulse, pulse_inputs
from wikipulse.client import NotFoundError, WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.export import SCHEMA_DIR
from wikipulse.ingest import last_complete_day
from wikipulse.local import train_local
from wikipulse.run_daily import run_daily

logger = logging.getLogger(__name__)


def _current(settings: Settings, day: date) -> bool:
    status = settings.export_dir / "status.json"
    if not status.exists() or not (settings.export_dir / "manifest.json").exists():
        return False
    report = json.loads(status.read_text())
    return bool(report["ok"] and report["data_through"] == str(day))


def _update(settings: Settings, client: WikimediaClient, day: date) -> None:
    with db.connect(settings) as connection:
        row = connection.execute("SELECT count(*), max(day) FROM processed_days").fetchone()
    trained = bool(row and row[0] >= 42)
    # A bounded warm start is not a substitute for the configured coverage.
    receipt = settings.data_dir / "operations/coverage.json"
    previous = json.loads(receipt.read_bytes()) if receipt.exists() else {}
    cap = settings.max_candidates_per_day
    expand = bool(previous and previous["limit"] and (not cap or previous["limit"] < cap))
    if (
        not expand
        and _current(settings, day)
        and (not trained or (settings.export_dir / "models.json").exists())
    ):
        return
    # After a short outage process the missed editions too. Never invent past predictions.
    window = settings.publish_window_days
    if expand:
        first = date.fromisoformat(previous["start"])
        window = max(window, min((day - first).days + 1, settings.publish_ingest_days))
    if row and row[1]:
        window = max(window, min((day - row[1]).days, settings.publish_ingest_days))
    summary = run_daily(
        settings,
        client=client,
        ingest_days=settings.publish_ingest_days,
        window_days=window,
        defer_export=trained,
    )
    if summary.data_through != str(day) or last_complete_day() != day:
        raise WikimediaError(f"Daily data changed while preparing {day}; retry next check")
    if trained:
        # A fresh server can forecast without ever having the original labeled archive.
        labels = SCHEMA_DIR.parent / "labels/labels.csv"
        train_local(
            settings,
            labels if (settings.models_dir / "classifier.json").exists() else None,
            settings.reports_dir / "label-research/ai-proposals.jsonl",
        )
    if not _current(settings, day):
        raise WikimediaError(f"No validated export for {day}")
    pulse._write(receipt, {"start": str(day - timedelta(days=window - 1)), "limit": cap})


def prepare(settings: Settings) -> str | None:
    """Return a release key, or no key while the latest complete ranking is unavailable."""
    day = last_complete_day()
    client = WikimediaClient(settings)
    try:
        pulse_inputs.ranking(settings, client, day)
    except (NotFoundError, pulse_inputs.InvalidRanking) as exc:
        logger.info("Waiting for Wikimedia rankings for %s; keeping the last release", day)
        if (settings.data_dir / "pulse/ledger").is_dir():
            pulse.run(settings, score_only=True)
        if isinstance(exc, pulse_inputs.InvalidRanking):
            raise
        return None
    _update(settings, client, day)
    pulse.run(settings, expected_cutoff=day)
    if last_complete_day() != day:
        raise WikimediaError("UTC day changed before publication; retry next check")
    # Also publish progress made by the independent archive and evaluation jobs.
    digest = hashlib.sha256((settings.export_dir / "manifest.json").read_bytes())
    digest.update((settings.data_dir / "pulse/public/index.json").read_bytes())
    digest.update(settings.site_url.encode())
    web = SCHEMA_DIR.parent / "web"
    for pattern in (
        "index.html",
        "package-lock.json",
        "src/**/*.tsx",
        "src/**/*.ts",
        "src/**/*.css",
        "scripts/*.mjs",
        "public/_headers",
        "public/theme.js",
        "public/favicon.svg",
    ):
        for file in sorted(web.glob(pattern)):
            if ".test." not in file.name and file.name != "generated.ts":
                digest.update(str(file.relative_to(web)).encode())
                digest.update(file.read_bytes())
    for name in (
        "pulse/public/league.json",
        "operations/coverage.json",
        "timeline/public/index.json",
        "timeline/progress.json",
        "reports/challengers.json",
    ):
        path = settings.data_dir / name
        if path.exists():
            digest.update(path.read_bytes())
    return f"{day}-{digest.hexdigest()}"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    key = prepare(Settings())
    if key:
        sys.stdout.write(key + "\n")
