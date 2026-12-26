import json
from datetime import date
from pathlib import Path

import pytest

from tests.support import load_fixture
from wikipulse import pulse_signals as signals


def test_revision_rejects_future_cutoff_and_exposes_linked_news() -> None:
    payload = load_fixture("news.json")
    with pytest.raises(ValueError, match="Unavailable revision"):
        signals._revision(payload, date(2026, 12, 23))

    text, revid = signals._revision(payload, date(2026, 12, 24))
    assert revid == 1393192067
    assert "2026 Iran war" in signals._LINK.findall(text)


def test_events_reads_dated_award_ceremonies() -> None:
    text, _ = signals._revision(load_fixture("events-2027.json"), date(2026, 12, 24))
    assert ("32nd Critics' Choice Awards", date(2027, 1, 3)) in signals._events(text, 2027)


def test_movies_reads_release_schedule() -> None:
    text, _ = signals._revision(load_fixture("movies-2027.json"), date(2026, 12, 24))
    movies = signals._movies(text, 2027)
    assert ("Pendulum (2027 film)", date(2027, 1, 1)) in movies
    assert ("Hurricanna", date(2027, 1, 8)) in movies


def test_fixtures_keeps_scheduled_matches_and_skips_played_ones() -> None:
    fixtures = signals._fixtures(load_fixture("football.json"))
    assert ("Leeds United F.C.", date(2026, 12, 26)) in fixtures
    assert ("Coventry City F.C.", date(2026, 8, 21)) not in fixtures
    assert all(day != date(2026, 8, 21) for _, day in fixtures)


def test_history_accepts_only_issue_day_observations_inside_lookback(
    tmp_path: Path,
) -> None:
    daily = tmp_path / "daily"
    daily.mkdir()
    path = daily / "2026-12-24.json"
    rows = {"A": {"news": "2026-12-24"}}
    path.write_text(json.dumps({"observed": "2026-12-26T00:00:00Z", "rows": rows}))
    assert signals.history(tmp_path, date(2026, 12, 28), 10) == {}

    path.write_text(
        json.dumps(
            {
                "observed": "2026-12-25T12:00:00Z",
                "rows": rows,
                "sources": {"news": "revision", "movies-2026": "revision"},
            }
        )
    )
    assert signals.history(tmp_path, date(2026, 12, 28), 10) == {
        date(2026, 12, 24): signals.Snapshot(
            {"A": {"news": date(2026, 12, 24)}}, frozenset({"news"})
        )
    }
    assert signals.history(tmp_path, date(2026, 12, 23), 10) == {}
