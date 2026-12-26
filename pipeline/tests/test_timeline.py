import json
from datetime import date, timedelta
from typing import Any

import pytest

from tests.support import FakeResponse, FakeSession, load_fixture
from wikipulse import legacy, timeline
from wikipulse.client import ApiError, WikimediaClient
from wikipulse.config import Settings

DAY = date(2024, 1, 15)


def _top(day: date) -> dict[str, Any]:
    data = load_fixture("pageviews_top_2024-01-15.json")
    item = data["items"][0]
    item.update(year=str(day.year), month=str(day.month), day=str(day.day))
    item["articles"] = item["articles"][:4]
    return data


def _configure(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, responses: list[FakeResponse]
) -> FakeSession:
    session = FakeSession(responses)
    client = WikimediaClient(settings, session=session)
    monkeypatch.setattr(timeline, "WikimediaClient", lambda _: client)
    settings.archive_legacy_hours = 0
    settings.archive_reserve_mb = 512
    settings.archive_histories = 0
    settings.archive_days = 1
    return session


def test_restart_after_failed_request_keeps_completed_days_and_does_not_refetch(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    yesterday = DAY - timedelta(days=1)
    session = _configure(
        settings,
        monkeypatch,
        [FakeResponse(200, _top(DAY)), FakeResponse(403), FakeResponse(200, _top(yesterday))],
    )
    settings.archive_days = 2
    with pytest.raises(ApiError):
        timeline.advance(settings, through=DAY)
    public = settings.data_dir / "timeline/public"
    assert json.loads((public / "index.json").read_text())["days"] == [str(DAY)]
    settings.archive_days = 1
    timeline.advance(settings, through=DAY)
    assert json.loads((public / "index.json").read_text())["days"] == [str(yesterday), str(DAY)]
    assert [url[-10:] for url, _ in session.calls] == ["2024/01/15", "2024/01/14", "2024/01/14"]
    assert not settings.db_path.exists()


def test_stop_at_api_boundary_and_skip_unavailable_day_without_losing_it(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = timeline.API_START
    later = start + timedelta(days=1)
    session = _configure(settings, monkeypatch, [FakeResponse(404), FakeResponse(200, _top(start))])
    settings.archive_days = 10
    timeline.advance(settings, through=later)
    timeline.advance(settings, through=later)
    public = settings.data_dir / "timeline/public"
    assert json.loads((public / "index.json").read_text()) == {
        "days": ["2015-07-01"],
        "gaps": ["2015-07-02"],
    }
    assert [url[-10:] for url, _ in session.calls] == ["2015/07/02", "2015/07/01"]
    with pytest.raises(ValueError, match="Modern end"):
        timeline.advance(settings, through=start - timedelta(days=1))
    for day in (start, date(2007, 12, 8)):
        with pytest.raises(ValueError, match="Desktop dates"):
            timeline.advance(settings, legacy_day=day)


def test_older_rankings_are_enriched_incrementally_and_preserve_real_zero(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    history = {
        "project": "en.wikipedia",
        "article": "YouTube",
        "granularity": "daily",
        "access": "all-access",
        "agent": "user",
        "timestamp": "2024011300",
        "views": 0,
    }
    session = _configure(
        settings,
        monkeypatch,
        [FakeResponse(200, _top(DAY)), FakeResponse(200, {"items": [history]}), FakeResponse(404)],
    )
    settings.archive_histories = 1
    timeline.advance(settings, through=DAY)
    path = settings.data_dir / "timeline/public/2024-01-15.json"
    first, second = json.loads(path.read_text())["articles"]
    assert (first["article"], first["rank"], first["views"]) == ("YouTube", 3, 502649)
    assert first["history"] == [None] * 26 + [0, None]
    assert "history" not in second
    settings.archive_days = 0
    timeline.advance(settings, through=DAY)
    timeline.advance(settings, through=DAY)
    assert json.loads(path.read_text())["articles"][1]["history"] == [None] * 28
    assert "Jared_Goff/daily/20231218/20240114" in session.calls[-1][0]


def test_low_space_leaves_last_index_intact(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _configure(settings, monkeypatch, [FakeResponse(200, _top(DAY))])
    timeline.advance(settings, through=DAY)
    index = settings.data_dir / "timeline/public/index.json"
    previous = index.read_bytes()
    settings.archive_reserve_mb = 10**15
    timeline.advance(settings, through=DAY)
    assert index.read_bytes() == previous
    assert len(session.calls) == 1


def test_legacy_prefers_far_boundary_then_advances_without_publishing_incomplete_files(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(settings, monkeypatch, [])
    settings.archive_days = 0
    settings.archive_legacy_hours = 1
    requests = []

    def raw(
        _: Settings, day: date, *, max_hours: int, max_bytes: int | None = None
    ) -> dict[str, Any] | None:
        requests.append((day, max_hours))
        if len(requests) == 1:
            return None
        if day != timeline.RAW_START:
            raise legacy.MissingDay("outage")
        return {
            "day": str(day),
            "hours": 7,
            "source": "desktop",
            "articles": [{"article": "Example", "rank": 1, "views": 9}],
        }

    monkeypatch.setattr(legacy, "advance", raw)
    timeline.advance(settings)
    index = settings.data_dir / "timeline/public/index.json"
    assert json.loads(index.read_text()) == {"days": [], "gaps": []}
    timeline.advance(settings)
    timeline.advance(settings)
    assert requests == [(timeline.RAW_START, 1)] * 2 + [(date(2015, 6, 30), 1)]
    assert json.loads(index.read_text()) == {"days": ["2007-12-09"], "gaps": ["2015-06-30"]}
    assert not settings.db_path.exists()


def test_legacy_byte_budget_is_forwarded_without_changing_default(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(settings, monkeypatch, [])
    settings.archive_days = 0
    settings.archive_legacy_hours = 1
    calls: list[tuple[date, int, int | None]] = []

    def raw(
        _: Settings, day: date, *, max_hours: int, max_bytes: int | None = None
    ) -> dict[str, Any] | None:
        calls.append((day, max_hours, max_bytes))
        return None

    monkeypatch.setattr(legacy, "advance", raw)
    timeline.advance(settings)
    timeline.advance(settings, legacy_bytes=0)
    timeline.advance(settings, legacy_bytes=2 * 1024**2)
    assert calls == [
        (timeline.RAW_START, 1, None),
        (timeline.RAW_START, 1, 0),
        (timeline.RAW_START, 1, 2 * 1024**2),
    ]
