import json
from datetime import date, timedelta

import duckdb
import pytest

from wikipulse import db
from wikipulse.events import build_events, cluster_day, store_events
from wikipulse.models import ContentUrls, Summary, UrlSet


def _insert_spike(
    connection: duckdb.DuckDBPyConnection,
    spike_id: str,
    article: str,
    views: int,
    day: date,
    *,
    baseline: float | None = 1000,
    z_score: float = 10,
    summary: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO spikes (
            spike_id, day, article, views, baseline, z_score, score,
            spike_type, features, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'Flash', '{}', ?)
        """,
        [spike_id, day, article, views, baseline, z_score, z_score, db.utc_now()],
    )
    db.upsert_meta(
        connection,
        article,
        Summary(
            type="standard",
            title=article.replace("_", " "),
            extract=summary,
            content_urls=ContentUrls(
                desktop=UrlSet(page=f"https://en.wikipedia.org/wiki/{article}")
            ),
        ),
    )


def _history(
    connection: duckdb.DuckDBPyConnection, article: str, day: date, prior: list[int]
) -> None:
    connection.executemany(
        "INSERT INTO article_daily VALUES (?, ?, ?, current_timestamp)",
        [(day - timedelta(days=len(prior) - i), article, value) for i, value in enumerate(prior)],
    )


def test_events_cluster_similar_articles_and_keep_singletons() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    for spike_id, article, views in (
        ("s1", "Space_Mission_Alpha", 2000),
        ("s2", "Space_Mission_Beta", 3000),
        ("s3", "Music_Awards_Alpha", 2500),
        ("s4", "Music_Awards_Beta", 1500),
        ("s5", "Mission_Alpha_Orchestra", 2200),
    ):
        _insert_spike(connection, spike_id, article, views, day)
    events = build_events(connection, day)

    sizes = sorted(len(event.members) for event in events)
    assert sizes == [1, 2, 2]
    space = next(event for event in events if len(event.members) == 2 and "Space" in event.label)
    assert space.label == "Space Mission Beta"
    assert space.members[0].spike_id == "s2"
    assert space.score == 3000
    assert [member.score for member in space.members] == [2000, 1000]

    stored = store_events(connection, events)
    assert stored == 3
    count = connection.execute("SELECT count(*) FROM events WHERE day = ?", [day]).fetchone()
    assert count == (3,)


def test_event_ids_are_deterministic() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    _insert_spike(connection, "s1", "Space_Mission_Alpha", 2000, day)
    _insert_spike(connection, "s2", "Space_Mission_Beta", 3000, day)

    first = build_events(connection, day)
    second = build_events(connection, day)

    assert [event.event_id for event in first] == [event.event_id for event in second]


def test_ranking_uses_total_excess_not_z_score_or_raw_traffic() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    _insert_spike(connection, "a", "Election_result", 81000, day, z_score=3)
    _insert_spike(connection, "b", "Presidential_debates", 71000, day, baseline=11000, z_score=5)
    _insert_spike(connection, "c", "2024_presidential_debates", 51000, day, z_score=50)
    _insert_spike(connection, "d", "Viral_meme", 3000, day, z_score=2000)
    _insert_spike(connection, "e", "No_baseline", 900000, day, baseline=None)
    _insert_spike(connection, "f", "Declining", 130000, day, baseline=150000)
    events = build_events(connection, day)
    assert [event.score for event in events] == [110000, 80000, 2000, 0, 0]
    assert events[0].label == "Presidential debates"


def test_summary_evidence_connects_different_titles_but_not_conflicting_editions() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    for article, summary in (
        ("Neil_Armstrong", "American astronaut who walked on the Moon on the Apollo 11 mission."),
        ("Buzz_Aldrin", "American astronaut who walked on the Moon during the Apollo 11 mission."),
        ("2022_FIFA_World_Cup", "The FIFA World Cup is an international football tournament."),
        ("2026_FIFA_World_Cup", "The FIFA World Cup is an international football tournament."),
    ):
        _insert_spike(connection, article, article, 5000, day, summary=summary)
    groups = [
        tuple(member.article for member in event.members) for event in build_events(connection, day)
    ]
    assert sorted(groups) == [
        ("2022_FIFA_World_Cup",),
        ("2026_FIFA_World_Cup",),
        ("Buzz_Aldrin", "Neil_Armstrong"),
    ]


@pytest.mark.parametrize(
    ("rocket_views", "grouped"),
    [
        ([100, 200, 400, 800, 1600], True),
        ([1600, 800, 400, 200, 100], False),
        ([100, 100, 100, 100, 100], False),
        ([400, 800, 1600], False),
    ],
)
def test_intermediate_similarity_requires_independent_prior_movement(
    rocket_views: list[int], grouped: bool
) -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    _insert_spike(
        connection,
        "a",
        "Neil_Armstrong",
        50000,
        day,
        summary="Pilot who walked on the Moon during the Apollo mission.",
    )
    _insert_spike(
        connection,
        "b",
        "Saturn_V",
        50000,
        day,
        summary="Rocket used to launch the Apollo mission to the Moon.",
    )
    _history(connection, "Neil_Armstrong", day, [200, 400, 800, 1600, 3200])
    _history(connection, "Saturn_V", day, rocket_views)
    for article in ("Neil_Armstrong", "Saturn_V"):
        _history(connection, article, day + timedelta(days=5), [50000, 700, 300, 100, 50])
    events = build_events(connection, day)
    assert (len(events) == 1) is grouped


def test_biography_boilerplate_and_identical_traffic_do_not_create_a_story() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    for article in ("Tom_Hanks", "Harrison_Ford"):
        _insert_spike(
            connection,
            article,
            article,
            50000,
            day,
            summary="An American actor and film producer known for his leading roles in films.",
        )
        _history(connection, article, day, [100, 200, 400, 800])
    assert len(build_events(connection, day)) == 2


def test_clustering_refreshes_old_spikes_without_re_detection_or_prediction_loss() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    _insert_spike(connection, "a", "Breaking_news", 4500, day)
    _insert_spike(connection, "b", "Weekly_series", 5000, day)
    _history(connection, "Breaking_news", day, [1000] * 20 + [5000])
    _history(connection, "Weekly_series", day, [1000] * 7 + [5000, *([1000] * 6)] * 2)
    connection.execute(
        """
        UPDATE spikes SET spike_type = 'Recurring', class_probability = 0.7,
            features = '{"rank":4,"spike_type":"Recurring","yoy_ratio":null}'
        WHERE spike_id = 'a'
        """
    )
    events = cluster_day(connection, day)
    assert [(event.label, event.event_type, event.score) for event in events] == [
        ("Weekly series", "Recurring", 4000),
        ("Breaking news", "Flash", 3500),
    ]
    assert cluster_day(connection, day) == events
    rows = connection.execute(
        "SELECT spike_type, score, class_probability, features FROM spikes ORDER BY spike_id"
    ).fetchall()
    assert rows[0][:3] == ("Flash", 3500, 0.7)
    assert json.loads(rows[0][3]) == {"rank": 4, "spike_type": "Flash", "yoy_ratio": None}
    assert rows[1][:2] == ("Recurring", 4000)
    assert json.loads(rows[1][3])["spike_type"] == "Recurring"


def test_shared_title_templates_are_not_the_same_subject() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    day = date(2026, 11, 25)
    for article in (
        "World_War_I",
        "World_War_II",
        "France_national_football_team",
        "Germany_national_football_team",
        "United_States_Navy",
        "United_States_Army",
    ):
        _insert_spike(connection, article, article, 5000, day)
    assert len(build_events(connection, day)) == 6
