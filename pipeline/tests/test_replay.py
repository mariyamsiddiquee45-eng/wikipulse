from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from wikipulse.replay import FEATURE_NAMES, _fit, _forecast, design


def _observations() -> pd.DataFrame:
    days = pd.date_range("2025-12-01", periods=95)
    return pd.DataFrame(
        {
            "article": "Example",
            "day": days,
            "views": np.arange(len(days)) % 7 * 300 + 1,
            "rank": np.arange(len(days)) + 2,
            "first_top": days[0],
            "published": True,
        }
    )


def test_future_counts_and_target_rank_do_not_change_forecast() -> None:
    raw = _observations()
    original = design(raw)
    cutoff = original.iloc[-2]["day"]
    raw.loc[raw.day >= cutoff, ["rank", "views"]] = [1, 900000]
    changed = design(raw)
    idx = original.index[-2:-1]
    pd.testing.assert_frame_equal(
        original.loc[idx, list(FEATURE_NAMES)], changed.loc[idx, list(FEATURE_NAMES)]
    )
    models = _fit(original.loc[original.day < cutoff])
    expected = _forecast(models, original.loc[idx], 0.1, 1000)
    actual = _forecast(models, changed.loc[idx], 0.1, 1000)
    columns = ["lower", "expected", "upper"]
    pd.testing.assert_frame_equal(actual[columns], expected[columns])
    lower, center, upper = actual[columns].to_numpy(dtype=float)[0]
    assert 0 <= lower <= center <= upper
    assert actual.surprise.iat[0]


def test_missing_day_excludes_exactly_the_following_window() -> None:
    data = _observations()
    missing = date(2026, 1, 5)
    result = design(data[data.day.dt.date != missing])
    eligible = set(result.day.dt.date)
    assert missing - timedelta(days=1) in eligible
    assert not any(missing + timedelta(days=i) in eligible for i in range(29))
    assert missing + timedelta(days=29) in eligible
    with pytest.raises(ValueError, match="28 complete days"):
        design(data.head(28))
