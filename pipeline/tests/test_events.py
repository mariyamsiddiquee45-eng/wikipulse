from datetime import date

import duckdb

from wikipulse import db
from wikipulse.events import build_events, store_events
from wikipulse.models import ContentUrls, Summary, UrlSet


def _insert_spike(
    connection: duckdb.DuckDBPyConnection,
    spike_id: str,
    article: str,
    score: float,
    day: date,
) -> None:
    connection.execute(
        """
        INSERT INTO spikes (spike_id, day, article, views, score, spike_type, features, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [spike_id, day, article, 1000, score, "Flash", "{}", db.utc_now()],
    )
    db.upsert_meta(
        connection,
        article,
        Summary(
            type="standard",
            title=article.replace("_", " "),
            extract=f"{article} summary",
            content_urls=ContentUrls(
                desktop=UrlSet(page=f"https://en.wikipedia.org/wiki/{article}")
            ),
        ),
    )


def test_events_cluster_similar_articles_and_keep_singletons() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    for spike_id, article, score in (
        ("s1", "Space_Mission_Alpha", 10.0),
        ("s2", "Space_Mission_Beta", 20.0),
        ("s3", "Music_Awards_Alpha", 15.0),
        ("s4", "Music_Awards_Beta", 5.0),
        ("s5", "Mission_Alpha_Orchestra", 12.0),
    ):
        _insert_spike(connection, spike_id, article, score, day)
    events = build_events(connection, day)

    sizes = sorted(len(event.members) for event in events)
    assert sizes == [1, 2, 2]
    space = next(event for event in events if len(event.members) == 2 and "Space" in event.label)
    assert space.label == "Space Mission Beta"
    assert space.members[0].spike_id == "s2"
    assert space.score == 20.0

    stored = store_events(connection, events)
    assert stored == 3
    count = connection.execute("SELECT count(*) FROM events WHERE day = ?", [day]).fetchone()
    assert count == (3,)


def test_event_ids_are_deterministic() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    _insert_spike(connection, "s1", "Space_Mission_Alpha", 10.0, day)
    _insert_spike(connection, "s2", "Space_Mission_Beta", 20.0, day)

    first = build_events(connection, day)
    second = build_events(connection, day)

    assert [event.event_id for event in first] == [event.event_id for event in second]
