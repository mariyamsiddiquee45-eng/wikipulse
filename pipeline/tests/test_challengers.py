from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from wikipulse import challengers as trial
from wikipulse.tournament import _calendar, _Panel


def test_calendar_does_not_depend_on_future_rows_or_gap_length() -> None:
    days = pd.date_range("2016-02-17", "2016-10-30")
    np.testing.assert_array_equal(_calendar(days[:1]), _calendar(days)[:1])
    assert _calendar(days[:1])[0, -2] == 8
    assert _calendar(days)[-1, -2] == 1


def test_no_future_roster_or_feature_changes_and_target_weekdays() -> None:
    dates = pd.date_range("2024-03-01", periods=200)
    values = np.arange(200, dtype=float)[:, None] + np.arange(60, dtype=float)[None, :]
    panel = _Panel(dates, [f"P{k}" for k in range(60)], values)
    origin = dates[191].date()
    sample = trial._fold(panel, origin, origin)
    np.testing.assert_array_equal(sample.targets[0], sample.history[0, -1] + [2, 4, 8])
    predictions = trial._classical(sample)
    np.testing.assert_array_equal(predictions["Weekly naive"][0], sample.history[0, -1] - [5, 3, 6])
    np.testing.assert_array_equal(
        predictions["Weekday median"][0], predictions["Weekly naive"][0] - 10.5
    )
    values[192:] = np.nan
    changed = trial._fold(panel, origin, origin)
    assert changed.titles == sample.titles
    np.testing.assert_array_equal(changed.history, sample.history)
    assert np.isnan(changed.targets).all()
    with pytest.raises(ValueError, match="Invalid forecast origin"):
        trial._fold(panel, origin, origin + timedelta(days=1))


def test_dropping_a_hard_prediction_cannot_improve_model_score() -> None:
    actual = np.array([10.0, np.nan, 0.0])
    predictions = np.array([12.0, 1000.0, 30.0])
    report = trial._score(actual, {"A": predictions})
    assert report["models"]["A"] == {"mae": 16, "wape": 3.2}
    assert report["rows"] == 2
    with pytest.raises(ValueError, match="Unmatched forecast from B"):
        trial._score(actual, {"A": predictions, "B": np.array([10.0, 0.0, np.nan])})
