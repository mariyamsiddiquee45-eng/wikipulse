"""Exact daily English desktop rankings from the historical pagecounts-raw dumps."""

import gzip
import logging
import re
import shutil
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
from pydantic import BaseModel, Field

from wikipulse.client import WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.filters import is_article_title
from wikipulse.models import TopArticle

logger = logging.getLogger(__name__)
_MIB = 1024 * 1024
_MAX_HOUR_MB = 256
_CHECKSUM = re.compile(r"([a-f0-9]{32})\s+(pagecounts-(\d{8}-\d{6})\.gz)")


class MissingDay(WikimediaError):
    """The archive has no observations of English desktop traffic for this UTC day."""


@dataclass(frozen=True)
class _Hour:
    name: str
    url: str
    md5: str
    slot: datetime


class _Daily(BaseModel):
    hours: int = Field(ge=0, le=24)
    articles: list[TopArticle]


def _headroom(settings: Settings, folder: Path, needed_mb: int) -> int:
    free = shutil.disk_usage(folder).free // _MIB - settings.archive_reserve_mb - needed_mb
    if free < 1:
        raise WikimediaError(f"Insufficient space over the archive disk reserve in {folder}")
    return free


def _can_download(remaining: int | None) -> bool:
    return remaining is None or remaining >= _MAX_HOUR_MB * _MIB


def _index(path: Path, month: str, base: str) -> list[_Hour]:
    files: dict[str, _Hour] = {}
    for line in path.read_text(encoding="ascii").splitlines():
        if "projectcounts-" in line:
            continue
        match = _CHECKSUM.fullmatch(line)
        if not match:
            raise WikimediaError(f"Malformed pagecounts index for {month}")
        md5, name, timestamp = match.groups()
        end = datetime.strptime(timestamp, "%Y%m%d-%H%M%S")
        if end.strftime("%Y-%m") != month:
            raise WikimediaError(f"Unexpected pagecounts date {name} in {month}")
        # The UTC timestamp is the end, sometimes skewed a few seconds either way.
        slot = end - timedelta(minutes=30)
        files[name] = _Hour(name, f"{base}/{name}", md5, slot)
    if not files:
        raise WikimediaError(f"Empty pagecounts index for {month}")
    return list(files.values())


def _hours(client: WikimediaClient, root: Path, staging: Path, day: date) -> list[_Hour]:
    tomorrow = day + timedelta(days=1)
    hours: list[_Hour] = []
    for month in sorted({day.strftime("%Y-%m"), tomorrow.strftime("%Y-%m")}):
        base = f"{client.settings.pagecounts_base_url.rstrip('/')}/{month[:4]}/{month}"
        cache = root / f"{month}.md5"
        if cache.exists():
            files = _index(cache, month, base)
        else:
            _headroom(client.settings, staging, 1)
            temporary = staging / "md5sums.txt"
            client.download(f"{base}/md5sums.txt", temporary, max_bytes=_MIB)
            files = _index(temporary, month, base)
            temporary.replace(cache)
        hours.extend(hour for hour in files if hour.slot.date() == day)
    return sorted(hours, key=lambda hour: hour.name)


def _database(staging: Path, spill_mb: int) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": "768MB",
            "preserve_insertion_order": False,
            "temp_directory": str(staging / "spill"),
            "max_temp_directory_size": f"{spill_mb}MB",
        }
    )


# Old dumps mix UTF-8 with percent escapes, including some invalid byte sequences.
# Preserve every valid English row, not just the hourly leaders, until the daily sum.
_EXTRACT = r"""
    COPY (
        SELECT CASE WHEN contains(title, '%')
                    THEN regexp_replace(trim(try(url_decode(title))), '\s+', '_', 'g')
                    ELSE title END AS article, views
        FROM read_csv($source, auto_detect=false, header=false, delim=' ', quote='',
                      columns={'project':'VARCHAR','title':'VARCHAR',
                               'views':'UBIGINT','size':'VARCHAR'},
                      store_rejects=true, rejects_limit=1)
        WHERE project='en' AND title IS NOT NULL AND views > 0
    ) TO $target (FORMAT PARQUET, COMPRESSION ZSTD)
"""


def _extract(
    client: WikimediaClient,
    hour: _Hour,
    staging: Path,
    target: Path,
    max_bytes: int | None = None,
) -> int:
    # Allow space for both the compressed input and the pending Parquet checkpoint.
    spill_mb = _headroom(client.settings, staging, 2 * _MAX_HOUR_MB)
    archive = staging / "incoming.gz"
    temporary = staging / "counts.parquet"
    limit = _MAX_HOUR_MB * _MIB
    if max_bytes is not None:
        limit = min(limit, max_bytes)
    downloaded = client.download(hour.url, archive, max_bytes=limit, md5=hour.md5)
    with _database(staging, spill_mb) as db:
        params = {"source": str(archive), "target": str(temporary)}
        count = db.execute(_EXTRACT, params).fetchone()
        if count == (0,):
            if db.execute("SELECT 1 FROM reject_errors LIMIT 1").fetchone():
                raise WikimediaError(f"Malformed pagecounts in {hour.name}")
            # Outages include checksummed gzip files with empty payloads.
            temporary.unlink()
            target.with_suffix(".empty").touch()
        else:
            temporary.replace(target)
    archive.unlink()
    logger.info("Processed %s", hour.name)
    return downloaded


def _aggregate(settings: Settings, staging: Path, paths: list[str], hours: int) -> _Daily:
    if not hours:
        return _Daily(hours=0, articles=[])
    with _database(staging, _headroom(settings, staging, 1)) as db:
        rows = db.execute(
            """
            SELECT article, sum(views) AS total FROM read_parquet(?)
            WHERE article IS NOT NULL AND article <> ''
            GROUP BY article ORDER BY total DESC, article LIMIT 1000
            """,
            [paths],
        ).fetchall()
    return _Daily(
        hours=hours,
        articles=[
            TopArticle(article=article, views=views, rank=rank)
            for rank, (article, views) in enumerate(rows, 1)
        ],
    )


def _healthy_checkpoint(path: Path) -> bool:
    try:
        with duckdb.connect() as db:
            db.execute(
                "SELECT sum(hash(article, views)) FROM read_parquet(?)", [str(path)]
            ).fetchall()
    except duckdb.Error as exc:
        if type(exc) is duckdb.Error or isinstance(
            exc,
            (
                duckdb.InvalidInputException,
                duckdb.BinderException,
                duckdb.ConversionException,
                duckdb.TypeMismatchException,
                duckdb.OutOfRangeException,
            ),
        ):
            return False
        raise
    return True


def _collect(
    settings: Settings,
    day: date,
    work: Path,
    max_hours: int,
    max_bytes: int | None = None,
) -> _Daily | None:
    staging = work / "staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        # Retry a failed hour on the next budgeted pass, not inside the same reservation.
        client = WikimediaClient(
            settings if max_bytes is None else settings.model_copy(update={"max_retries": 0})
        )
        paths = []
        slots = set()
        remaining = max_bytes
        for hour in _hours(client, work.parent, staging, day):
            target = work / f"{hour.name}.parquet"
            if target.with_suffix(".empty").exists():
                continue
            if target.exists() and not _healthy_checkpoint(target):
                logger.warning("Discarding damaged pagecounts checkpoint %s", target)
                target.unlink()
            if not target.exists():
                if max_hours <= 0 or not _can_download(remaining):
                    return None
                used = _extract(client, hour, staging, target, max_bytes=remaining)
                max_hours -= 1
                if remaining is not None:
                    remaining -= used
                if not target.exists():
                    continue
            paths.append(str(target))
            slots.add(hour.slot.hour)
        return _aggregate(settings, staging, paths, len(slots))
    finally:
        shutil.rmtree(staging)


def _eligible(title: str, denylist: frozenset[str]) -> bool:
    # Raw requests predate the Image: to File: rename and include non-page URL paths.
    key = title.casefold()
    return (
        key not in {"-", "main_page"}
        and not key.startswith(("/", ":", "http://", "https://", "image:", "media:"))
        and "_talk:" not in key
        and title.isprintable()
        and is_article_title(title, denylist)
    )


def advance(
    settings: Settings,
    day: date,
    *,
    max_hours: int,
    max_bytes: int | None = None,
) -> dict[str, Any] | None:
    """Checkpoint bounded hourly files and bytes; return a completed day or None."""
    work = settings.data_dir / "timeline" / "legacy" / day.isoformat()
    cache = work.with_suffix(".json.gz")
    daily: _Daily | None
    try:
        if cache.exists():
            daily = _Daily.model_validate_json(gzip.decompress(cache.read_bytes()))
        elif (max_hours <= 0 or not _can_download(max_bytes)) and not work.exists():
            return None
        else:
            daily = _collect(settings, day, work, max_hours, max_bytes=max_bytes)
            if daily is None:
                return None
            # Retain only the small ranking, even if the caller dies before publishing it.
            temporary = work / "result.tmp"
            temporary.write_bytes(gzip.compress(daily.model_dump_json().encode(), mtime=0))
            temporary.replace(cache)
        if work.exists():
            shutil.rmtree(work)
    except (OSError, EOFError, ValueError, zlib.error, duckdb.Error) as exc:
        raise WikimediaError(f"Cannot import pagecounts for {day}: {exc}") from exc
    if not daily.hours:
        raise MissingDay(f"No desktop pagecounts for {day}")
    denylist = settings.denylist_items
    return {
        "day": day.isoformat(),
        "source": "desktop",
        "hours": daily.hours,
        "articles": [
            row.model_dump() for row in daily.articles if _eligible(row.article, denylist)
        ],
    }
