"""Optional private full downloads, never mixed with the public top-page rankings."""

import bz2
import hashlib
import json
import shutil
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from wikipulse import legacy, timeline
from wikipulse.client import NotFoundError, WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.ingest import last_complete_day
from wikipulse.pulse import _write

MIB = 1024 * 1024
FULL_START = date(2015, 5, 1)
DAILY_LIMIT = 1024 * MIB
HOURLY_LIMIT = 256 * MIB


def _check(path: Path) -> str:
    # Read the full stream to verify bzip CRCs, not just the header or the first block.
    if path.suffix == ".bz2":
        with bz2.open(path, "rb") as source:
            if not source.read(MIB):
                raise WikimediaError("Empty pageview dump")
            while source.read(MIB):
                pass
    with path.open("rb") as raw:
        return hashlib.file_digest(raw, "sha256").hexdigest()


def _fetch(client: WikimediaClient, work: Path, folder: Path, day: date) -> bool:
    files: list[tuple[str, str, str | None, int]]
    if day >= FULL_START:
        name = f"pageviews-{day:%Y%m%d}-user.bz2"
        url = f"https://dumps.wikimedia.org/other/pageview_complete/{day:%Y}/{day:%Y-%m}/{name}"
        files = [(name, url, None, DAILY_LIMIT)]
    else:
        hours = legacy._hours(client, folder.parent, work, day)
        if not hours:
            raise legacy.MissingDay(str(day))
        files = [(h.name, h.url, h.md5, HOURLY_LIMIT) for h in hours]
    folder.mkdir(exist_ok=True)
    fetched = False
    for name, url, md5, limit in files:
        path = folder / name
        receipt = path.with_suffix(".receipt")
        if path.exists() and receipt.exists():
            record = json.loads(receipt.read_bytes())
            if (
                record["bytes"] == path.stat().st_size
                and record["mtime"] == path.stat().st_mtime_ns
            ):
                continue
        if fetched:
            return False
        tmp = work / name
        size = client.download(url, tmp, max_bytes=limit, md5=md5)
        digest = _check(tmp)
        tmp.replace(path)
        _write(
            receipt,
            {"bytes": size, "sha256": digest, "mtime": path.stat().st_mtime_ns, "source": url},
        )
        fetched = True
    _write(folder / "complete.json", {"day": str(day), "files": [name for name, *_ in files]})
    return True


def advance(s: Settings) -> str:
    """Fetch at most one new raw file per pass; alternate latest and earliest gaps."""
    root = s.mirror_dir
    if not root:
        return "disabled"
    if root.resolve().is_relative_to(s.data_dir.resolve()):
        raise ValueError("Mirror belongs outside the data directory")
    root.mkdir(exist_ok=True, parents=True)
    progress = root / "progress.json"
    today = last_complete_day()
    state = json.loads(progress.read_bytes()) if progress.exists() else {}
    gaps = state.get("gaps", {})
    complete = {date.fromisoformat(p.parent.name) for p in root.glob("????-??-??/complete.json")}
    days = timeline._pending(today, timeline.RAW_START, complete, gaps, today)
    old = state.get("old", True)
    target = next(reversed(list(days)), None) if old else next(days, None)
    if target is None:
        return "caught up"
    spent = state.get("reserved", 0) if state.get("date") == str(today) else 0
    limit = DAILY_LIMIT if target >= FULL_START else HOURLY_LIMIT
    if limit + spent > s.mirror_daily_mb * MIB:
        return "paused: mirror budget"
    if shutil.disk_usage(root).free < s.archive_reserve_mb * MIB + limit:
        return "paused: disk"
    client = WikimediaClient(s.model_copy(update={"max_retries": 0}))
    state.update(date=str(today), reserved=spent + limit, old=not old)
    _write(progress, state)
    with TemporaryDirectory(dir=root) as staging:
        try:
            done = _fetch(client, Path(staging), root / str(target), target)
        except (legacy.MissingDay, NotFoundError):
            gaps[str(target)] = str(today + timedelta(days=1 if target >= FULL_START else 30))
            _write(progress, {**state, "gaps": gaps})
            return f"missing: {target}"
    gaps.pop(str(target), None)
    _write(progress, {**state, "gaps": gaps})
    return f"{target}: " + ("complete" if done else "partial")
