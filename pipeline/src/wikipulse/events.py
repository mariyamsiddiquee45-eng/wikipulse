"""Group spikes with strongly overlapping article titles on the same UTC day."""

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import duckdb

from wikipulse import db

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EventMember:
    spike_id: str
    article: str
    title: str
    views: int
    baseline: float | None
    z_score: float | None
    class_probability: float | None
    spike_type: str
    score: float


@dataclass(frozen=True)
class Event:
    event_id: str
    day: date
    label: str
    score: float
    event_type: str
    members: tuple[EventMember, ...]


def _spike_rows(connection: duckdb.DuckDBPyConnection, day: date) -> list[tuple[Any, ...]]:
    return connection.execute(
        """
        SELECT spike_id, article, views, baseline, z_score, class_probability,
               spike_type, score
        FROM spikes WHERE day = ? ORDER BY article
        """,
        [day],
    ).fetchall()


def _titles(connection: duckdb.DuckDBPyConnection, articles: Sequence[str]) -> dict[str, str]:
    if not articles:
        return {}
    placeholders = ", ".join("?" for _ in articles)
    rows = connection.execute(
        f"SELECT article, title FROM article_meta WHERE article IN ({placeholders})",  # noqa: S608
        list(articles),
    ).fetchall()
    return {str(row[0]): str(row[1]) for row in rows}


_TITLE_WORDS = re.compile(r"[^\W\d_]+")
_YEAR = re.compile(r"(?:18|19|20)\d{2}")
_STOPWORDS = frozenset(("and", "for", "from", "the", "with", "list"))


def _related(title_a: str, title_b: str) -> bool:
    years_a, years_b = set(_YEAR.findall(title_a)), set(_YEAR.findall(title_b))
    if years_a and years_b and years_a.isdisjoint(years_b):
        return False
    a = {word for word in _TITLE_WORDS.findall(title_a.casefold()) if len(word) > 2} - _STOPWORDS
    b = {word for word in _TITLE_WORDS.findall(title_b.casefold()) if len(word) > 2} - _STOPWORDS
    shared = len(a & b)
    return shared >= 2 and shared * 2 >= len(a | b)


def build_events(connection: duckdb.DuckDBPyConnection, day: date) -> list[Event]:
    """Group one day's co-spikes using title overlap, retaining unmatched articles."""
    rows = _spike_rows(connection, day)
    if not rows:
        return []
    articles = [str(row[1]) for row in rows]
    titles = _titles(connection, articles)
    members_raw = [
        EventMember(
            spike_id=str(row[0]),
            article=str(row[1]),
            title=titles.get(str(row[1]), str(row[1]).replace("_", " ")),
            views=int(row[2]),
            baseline=row[3],
            z_score=row[4],
            class_probability=row[5],
            spike_type=str(row[6]),
            score=float(row[7]),
        )
        for row in rows
    ]
    groups: list[list[EventMember]] = []
    for member in sorted(members_raw, key=lambda item: (-item.score, item.article)):
        for group in groups:
            if all(_related(member.title, other.title) for other in group):
                group.append(member)
                break
        else:
            groups.append([member])

    events: list[Event] = []
    for group in groups:
        members = sorted(group, key=lambda member: member.score, reverse=True)
        top = members[0]
        identifiers = "|".join(sorted(member.spike_id for member in members))
        digest = hashlib.sha256(f"{day.isoformat()}|{identifiers}".encode()).hexdigest()[:12]
        event_id = f"{day:%Y%m%d}-{digest}"
        events.append(
            Event(
                event_id=event_id,
                day=day,
                label=top.title,
                score=top.score,
                event_type=top.spike_type,
                members=tuple(members),
            )
        )
    events.sort(key=lambda event: (-event.score, event.event_id))
    return events


def member_payload(member: EventMember) -> dict[str, object]:
    """Return the JSON fields the export keeps for one event member."""
    return {
        "spike_id": member.spike_id,
        "article": member.article,
        "title": member.title,
        "views": member.views,
        "baseline": member.baseline,
        "z_score": member.z_score,
        "class_probability": member.class_probability,
        "type": member.spike_type,
        "score": member.score,
    }


def store_events(connection: duckdb.DuckDBPyConnection, events: Sequence[Event]) -> int:
    """Replace all events for the affected days and insert the new set."""
    days = sorted({event.day for event in events})
    for day in days:
        connection.execute("DELETE FROM events WHERE day = ?", [day])
    rows = [
        (
            event.event_id,
            event.day,
            event.label,
            event.score,
            event.event_type,
            json.dumps([member_payload(member) for member in event.members], sort_keys=True),
            db.utc_now(),
        )
        for event in events
    ]
    if rows:
        connection.executemany("INSERT OR REPLACE INTO events VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    return len(rows)


def cluster_day(
    connection: duckdb.DuckDBPyConnection,
    day: date,
) -> list[Event]:
    """Build and persist the events for one day."""
    events = build_events(connection, day)
    with connection.cursor() as transaction:
        transaction.execute("BEGIN")
        if not events:
            transaction.execute("DELETE FROM events WHERE day = ?", [day])
        store_events(transaction, events)
        if db.day_flags(transaction, day)[0]:
            transaction.execute("INSERT OR IGNORE INTO processed_days VALUES (?)", [day])
        transaction.execute("COMMIT")
    return events


def cluster_range(
    connection: duckdb.DuckDBPyConnection,
    start: date,
    end: date,
) -> list[Event]:
    """Build and persist events for every day in the range."""
    events: list[Event] = []
    current = start
    while current <= end:
        events.extend(cluster_day(connection, current))
        current += timedelta(days=1)
    return events
