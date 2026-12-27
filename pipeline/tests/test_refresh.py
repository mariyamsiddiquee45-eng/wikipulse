import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support import FakeResponse, FakeSession, load_fixture
from wikipulse import db, pulse, pulse_inputs, refresh
from wikipulse.client import WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.ingest import last_complete_day
from wikipulse.run_daily import DailySummary


def _ranking() -> dict[str, Any]:
    day = last_complete_day()
    result = load_fixture("pageviews_top_2024-01-15.json")
    result["items"][0].update(year=str(day.year), month=str(day.month), day=str(day.day))
    return result


def test_late_then_ready_then_restarted_build_and_score_only_change(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = FakeSession([FakeResponse(404), FakeResponse(200, _ranking())])
    client = WikimediaClient(settings, session=session)
    monkeypatch.setattr(refresh, "WikimediaClient", lambda _: client)
    cutoff = last_complete_day()
    with db.connect(settings) as connection:
        connection.execute(
            "INSERT INTO processed_days (day) SELECT unnest(?)",
            [[cutoff - timedelta(days=n) for n in range(1, 43)]],
        )
    calls: list[str] = []
    status = settings.export_dir / "status.json"
    settings.export_dir.mkdir()
    status.write_text(json.dumps({"ok": True, "data_through": str(cutoff - timedelta(days=1))}))
    previous = status.read_bytes()

    def update(_: Settings, **kwargs: Any) -> DailySummary:
        calls.append("daily")
        assert kwargs["defer_export"]
        return DailySummary(str(cutoff))

    def train(_: Settings, labels: Path | None, proposals: Path) -> None:
        calls.append("train")
        status.write_text(json.dumps({"ok": True, "data_through": str(cutoff)}))
        (settings.export_dir / "models.json").write_text("{}")
        (settings.export_dir / "manifest.json").write_text("{}")

    index = settings.data_dir / "pulse/public/index.json"
    index.parent.mkdir(parents=True)

    def issue(_: Settings, **kwargs: Any) -> None:
        calls.append("issue")
        assert kwargs["expected_cutoff"] == cutoff
        if not index.exists():
            raise WikimediaError("Delayed counts")

    monkeypatch.setattr(refresh, "run_daily", update)
    monkeypatch.setattr(refresh, "train_local", train)
    monkeypatch.setattr(pulse, "run", issue)
    assert refresh.prepare(settings) is None
    assert calls == []
    assert status.read_bytes() == previous
    with pytest.raises(WikimediaError, match="Delayed counts"):
        refresh.prepare(settings)
    index.write_text('[{"checked":0}]')
    first = refresh.prepare(settings)
    assert first is not None
    assert first.startswith(str(cutoff))
    assert refresh.prepare(settings) == first
    index.write_text('[{"checked":1}]')
    assert refresh.prepare(settings) != first
    assert calls.count("train") == calls.count("daily") == 1
    assert len(session.calls) == 2
    settings.max_candidates_per_day = 0
    assert refresh.prepare(settings) is not None
    assert calls.count("daily") == 2
    assert refresh.prepare(settings) is not None
    assert calls.count("daily") == 2


def test_clock_rollover_after_ingestion_does_not_issue_or_train(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    cutoff = last_complete_day()
    client = WikimediaClient(settings, session=FakeSession([FakeResponse(200, _ranking())]))
    monkeypatch.setattr(refresh, "WikimediaClient", lambda _: client)

    def crossing_midnight(_: Settings, **kwargs: Any) -> DailySummary:
        monkeypatch.setattr(refresh, "last_complete_day", lambda: cutoff + timedelta(days=1))
        return DailySummary(str(cutoff))

    monkeypatch.setattr(refresh, "run_daily", crossing_midnight)
    with pytest.raises(WikimediaError, match="changed while preparing"):
        refresh.prepare(settings)
    assert not (settings.data_dir / "pulse/ledger").exists()


def test_collector_scores_when_ranking_invalid_and_refetches_on_next_check(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = _ranking()
    bad["items"][0]["project"] = "de.wikipedia"
    session = FakeSession([FakeResponse(200, bad), FakeResponse(200, _ranking())])
    client = WikimediaClient(settings, session=session)
    monkeypatch.setattr(pulse, "WikimediaClient", lambda _: client)
    # A previously issued single-page forecast has all three counts locally.
    day = last_complete_day()
    issue = day - timedelta(days=7)
    name = f"issued-{issue}"
    root = settings.data_dir / "pulse"
    pulse._write(
        root / "ledger" / f"{name}.json",
        {
            "id": name,
            "mode": "issued",
            "issue": str(issue),
            "cutoff": str(issue - timedelta(days=1)),
            "target": str(issue + timedelta(days=1)),
            "pages": [
                {
                    "article": "A",
                    "forecast": {
                        "rank": 1,
                        "threshold": 1000,
                        "outlook": [{"days": d, "actual": None} for d in (1, 3, 7)],
                    },
                }
            ],
        },
        freeze=True,
    )
    with pulse_inputs.open_counts(settings) as conn:
        conn.executemany(
            "INSERT INTO counts VALUES ('A',?,1500)",
            [[issue + timedelta(days=d)] for d in (1, 3, 7)],
        )
    pulse.collect(settings)
    [scored] = json.loads((root / "public/index.json").read_text())
    assert scored["id"] == name
    assert scored["hits"] == 1
    assert pulse_inputs.ranking(settings, client, day)[0].rank == 1
    assert len(session.calls) == 2


def test_invalid_cached_day_cannot_block_later_publication(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = _ranking()
    empty["items"][0]["articles"] = []
    session = FakeSession([FakeResponse(200, empty), FakeResponse(404)])
    client = WikimediaClient(settings, session=session)
    monkeypatch.setattr(refresh, "WikimediaClient", lambda _: client)
    with pytest.raises(ValueError, match="No valid ranking"):
        refresh.prepare(settings)
    assert refresh.prepare(settings) is None
    assert len(session.calls) == 2
