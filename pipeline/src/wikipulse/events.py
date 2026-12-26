"""Group daily spikes using article text and earlier traffic, ranked by extra views."""

import hashlib
import json
import math
import re
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

import duckdb
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

from wikipulse import db
from wikipulse.features import RECURRENCE_DAYS, additional_views, classify_shape, periodic_peaks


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


@dataclass(frozen=True)
class _Story:
    member: EventMember
    editions: set[str]
    first_term: str | None
    title_terms: set[str]
    names: set[str]
    text: str
    trend: dict[date, float]


_WORD = re.compile(r"[^\W\d_]{3,}")
_EDITION = re.compile(r"\b(?:(?:18|19|20)\d{2}|[IVXL]+)\b")
_STOPWORDS = ENGLISH_STOP_WORDS | {"list", "born", "known"}
_GENERIC_NAMES = {"american", "british", "english", "united", "states"}


def _story(
    member: EventMember, description: str | None, summary: str | None, trend: dict[date, float]
) -> _Story:
    title = member.title.replace("_", " ")
    title_words = [word for word in _WORD.findall(title.casefold()) if word not in _STOPWORDS]
    title_terms = set(title_words) - _GENERIC_NAMES
    words = _WORD.findall(f"{title} {description or ''} {summary or ''}")
    names = {word.casefold() for word in words if word[0].isupper()}
    terms = (word.casefold() for word in words)
    return _Story(
        member=member,
        editions=set(_EDITION.findall(title)),
        first_term=title_words[0] if title_words else None,
        title_terms=title_terms,
        names=(names - _STOPWORDS - _GENERIC_NAMES) | title_terms,
        text=" ".join(term for term in terms if term not in _STOPWORDS),
        trend=trend,
    )


def _stories(connection: duckdb.DuckDBPyConnection, day: date) -> list[_Story]:
    rows = connection.execute(
        """
        WITH today AS (
            SELECT spike_id, article, views, baseline, z_score, class_probability,
                   rise_days, half_life_days, peak_ratio, days_since_last_spike
            FROM spikes WHERE day = ?
        ),
        history AS (
            SELECT article, list(day ORDER BY day) AS dates, list(views ORDER BY day) AS counts
            FROM article_daily SEMI JOIN today USING (article)
            WHERE day >= ? AND day < ?
            GROUP BY article
        )
        SELECT s.spike_id, s.article, s.views, s.baseline, s.z_score, s.class_probability,
               s.rise_days, s.half_life_days, s.peak_ratio, s.days_since_last_spike,
               m.title, m.description, m.summary, h.dates, h.counts
        FROM today s
        LEFT JOIN article_meta m USING (article)
        LEFT JOIN history h USING (article)
        ORDER BY s.article
        """,
        [day, day - timedelta(days=RECURRENCE_DAYS), day],
    ).fetchall()
    stories: list[_Story] = []
    for (
        spike_id,
        article,
        views,
        baseline,
        z_score,
        probability,
        rise,
        half_life,
        peak_ratio,
        days_since,
        title,
        description,
        summary,
        dates,
        counts,
    ) in rows:
        title = title or article.replace("_", " ")
        dates, counts = dates or [], counts or []
        # Today's common jump is guaranteed by selection and is not independent evidence.
        trend = {
            stamp: math.log1p(count)
            for stamp, count in zip(dates[-7:], counts[-7:], strict=True)
            if (day - stamp).days <= 7
        }
        dates.append(day)
        counts.append(views)
        base = baseline or 0.0
        shape = classify_shape(
            rise_days=rise,
            half_life_days=half_life,
            peak_ratio=peak_ratio if peak_ratio is not None else views / max(base, 1.0),
            baseline=base,
            days_since_last_spike=days_since,
            periodic=periodic_peaks(dates, counts),
        )
        member = EventMember(
            spike_id=spike_id,
            article=article,
            title=title,
            views=views,
            baseline=baseline,
            z_score=z_score,
            class_probability=probability,
            spike_type=shape,
            score=additional_views(views, baseline),
        )
        stories.append(_story(member, description, summary, trend))
    stories.sort(key=lambda story: (-story.member.score, story.member.article))
    return stories


def _co_moving(a: dict[date, float], b: dict[date, float]) -> bool:
    common = [stamp for stamp in a if stamp in b]
    if len(common) < 4:
        return False
    x, y = [a[stamp] for stamp in common], [b[stamp] for stamp in common]
    if min(max(x) - min(x), max(y) - min(y)) < math.log(1.5):
        return False
    return statistics.correlation(x, y) >= 0.8


def _related(a: _Story, b: _Story, similarity: float) -> bool:
    if a.editions and b.editions and a.editions.isdisjoint(b.editions):
        return False
    common = a.title_terms & b.title_terms
    if (
        a.first_term == b.first_term
        and len(common) >= 2
        and 2 * len(common) >= len(a.title_terms | b.title_terms)
    ):
        return True
    # Shared occupation or nationality in a pair of biographies is not a connection.
    if similarity < 0.20:
        return False
    anchors = a.names & b.names
    if len(anchors) < 2 or anchors <= common:
        return False
    return similarity >= 0.40 or _co_moving(a.trend, b.trend)


def build_events(connection: duckdb.DuckDBPyConnection, day: date) -> list[Event]:
    """Group a day's spikes only when every pair in the proposed event matches."""
    stories = _stories(connection, day)
    if not stories:
        return []
    similarity = None
    if len(stories) > 1 and any(story.text for story in stories):
        vectors = TfidfVectorizer(binary=True).fit_transform([story.text for story in stories])
        similarity = (vectors @ vectors.T).toarray()
    groups: list[list[int]] = []
    for index, story in enumerate(stories):
        for group in groups:
            if all(
                _related(story, stories[i], similarity[index, i] if similarity is not None else 0.0)
                for i in group
            ):
                group.append(index)
                break
        else:
            groups.append([index])

    events: list[Event] = []
    for group in groups:
        members = tuple(stories[i].member for i in group)
        top = members[0]
        identifiers = "|".join(sorted(member.spike_id for member in members))
        digest = hashlib.sha256(f"{day.isoformat()}|{identifiers}".encode()).hexdigest()[:12]
        event_id = f"{day:%Y%m%d}-{digest}"
        events.append(
            Event(
                event_id=event_id,
                day=day,
                label=top.title,
                score=round(sum(member.score for member in members), 3),
                event_type=top.spike_type,
                members=members,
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
    """Persist events and refresh the same scores and shapes used by article exports."""
    events = build_events(connection, day)
    with connection.cursor() as transaction:
        transaction.execute("BEGIN")
        if not events:
            transaction.execute("DELETE FROM events WHERE day = ?", [day])
        else:
            members = [member for event in events for member in event.members]
            transaction.execute(
                """
                UPDATE spikes AS s SET
                    score = u.score,
                    spike_type = u.shape,
                    features = CASE WHEN s.spike_type = u.shape THEN s.features
                        ELSE json_merge_patch(s.features, json_object('spike_type', u.shape))
                    END
                FROM (SELECT unnest(?) AS id, unnest(?) AS score, unnest(?) AS shape) AS u
                WHERE s.spike_id = u.id AND s.day = ?
                  AND (s.score <> u.score OR s.spike_type <> u.shape)
                """,
                [
                    [member.spike_id for member in members],
                    [member.score for member in members],
                    [member.spike_type for member in members],
                    day,
                ],
            )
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
