import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from wikipulse import pulse_model as model
from wikipulse.pulse_signals import Snapshot

_CUTOFF = date(2026, 6, 30)


def _history(days: int = 150, pages: int = 16, *, flat: bool = False) -> pd.DataFrame:
    # Two days before the breakout, the previous run of daily increases stalls.
    cycle = np.array(
        [320, 100, 1000, 100, 111, 123, 136, 150, 166, 183, 202, 223, 245, 270, 297, 319]
    )
    stage = (np.arange(days)[:, None] + np.arange(pages)) % len(cycle)
    return pd.DataFrame(
        {
            "article": np.tile([f"P{i:02d}" for i in range(pages)], days),
            "day": np.repeat(pd.date_range(end=_CUTOFF, periods=days).date, pages),
            "views": 100 if flat else cycle[stage].ravel(),
        }
    )


def test_ranker_learns_precursors_and_direct_models_beat_copying_on_a_cycle() -> None:
    history = _history()
    titles = history.article.unique().tolist()
    others = history.loc[history.article.isin(titles[:2])].assign(language="fr")
    prediction = model.predict(history, titles, _CUTOFF, others)
    metrics = prediction["metrics"]
    assert metrics["rows"] == 42 * 15
    assert metrics["positives"] == 42
    assert metrics["precision"] >= 0.25
    assert 0 < metrics["recall"] <= 1
    assert 0 < metrics["checked"] < 420
    assert metrics["baselinePrecision"] == 0
    assert metrics["cross"]["rows"] == 42 * 2
    assert metrics["start"] == (_CUTOFF - timedelta(days=41)).isoformat()
    assert metrics["end"] == _CUTOFF.isoformat()
    for score in metrics["horizons"]:
        assert score["rows"] == 42 * 16
        assert score["mae"] < min(score["baselineMae"], score["seasonalMae"])
    ranks = [f["rank"] for f in prediction["pages"].values() if f["rank"] is not None]
    assert sorted(ranks) == list(range(1, 16))
    future = history.tail(16).assign(day=_CUTOFF + timedelta(days=1), views=10**8)
    repeated = model.predict(
        pd.concat([future, history.iloc[::-1]]),
        titles[::-1],
        _CUTOFF,
        pd.concat([future.assign(language="fr"), others.iloc[::-1]]),
    )
    assert json.dumps(repeated, allow_nan=False) == json.dumps(prediction, allow_nan=False)


def test_missing_targets_never_replace_picks_and_counts_equal_to_threshold_hit() -> None:
    history = _history(pages=12, flat=True)
    titles = history.article.unique().tolist()
    final = history.day == _CUTOFF
    history.loc[final & history.article.isin(["P01", "P11"]), "views"] = 1000
    history = history.loc[~(final & (history.article == "P00"))]
    result = model.predict(history, titles, _CUTOFF, pd.DataFrame())
    assert "P00" not in result["pages"]
    assert result["pages"]["P01"]["rank"] is None
    assert result["pages"]["P11"]["rank"] is None
    metrics = result["metrics"]
    assert metrics["rows"] == 503
    assert metrics["missing"] == 1
    assert metrics["checked"] == 0
    assert metrics["positives"] == 2
    assert metrics["precision"] is metrics["baselinePrecision"] is None
    assert metrics["recall"] == 0
    assert not any(f["picked"] for f in result["pages"].values())
    assert metrics["cross"] is None
    for score in metrics["horizons"]:
        assert score["rows"] == 503
        assert score["mae"] == score["baselineMae"] == score["seasonalMae"] == 1800 / 503
        assert score["coverage"] == 501 / 503


def test_gaps_never_shift_weekdays_or_turn_into_observed_zeros() -> None:
    history = _history(pages=6, flat=True)
    titles = history.article.unique().tolist()
    for lag, count in zip([5, 12, 19, 26], [100, 400, 401, 1000], strict=True):
        history.loc[history.day == _CUTOFF - timedelta(days=lag), "views"] = count
    history.loc[history.day == _CUTOFF, "views"] = [999, 1000, 100, 100, 100, 100]
    previous = history.day == _CUTOFF - timedelta(days=1)
    history.loc[previous & (history.article == "P04"), "views"] = 0
    for title, lag in [("P02", 7), ("P03", 5), ("P05", 1)]:
        history = history.loc[
            ~((history.article == title) & (history.day == _CUTOFF - timedelta(days=lag)))
        ]
    result = model.predict(history, titles, _CUTOFF, pd.DataFrame())
    pages = result["pages"]
    assert pages["P00"]["threshold"] == 1202
    assert pages["P00"]["growth"] == 9.99
    assert pages["P00"]["rank"] is not None
    assert pages["P01"]["rank"] is None
    assert pages["P02"]["rank"] is None
    assert "P03" not in pages
    assert pages["P04"]["growth"] is pages["P05"]["growth"] is None
    for page in pages.values():
        assert [point["days"] for point in page["outlook"]] == [1, 3, 7]
        for point in page["outlook"]:
            assert 0 <= point["lower"] <= point["expected"] <= point["upper"]


@pytest.mark.parametrize("days", [1, 3, 7])
def test_later_outcomes_cannot_change_training_calibration_or_test_features(days: int) -> None:
    history = _history(days=440)
    titles = history.article.unique().tolist()
    first = 440 - 42 - days - 1
    before = model._panel(history, titles, _CUTOFF)
    history.loc[history.day > before.dates[first].date(), "views"] *= 1000
    after = model._panel(history, titles, _CUTOFF)
    x, y = model._design(before, days)
    changed_x, changed_y = model._design(after, days)
    test = before.day == first
    np.testing.assert_array_equal(x[test], changed_x[test])
    np.testing.assert_array_equal(changed_y[test], y[test] * 1000)
    original = model._forecast_block(before, x, y, days, first, test)
    changed = model._forecast_block(after, changed_x, changed_y, days, first, test)
    for a, b in zip(original[:3], changed[:3], strict=True):
        np.testing.assert_array_equal(a, b)
    if days == 1:
        ranks = np.zeros_like(before.day)
        new_ranks = np.zeros_like(after.day)
        picks, new_picks = np.zeros_like(test), np.zeros_like(test)
        model._rank_block(before, x, y, first, test, ranks, ranks.copy(), picks)
        model._rank_block(
            after, changed_x, changed_y, first, test, new_ranks, new_ranks.copy(), new_picks
        )
        np.testing.assert_array_equal(picks[test], new_picks[test])
        np.testing.assert_array_equal(ranks[test], new_ranks[test])


def test_origin_has_exactly_two_picks_when_only_two_precursors_are_supported() -> None:
    h = _history(days=250, pages=32)
    result = model.predict(h, sorted(h.article.unique()), _CUTOFF, pd.DataFrame())
    picks = {name for name, f in result["pages"].items() if f["picked"]}
    # Index 249 leaves pages 07 and 23 at stage 0 of the 16-day cycle.
    assert picks == {"P07", "P23"}


def test_external_features_follow_origin_not_event_day_and_keep_outages_unknown() -> None:
    history = _history(pages=2, flat=True)
    panel = model._panel(history, ["P00", "P01"], _CUTOFF)
    snapshot = Snapshot({"P00": {"fixture": _CUTOFF + timedelta(days=2)}}, frozenset({"fixture"}))
    inputs = model._calendar_inputs(panel, {_CUTOFF: snapshot}, 1)
    assert np.isnan(inputs[:-2]).all()
    np.testing.assert_array_equal(inputs[-2:, 2], [1, 0])
    assert np.isnan(inputs[-2:, [0, 1, 3]]).all()
    later = model._calendar_inputs(panel, {_CUTOFF: snapshot}, 3)
    assert later[-2, 2] == pytest.approx(1 / 3)


def test_previous_seasons_and_volume_are_known_at_origin() -> None:
    h = _history(days=1186, pages=3, flat=True)
    h.loc[h.article == "P01", "views"] = 1000
    h.loc[h.article == "P02", "views"] = 10000
    titles = ["P00", "P01", "P02"]
    panel = model._panel(h, titles, _CUTOFF)
    origin = panel.day == len(panel.dates) - 1
    assert panel.traffic[origin].tolist() == [0, 1, 2]
    x, _ = model._design(panel, 1)
    anniversary = (_CUTOFF + timedelta(days=2)).replace(year=_CUTOFF.year - 2)
    h.loc[(h.article == "P01") & (h.day == anniversary), "views"] = 50000
    changed, _ = model._design(model._panel(h, titles, _CUTOFF), 1)
    assert not np.array_equal(x[origin], changed[origin], equal_nan=True)
    np.testing.assert_array_equal(x[origin][[0, 2]], changed[origin][[0, 2]])


def test_sparse_weekdays_preserve_rank_and_other_observed_horizons() -> None:
    history = _history(pages=2, flat=True)
    # Missing the last +3 origin across all pages, plus one page has no
    # seasonal baseline for the current +3 forecast. +1 and +7 remain usable.
    missing = [_CUTOFF - timedelta(days=d) for d in (3, 10, 17, 24)]
    history = history.loc[
        (history.day != _CUTOFF - timedelta(days=4))
        & ~((history.article == "P01") & history.day.isin(missing))
    ]
    report = model.predict(
        history, ["P00", "P01"], _CUTOFF, pd.DataFrame(), roster_since=_CUTOFF - timedelta(days=8)
    )
    assert report["pages"]["P01"]["rank"] == 2
    assert [p["expected"] for p in report["pages"]["P01"]["outlook"]] == [100] * 3
    assert {h["days"]: h["rows"] for h in report["metrics"]["horizons"]} == {1: 2, 7: 2}
    json.dumps(report, allow_nan=False)


def test_short_history_cannot_be_reported_as_validated() -> None:
    with pytest.raises(ValueError, match="calendar days"):
        model.predict(_history(days=30), ["P00"], _CUTOFF, pd.DataFrame())


def test_language_ablation_uses_only_past_growth_on_the_same_pages_and_dates() -> None:
    history = _history(pages=10, flat=True)
    titles = history.article.unique().tolist()
    rng = np.random.default_rng(27)
    # Independent events: a language edition rises two days before English.
    foreign = history.assign(language="ja")
    foreign.loc[rng.random(len(foreign)) < 0.25, "views"] = 5000
    history["views"] = foreign.groupby("article").views.shift(2, fill_value=100)
    report = model.predict(history, titles, _CUTOFF, foreign)["metrics"]
    assert report["cross"]["rows"] == report["horizons"][0]["rows"] == 420
    assert report["cross"]["withMae"] == report["horizons"][0]["mae"]
    assert report["cross"]["withMae"] < report["cross"]["withoutMae"]
    # Observations appearing only after the final test origin are not evidence.
    late = foreign.loc[foreign.day >= _CUTOFF - timedelta(days=1)]
    assert model.predict(history, titles, _CUTOFF, late)["metrics"]["cross"] is None


def test_only_evaluate_targets_whose_origins_follow_roster_selection() -> None:
    history = _history(pages=10, flat=True)
    titles = history.article.unique().tolist()
    selected = _CUTOFF - timedelta(days=10)
    result = model.predict(history, titles, _CUTOFF, pd.DataFrame(), roster_since=selected)
    metrics = result["metrics"]
    assert metrics["start"] == str(selected + timedelta(days=8))
    assert metrics["rows"] == 30
    assert [h["rows"] for h in metrics["horizons"]] == [30, 30, 30]
    fresh = model.predict(history, titles, _CUTOFF, pd.DataFrame(), roster_since=_CUTOFF)
    assert fresh["metrics"] is None
    assert fresh["pages"] == result["pages"]
