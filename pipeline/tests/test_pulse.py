import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from wikipulse import pulse, pulse_inputs
from wikipulse.config import Settings


def _pick(article: str, rank: int | None) -> dict[str, Any]:
    return {
        "article": article,
        "forecast": {
            "rank": rank,
            "threshold": 1100,
            "outlook": [{"days": n, "actual": None} for n in (1, 3, 7)],
        },
    }


def _edition() -> dict[str, Any]:
    return {
        "id": "issued-2025-12-31",
        "mode": "issued",
        "issue": "2025-12-31",
        "cutoff": "2025-12-30",
        "target": "2026-01-01",
        "pages": [
            _pick("Hit", 1),
            _pick("Zero", 2),
            _pick("Missing", 10),
            _pick("Missed", 11),
            _pick("Already_hot", None),
            {"article": "Unscored", "forecast": None},
        ],
    }


def test_never_rewrite_an_issued_rank_or_treat_a_missing_count_as_zero(tmp_path: Path) -> None:
    path = tmp_path / "ledger/issued-2025-12-31.json"
    pulse._write(path, _edition(), freeze=True)
    issue = json.loads(path.read_text())
    summary = pulse.score(issue, {})
    assert summary["hits"] is None
    assert summary["checked"] == 0
    summary = pulse.score(
        issue,
        {
            ("Hit", 1): 1100,
            ("Zero", 1): 0,
            ("Missed", 1): 1300,
            ("Already_hot", 1): 9000,
            ("Hit", 3): 800,
        },
    )
    assert summary["hits"] == 1
    assert summary["checked"] == 2
    assert summary["pool"] == 4
    assert summary["picks"] == 3
    assert summary["unresolved"] == 1
    assert summary["missed"] == 1
    assert [p["actual"] for p in issue["pages"][0]["forecast"]["outlook"]] == [1100, 800, None]
    with pytest.raises(FileExistsError):
        pulse._write(path, issue, freeze=True)
    assert json.loads(path.read_text()) == _edition()


def test_results_are_joined_by_target_and_only_after_the_day_ends(settings: Settings) -> None:
    issue = date(2025, 12, 31)
    base = settings.data_dir / "pulse"
    pulse._write(base / "ledger/issued-2025-12-31.json", _edition(), freeze=True)
    with pulse_inputs.open_counts(settings) as db:
        db.executemany(
            "INSERT INTO counts VALUES (?,?,?)",
            [
                ("Hit", issue + timedelta(days=n), value)
                for n, value in [(-1, 500), (0, 900), (1, 1100), (3, 800), (7, 50)]
            ],
        )
        training = pulse_inputs.histories(db, ["Hit"], issue - pulse.DAY)
        assert training.views.tolist() == [500]
        assert pulse._actuals(db, issue, issue) == {}
        assert pulse._actuals(db, issue, issue + 3 * pulse.DAY) == {
            ("Hit", 1): 1100,
            ("Hit", 3): 800,
        }
        assert pulse._due(db, base, issue) == {}
        due = pulse._due(db, base, issue + 3 * pulse.DAY)
        assert due == dict.fromkeys(["Missing", "Missed", "Zero", "Already_hot"], issue + pulse.DAY)
    with pulse_inputs.open_counts(settings) as db:
        assert pulse._actuals(db, issue, issue + 7 * pulse.DAY)["Hit", 7] == 50


def test_replay_cannot_pick_titles_using_later_dates(settings: Settings) -> None:
    lab = settings.data_dir / "lab"
    lab.mkdir(exist_ok=True, parents=True)
    (lab / "forward-cohort.json").write_text('[["First", "smaller movers"]]')
    (lab / "forward.json").write_text('{"selection_through":"2025-12-30","last":"2026-01-07"}')
    with pytest.raises(ValueError, match="frozen cohort"):
        pulse_inputs.replay_titles(settings, date(2025, 12, 29))
    selected = date(2025, 12, 30)
    assert pulse_inputs.replay_titles(settings, selected) == (["First"], selected)
    with pytest.raises(ValueError, match="incomplete UTC"):
        pulse.run(settings, replay=date.max)


def test_advance_scores_pair_same_rows_and_exclude_replays_and_late_issues() -> None:
    snapshot = _edition()
    snapshot["issuedAt"] = "2025-12-31T23:59:59Z"
    for i, p in enumerate(snapshot["pages"]):
        p["history"] = [800]
        if p["forecast"]:
            p["forecast"]["growth"] = i
            for point in p["forecast"]["outlook"]:
                point.update(expected=900, lower=700, upper=1100)
    actuals = {("Hit", 1): 1100, ("Zero", 1): 0, ("Already_hot", 7): 700}
    report = pulse.score(snapshot, actuals)["advance"]
    assert report["horizons"] == [
        {"days": 1, "rows": 2, "error": 1100, "copyError": 1100, "covered": 1},
        {"days": 3, "rows": 0, "error": 0, "copyError": 0, "covered": 0},
        {"days": 7, "rows": 1, "error": 200, "copyError": 100, "covered": 1},
    ]
    assert (report["fastHits"], report["fastChecked"]) == (1, 2)
    snapshot["mode"] = "replay"
    assert pulse.score(snapshot, actuals)["advance"] is None
    snapshot.update(mode="issued", issuedAt="2026-01-01T00:00:00Z")
    assert pulse.score(snapshot, actuals)["advance"] is None


def test_selective_shortlist_does_not_promote_lower_ranks_or_expand_comparator() -> None:
    issue = _edition()
    issue["issuedAt"] = "2025-12-31T12:00:00Z"
    for i, page in enumerate(issue["pages"]):
        if f := page["forecast"]:
            page["history"] = [900]
            f.update(growth=10 - i, picked=i < 2)
            for point in f["outlook"]:
                point.update(expected=1000, lower=800, upper=1200)
    actual = {("Hit", 1): 1100, ("Missing", 1): 1500, ("Missed", 1): 1700}
    scored = pulse.score(issue, actual)
    assert (scored["picks"], scored["checked"], scored["hits"], scored["missed"]) == (2, 1, 1, 2)
    assert scored["advance"]["fastChecked"] == 1
    for page in issue["pages"]:
        if page["forecast"]:
            page["forecast"]["picked"] = False
    skipped = pulse.score(issue, actual)
    assert skipped["picks"] == skipped["advance"]["fastChecked"] == 0
    assert skipped["hits"] is None
    assert skipped["missed"] == 3
    assert skipped["advance"]["horizons"][0]["rows"] == 3


def test_public_original_is_frozen_across_results_and_restarts(settings: Settings) -> None:
    base = settings.data_dir / "pulse"
    path = base / "ledger/issued-2025-12-31.json"
    edition = _edition()
    digest = pulse._write(path, edition, freeze=True)
    with pulse_inputs.open_counts(settings) as db:
        pulse.publish(db, base, date(2025, 12, 31))
        db.execute("INSERT INTO counts VALUES ('Hit', '2026-01-01', 1100)")
        result = pulse.publish(db, base, date(2026, 1, 1))[0]
        assert result["originalSha256"] == digest
        assert result["hits"] == 1
        original = base / "public/original" / path.name
        assert json.loads(original.read_text()) == edition
        original.unlink()
        with pytest.raises(ValueError, match="Missing published original"):
            pulse.publish(db, base, date(2026, 1, 2))
        assert not original.exists()
        path.unlink()
        with pytest.raises(ValueError, match="Missing frozen"):
            pulse.publish(db, base, date(2026, 1, 2))
        pulse._write(path, {**edition, "pages": []}, freeze=True)
        with pytest.raises(ValueError, match="Changed frozen"):
            pulse.publish(db, base, date(2026, 1, 2))


def test_issue_cannot_switch_cutoff_after_midnight(settings: Settings) -> None:
    with pytest.raises(ValueError, match="UTC day changed"):
        pulse.run(settings, expected_cutoff=date.min)
