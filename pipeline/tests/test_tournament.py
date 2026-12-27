import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from wikipulse import tournament as t


def _panel(days: int, pages: int) -> t._Panel:
    dates = pd.date_range("2023-01-01", periods=days)
    titles = [f"Sport_{page}" for page in range(pages)]
    views = np.arange(days, dtype=float)[:, None] + 100 * np.arange(pages)[None, :]
    return t._Panel(dates, titles, views)


def test_daily_features_do_not_see_today_or_future_for_any_article() -> None:
    source = _panel(480, 4)
    day, page = 420, 2
    selected = np.array([day * 4 + page])
    before = t._rows(t._history(source), selected)
    source.views[day:] = 1_000_000
    after = t._rows(t._history(source), selected)
    np.testing.assert_equal(before.x, after.x)
    np.testing.assert_equal(before.sequence, after.sequence)
    for name, prediction in before.baselines.items():
        np.testing.assert_equal(prediction, after.baselines[name])
    assert after.actual[0] == 1_000_000
    assert before.actual[0] != after.actual[0]
    source.views[day - 1, 0] *= 2
    changed = t._rows(t._history(source), selected)
    assert changed.x[0, -1] > before.x[0, -1]


def test_holes_respect_calendar_and_are_never_silently_zeroed() -> None:
    source = _panel(140, 1)
    source.views[60] = np.nan
    history = t._history(source)
    assert not set(history.eligible).intersection({60, 61, 67})
    rows = t._rows(history, np.array([62, 74]))
    assert np.isnan(rows.sequence[0, -2])
    assert rows.baselines["Weekly"].tolist() == [55, 67]
    assert rows.baselines["Seasonal median"][1] == 53
    assert np.isfinite(rows.baselines["ETS"]).all()


def test_held_out_titles_and_days_never_enter_model_selection() -> None:
    source = _panel(180, 30)
    history = t._history(source)
    initial = len(source.dates) - t._RESERVED
    train, validation, _ = t._range(history, initial, initial + t._BLOCK)
    assert train.day.max() < validation.day.min()
    assert not history.excluded[train.page].any()
    assert not history.excluded[validation.page].any()
    tiers, cohort, _ = t._strata(history)
    source.views[initial:, :15] = 1_000_000
    new_tiers, new_cohort, _ = t._strata(t._history(source))
    np.testing.assert_equal(tiers, new_tiers)
    np.testing.assert_equal(cohort, new_cohort)
    source.views[:, history.excluded] *= 1000
    train2, validation2, _ = t._range(t._history(source), initial, initial + t._BLOCK)
    np.testing.assert_equal(train.x, train2.x)
    np.testing.assert_equal(validation.x[:1], validation2.x[:1])


def test_sampling_respects_origin_and_never_repeats_an_article_day() -> None:
    panel = _panel(260, 600)
    panel.views[::4] *= 5
    history = t._history(panel)
    selected = t._sample(history, 180)
    assert selected[-1] < 180 * 600
    assert np.all(np.diff(selected) > 0)
    assert not history.excluded[selected % 600].any()
    panel.views[180:] = 0
    np.testing.assert_equal(selected, t._sample(t._history(panel), 180))


def test_interval_uses_only_calibration_and_includes_exact_boundaries() -> None:
    prediction = np.full(22, 100.0)
    actual = prediction.copy()
    actual[-1] = 200
    test = np.arange(len(prediction)) >= 20
    peaks = actual > prediction
    interval = t._interval(actual, prediction, test, peaks, 0.95)
    assert interval["log_radius"] == 0
    assert interval["coverage"] == 0.5
    assert interval["peak_coverage"] == 0
    assert interval["ordinary_coverage"] == 1
    with pytest.raises(ValueError, match="Too few calibration"):
        t._interval(actual, prediction, ~test, peaks, 0.95)


def test_paired_bootstrap_and_zero_denominators() -> None:
    days = np.repeat(np.arange(t._TEST), 2)
    zero = np.zeros(len(days))
    baseline = np.full(len(days), 8.0)
    report = t._bootstrap(days, zero, baseline / 4, baseline)
    assert report["mae_reduction_ci95"] == [6, 6]
    assert report["relative_ci95"] == [0.75, 0.75]
    assert t._bootstrap(days, zero, baseline, zero)["relative_reduction"] is None
    assert t._metrics(zero, baseline)["wape"] is None


def test_duplicate_observations_are_not_used_as_calendar_steps(tmp_path: Path) -> None:
    path = tmp_path / "overlap.parquet"
    dates = pd.date_range("2024-01-01", periods=140)
    dates = dates.insert(0, dates[0])
    pd.DataFrame({"day": dates.date, "article": "A", "views": 1}).to_parquet(path)
    with pytest.raises(ValueError, match="Duplicate article-day"):
        t.run(path, tmp_path)


def test_fresh_holdout_and_matched_prophet_rows(tmp_path: Path) -> None:
    for dependency in ("torch", "prophet", "catboost", "xgboost"):
        pytest.importorskip(dependency)
    dates = pd.date_range("2024-01-01", periods=150)
    path = tmp_path / "panel.parquet"
    first = pd.DataFrame({"day": dates.date, "article": "A", "views": 100})
    second = pd.DataFrame({"day": dates.date, "article": "B", "views": 1000})
    first.loc[len(first) - 1, "views"] = 1500
    second = second.iloc[:-1]
    pd.concat([first, second], ignore_index=True).to_parquet(path)
    result = t.run(path, tmp_path)
    assert json.loads((tmp_path / "forecast.json").read_text()) == result
    test = result["test"]
    assert test["start"] == dates[-14].date().isoformat()
    assert test["possible_rows"] == 28
    assert test["scored_rows"] == 27
    assert test["metrics"]["Yesterday"]["mae"] == pytest.approx(1400 / 27)
    assert test["peaks"]["Weekly"]["mae"] == 1400
    assert test["ordinary"]["Weekly"]["mae"] == 0
    subset = result["prophet_subset"]["metrics"]
    assert subset["Prophet"]["rows"] == subset["Yesterday"]["rows"] == 27
    assert result["validation"]["metrics"][test["selected"]]["mae"] == 0
    assert result["final_fit"]["fit_through"] < result["final_fit"]["start"] < test["start"]
    for fold in result["validation"]["folds"]:
        assert fold["fit_through"] < fold["start"] <= fold["end"] < result["final_fit"]["start"]
