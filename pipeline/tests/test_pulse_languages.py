"""Cutoff, missingness and cache behavior using abbreviated Wikimedia responses."""

from datetime import date, timedelta
from typing import Any

import pandas as pd

from tests.support import FakeResponse, FakeSession
from wikipulse.client import WikimediaClient
from wikipulse.config import Settings
from wikipulse.pulse_languages import collect, first_rise

_CUTOFF = date(2026, 12, 11)
_YESTERDAY = _CUTOFF - timedelta(days=1)
_LINKS = {
    "entities": {
        "Q3523851": {
            "type": "item",
            "id": "Q3523851",
            "sitelinks": {
                "enwiki": {"site": "enwiki", "title": "Nagma", "badges": []},
                "hiwiki": {"site": "hiwiki", "title": "नगमा", "badges": []},
                "jawiki": {"site": "jawiki", "title": "ナグマ", "badges": []},
            },
        }
    }
}


def _item(language: str, title: str, day: date, views: int) -> dict[str, Any]:
    return {
        "project": f"{language}.wikipedia",
        "article": title,
        "granularity": "daily",
        "timestamp": f"{day:%Y%m%d}00",
        "access": "all-access",
        "agent": "user",
        "views": views,
    }


def test_offline_replay_excludes_later_counts_and_incomplete_revisions(settings: Settings) -> None:
    hindi = _item("hi", "नगमा", _CUTOFF, 18)
    japanese = _item("ja", "ナグマ", _CUTOFF, 0)
    session = FakeSession(
        [
            FakeResponse(200, _LINKS),
            FakeResponse(200, {"items": [_item("hi", "नगमा", _YESTERDAY, 15), hindi]}),
            FakeResponse(200, {"items": [japanese]}),
            FakeResponse(404),
            FakeResponse(200, {"batchcomplete": True, "query": {"pages": [{"pageid": 38950}]}}),
            FakeResponse(
                200,
                {
                    "batchcomplete": True,
                    "query": {"pages": [{"pageid": 4222773}]},
                    "continue": {"rvcontinue": "more"},
                },
            ),
        ]
    )
    history = pd.DataFrame(
        [("Nagma", _CUTOFF, 120), ("Nagma", _YESTERDAY, 100), ("Other", _CUTOFF, 80)],
        columns=["article", "day", "views"],
    )
    frame, pages = collect(
        settings, WikimediaClient(settings, session), history, ["Nagma"], _CUTOFF
    )
    assert frame.to_records(index=False).tolist() == [
        ("Nagma", _YESTERDAY, "hi", 15),
        ("Nagma", _CUTOFF, "hi", 18),
        ("Nagma", _CUTOFF, "ja", 0),
    ]
    assert list(pages) == ["Nagma"]
    en, hi, ja = pages["Nagma"]
    assert en["series"] == [None] * 26 + [100, 120]
    assert hi["title"] == "नगमा"
    assert hi["series"] == [None] * 26 + [15, 18]
    assert ja["series"] == [None] * 27 + [0]
    assert [en["edits"], hi["edits"], ja["edits"]] == [None, 0, None]

    replay, earlier = collect(settings, None, history, ["Nagma"], _YESTERDAY)
    assert replay.to_records(index=False).tolist() == [("Nagma", _YESTERDAY, "hi", 15)]
    assert [entry["series"][-1] for entry in earlier["Nagma"]] == [100, 15]
    assert all(entry["edits"] is None for entry in earlier["Nagma"])


def test_refresh_fetches_only_the_new_day_without_double_counting(settings: Settings) -> None:
    history = pd.DataFrame(columns=["article", "day", "views"])
    session = FakeSession(
        [
            FakeResponse(200, _LINKS),
            FakeResponse(200, {"items": [_item("hi", "नगमा", _YESTERDAY, 15)]}),
            FakeResponse(200, {"items": [_item("ja", "ナグマ", _YESTERDAY, 0)]}),
            FakeResponse(404),
            FakeResponse(404),
            FakeResponse(200, {"items": [_item("hi", "नगमा", _CUTOFF, 18)]}),
            FakeResponse(404),
            FakeResponse(404),
        ]
    )
    client = WikimediaClient(settings, session)
    collect(settings, client, history, ["Nagma"], _YESTERDAY)
    frame, pages = collect(settings, client, history, ["Nagma"], _CUTOFF)
    assert all(url.endswith("/daily/20261211/20261211") for url, _ in session.calls[5:7])
    assert frame.views.sum() == 33
    assert pages["Nagma"][1]["series"][-2:] == [0, None]


def test_first_rise_requires_observed_matching_weekdays_and_returns_earliest_crossing() -> None:
    counts = {_CUTOFF - timedelta(weeks=n): 20 for n in (1, 2)}
    counts[_CUTOFF] = 60
    counts[_CUTOFF + timedelta(days=1)] = 500
    assert first_rise(counts, _CUTOFF) is None
    counts[_CUTOFF - timedelta(weeks=3)] = 10
    assert first_rise(counts, _CUTOFF) == _CUTOFF.isoformat()
    counts.update({_YESTERDAY - timedelta(weeks=n): 0 for n in (1, 2, 3)})
    counts[_YESTERDAY] = 49
    assert first_rise(counts, _CUTOFF) == _CUTOFF.isoformat()
    counts[_YESTERDAY] = 50
    assert first_rise(counts, _CUTOFF) == _YESTERDAY.isoformat()


def test_rate_limit_stops_requests_and_keeps_observations(settings: Settings) -> None:
    session = FakeSession(
        [
            FakeResponse(200, _LINKS),
            FakeResponse(200, {"items": [_item("hi", "नगमा", _CUTOFF, 18)]}),
            FakeResponse(429),
        ]
    )
    client = WikimediaClient(settings.model_copy(update={"max_retries": 0}), session)
    history = pd.DataFrame([("Nagma", _CUTOFF, 120)], columns=["article", "day", "views"])
    frame, pages = collect(settings, client, history, ["Nagma"], _CUTOFF)
    assert frame.views.tolist() == [18]
    assert [row["language"] for row in pages["Nagma"]] == ["en", "hi"]
    assert [row["edits"] for row in pages["Nagma"]] == [None, None]
