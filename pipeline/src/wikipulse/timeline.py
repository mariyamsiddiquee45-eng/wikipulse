"""A resumable ranking archive, separate from the daily detection and training database."""

import argparse
import json
import logging
from collections.abc import Iterator
from datetime import date, timedelta
from itertools import islice
from pathlib import Path
from shutil import disk_usage
from typing import Any

from pydantic import ValidationError

from wikipulse import legacy
from wikipulse.client import ApiError, NotFoundError, WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.filters import is_article_title
from wikipulse.ingest import last_complete_day
from wikipulse.pulse import _write
from wikipulse.quality import DataQualityError, validate_article_daily, validate_top

logger = logging.getLogger(__name__)
API_START = date(2015, 7, 1)
RAW_START = date(2007, 12, 9)
DAY = timedelta(days=1)
_DETAIL_PAGES = 5


def _ranking(settings: Settings, client: WikimediaClient, day: date, retry: bool) -> dict[str, Any]:
    response = client.fetch_top(day, force=retry)
    if len(response.items) != 1 or response.items[0].date != day:
        raise DataQualityError(f"Mismatched top rankings for {day}")
    item = response.items[0]
    if item.project != "en.wikipedia" or item.access != "all-access":
        raise DataQualityError(f"Unexpected project or access on {day}")
    validate_top(item.articles)
    deny = settings.denylist_items
    articles = [
        row.model_dump()
        for row in sorted(item.articles, key=lambda row: row.rank)[:1000]
        if is_article_title(row.article, deny)
    ]
    if not articles:
        raise DataQualityError(f"Empty ranking for {day}")
    return {"day": str(day), "source": "api", "hours": 24, "articles": articles}


def _enrich(client: WikimediaClient, path: Path, day: date, budget: int) -> tuple[int, bool]:
    ranking = json.loads(path.read_text())
    rows = ranking["articles"][:_DETAIL_PAGES]
    start = max(day - 28 * DAY, API_START)
    for row in rows:
        if "history" in row:
            continue
        if not budget:
            return budget, False
        values: dict[date, int] = {}
        if day > start:
            budget -= 1
            try:
                response = client.fetch_article_daily(row["article"], start, day - DAY)
                validate_article_daily(response.items)
                for item in response.items:
                    if (
                        item.article != row["article"]
                        or not start <= item.date < day
                        or item.project != "en.wikipedia"
                        or item.agent != "user"
                        or item.access != "all-access"
                        or item.granularity != "daily"
                    ):
                        raise DataQualityError(f"Unexpected history on {day}")
                    values[item.date] = item.views
            except (ApiError, ValueError) as exc:
                if isinstance(exc, ApiError) and exc.status not in (400, 414):
                    raise
                # A bad title must not permanently block the rest of the archive.
                logger.warning("No usable history for %s: %s", row["article"], exc)
                values.clear()
        row["history"] = [values.get(day - n * DAY) for n in range(28, 0, -1)]
        _write(path, ranking)
    return budget, True


def _pending(
    newest: date, oldest: date, done: set[date], gaps: dict[str, str], today: date
) -> Iterator[date]:
    while newest >= oldest:
        if newest not in done and gaps.get(str(newest), "") <= str(today):
            yield newest
        newest -= DAY


def _space(settings: Settings) -> bool:
    if disk_usage(settings.data_dir).free < settings.archive_reserve_mb * 1024**2:
        logger.warning("Archive paused; %s MiB reserve", settings.archive_reserve_mb)
        return False
    return True


def advance(
    settings: Settings,
    *,
    through: date | None = None,
    legacy_day: date | None = None,
    legacy_bytes: int | None = None,
) -> None:
    """Advance both queues by one bounded batch; existing days survive interruptions."""
    cutoff = last_complete_day()
    end = through or cutoff
    if not API_START <= end <= cutoff:
        raise ValueError(f"Modern end must be between {API_START} and {cutoff}")
    if legacy_day and not RAW_START <= legacy_day < API_START:
        raise ValueError(f"Desktop dates must be between {RAW_START} and {API_START - DAY}")
    root = settings.data_dir / "timeline"
    public = root / "public"
    public.mkdir(parents=True, exist_ok=True)
    if not _space(settings):
        return
    progress = root / "progress.json"
    state = json.loads(progress.read_text()) if progress.exists() else {}
    done = {date.fromisoformat(p.stem) for p in public.glob("????-??-??.json")}
    detailed = set(state.get("detailed", [])).intersection(map(str, done))
    gaps = {k: v for k, v in state.get("gaps", {}).items() if date.fromisoformat(k) not in done}
    client = WikimediaClient(settings)
    try:
        pending = _pending(end, API_START, done, gaps, cutoff)
        for day in islice(pending, settings.archive_days):
            if not _space(settings):
                return
            try:
                record = _ranking(settings, client, day, str(day) in gaps)
            except NotFoundError:
                # A new day's data may still be on its way. Retry on the next tick.
                if day < cutoff:
                    gaps[str(day)] = str(cutoff + 7 * DAY)
                continue
            except (ValidationError, DataQualityError, WikimediaError) as exc:
                if isinstance(exc, ApiError):
                    raise  # Do not continue requesting after rate limiting or an outage.
                gaps[str(day)] = str(cutoff + DAY)
                logger.warning("Invalid ranking on %s: %s", day, exc)
                continue
            _write(public / f"{day}.json", record)
            done.add(day)
            gaps.pop(str(day), None)

        budget = settings.archive_histories
        for day in sorted(done, reverse=True):
            if not budget or day < API_START:
                break
            if day > end or str(day) in detailed:
                continue
            if not _space(settings):
                return
            budget, complete = _enrich(client, public / f"{day}.json", day, budget)
            if complete:
                detailed.add(str(day))

        if settings.archive_legacy_hours and _space(settings):
            raw = _pending(
                legacy_day or API_START - DAY, legacy_day or RAW_START, done, gaps, cutoff
            )
            target = next(raw, None)
            # Establish the far boundary without waiting for years of hourly files.
            if legacy_day is None and RAW_START not in done and str(RAW_START) not in gaps:
                target = RAW_START
            if target is not None:
                try:
                    result = legacy.advance(
                        settings,
                        target,
                        max_hours=settings.archive_legacy_hours,
                        max_bytes=legacy_bytes,
                    )
                except (legacy.MissingDay, NotFoundError):
                    gaps[str(target)] = str(cutoff + 30 * DAY)
                else:
                    if result is not None:
                        _write(public / f"{target}.json", result)
                        done.add(target)
                        gaps.pop(str(target), None)
    finally:
        _write(progress, {"gaps": gaps, "detailed": sorted(detailed)})
        _write(public / "index.json", {"days": sorted(map(str, done)), "gaps": sorted(gaps)})
        logger.info("Rankings: %d days, %d enriched, %d gaps", len(done), len(detailed), len(gaps))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=date.fromisoformat, help="Newest modern day to consider")
    parser.add_argument("--legacy-day", type=date.fromisoformat, help="Work on a specific raw day")
    args = parser.parse_args()
    advance(Settings(), through=args.through, legacy_day=args.legacy_day)
