"""Point-in-time inputs. Store dates and linked titles, not publisher text or match results."""

import json
import logging
import re
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, NamedTuple
from urllib.parse import urlencode

from wikipulse.client import ApiError, WikimediaClient, WikimediaError
from wikipulse.filters import is_article_title, normalize_title

logger = logging.getLogger(__name__)
KINDS = ("news", "event", "fixture", "release")


class Snapshot(NamedTuple):
    by_title: dict[str, dict[str, date]]
    available: frozenset[str]


type Signals = dict[date, Snapshot]
type Payload = dict[str, Any]
_LINK = re.compile(r"\[\[([^\[\]|#\n:]+)(?:[#|][^\]\n]*)?\]\]")
_MONTHS: list[str] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


def _revision(payload: Payload, cutoff: date) -> tuple[str, int]:
    revision = payload["query"]["pages"][0]["revisions"][0]
    stamp = datetime.fromisoformat(revision["timestamp"])
    text = revision["slots"]["main"]["content"]
    if not isinstance(text, str) or not stamp.tzinfo or stamp.astimezone(UTC).date() > cutoff:
        raise ValueError("Unavailable revision at origin")
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL), int(revision["revid"])


def _movies(text: str, year: int) -> list[tuple[str, date]]:
    month = day = 0
    result = []
    for row in re.split(r"^\|-", text, flags=re.MULTILINE):
        heading = re.search(r'aria-label="([A-Za-z]+)"', row)
        if heading and heading[1] in _MONTHS:
            month, day = _MONTHS.index(heading[1]) + 1, 0
        opening = re.search(r"^\|[^\n]*?\|\s*'''(\d{1,2})'''", row, re.MULTILINE)
        if opening:
            day = int(opening[1])
        movie = re.search(r"^\|\s*''\[\[([^\]|\n]+)", row, re.MULTILINE)
        if month and day and movie:
            result.append((movie[1], date(year, month, day)))
    return result


def _events(text: str, year: int) -> list[tuple[str, date]]:
    return [
        (title, date(year, _MONTHS.index(month) + 1, int(day)))
        for month, day, title in re.findall(
            r"^\|\s*([A-Za-z]+) (\d{1,2})\s*\n\|\s*\[\[([^\]|\n]+)", text, re.MULTILINE
        )
        if month in _MONTHS
    ]


def _fixtures(payload: Payload) -> list[tuple[str, date]]:
    result = []
    for match in payload["matches"]:
        if match.get("score") is not None:
            continue
        day = date.fromisoformat(match["date"])
        for club in (match["team1"], match["team2"]):
            name = re.sub(r" AFC$", " A.F.C.", re.sub(r" FC$", " F.C.", club))
            result.append((name, day))
    return result


def _sources(cutoff: date) -> dict[str, str]:
    stamp = f"{cutoff.year} {_MONTHS[cutoff.month - 1]} {cutoff.day}"
    articles = {"news": f"Portal:Current events/{stamp}"}
    end = cutoff + timedelta(days=8)
    for year in range(cutoff.year, end.year + 1):
        articles[f"movies-{year}"] = f"List of American films of {year}"
        articles[f"events-{year}"] = f"{year} in film"
    urls = {}
    for key, title in articles.items():
        params = urlencode(
            dict(
                action="query",
                prop="revisions",
                titles=title,
                rvprop="ids|timestamp|content",
                rvslots="main",
                rvstart=f"{cutoff}T23:59:59Z",
                rvlimit=1,
                format="json",
                formatversion=2,
            )
        )
        urls[key] = "https://en.wikipedia.org/w/api.php?" + params
    year = cutoff.year - int(cutoff.month < 7)
    season = f"{year}-{(year + 1) % 100:02d}"
    urls["football"] = (
        f"https://raw.githubusercontent.com/openfootball/football.json/master/{season}/en.1.json"
    )
    return urls


def capture(root: Path, client: WikimediaClient, cutoff: date) -> None:
    """Capture exactly once on issue day. Never reconstruct fixtures from a later schedule."""
    issue = cutoff + timedelta(days=1)
    path = root / "daily" / f"{cutoff}.json"
    if path.exists() or datetime.now(UTC).date() != issue:
        return
    rows: dict[str, dict[str, str]] = defaultdict(dict)
    sources: dict[str, str] = {}
    for key, url in _sources(cutoff).items():
        raw = root / "raw" / str(cutoff) / f"{key}.json"
        try:
            payload = client.get_json(url, raw)
            if key == "football":
                kind, pairs = "fixture", _fixtures(payload)
                sources[key] = url
            else:
                text, revision = _revision(payload, cutoff)
                if key == "news":
                    kind = "news"
                    pairs = [(name, cutoff) for name in _LINK.findall(text)]
                elif key.startswith("movies-"):
                    kind, pairs = "release", _movies(text, int(key[-4:]))
                else:
                    kind, pairs = "event", _events(text, int(key[-4:]))
                sources[key] = f"https://en.wikipedia.org/w/index.php?oldid={revision}"
        except (WikimediaError, KeyError, IndexError, TypeError, ValueError) as exc:
            logger.warning("Unavailable forecast input %s: %s", key, exc)
            if isinstance(exc, ApiError) and exc.status in (403, 429):
                break
            continue
        for title, day in sorted(pairs, key=lambda pair: pair[1]):
            if (kind == "news" or 1 <= (day - cutoff).days <= 8) and is_article_title(title):
                article = normalize_title(title)
                article = article[:1].upper() + article[1:]
                rows[article].setdefault(kind, str(day))
    now = datetime.now(UTC)
    if not sources or now.date() != issue:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as stream:
        json.dump({"observed": now.isoformat(), "sources": sources, "rows": rows}, stream)
    Path(stream.name).replace(path)


def history(root: Path, cutoff: date, lookback: int) -> Signals:
    """Match every training row to its own archived issue-day snapshot only."""
    snapshots: Signals = {}
    for path in sorted((root / "daily").glob("*.json")):
        day = date.fromisoformat(path.stem)
        if not 0 <= (cutoff - day).days <= lookback:
            continue
        doc = json.loads(path.read_text())
        seen = datetime.fromisoformat(doc["observed"])
        if seen.tzinfo and seen.astimezone(UTC).date() == day + timedelta(days=1):
            # At a year boundary one calendar can be downloaded while the
            # other fails. Absence is then unknown, not evidence of no event.
            kinds = {"news": "news", "movies": "release", "events": "event", "football": "fixture"}
            unavailable = {
                kinds[k.split("-")[0]] for k in _sources(day).keys() - doc["sources"].keys()
            }
            snapshots[day] = Snapshot(
                {
                    title: {k: date.fromisoformat(v) for k, v in items.items() if k in KINDS}
                    for title, items in doc["rows"].items()
                },
                frozenset(KINDS) - unavailable,
            )
    return snapshots


def candidates(snapshot: dict[str, dict[str, date]]) -> list[str]:
    """Reserve a few discovery slots per source without crowding out the base roster."""
    names: list[str] = []
    for kind in KINDS:
        matches = sorted((items[kind], title) for title, items in snapshot.items() if kind in items)
        names.extend(title for _, title in matches[:3])
    return names
