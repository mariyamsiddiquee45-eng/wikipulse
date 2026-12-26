import math
import statistics
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from wikipulse import db
from wikipulse.candidates import Candidate
from wikipulse.config import Settings
from wikipulse.features import (
    classify_shape,
    compute_features,
    peak_shape,
    periodic_peaks,
    robust_z,
    weekday_factor,
)
from wikipulse.models import ArticleDailyItem, TopArticle


def _connection(views: list[int], article: str = "Alpha") -> tuple[duckdb.DuckDBPyConnection, date]:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    start = date(2024, 1, 1)
    for offset, value in enumerate(views):
        day = start + timedelta(days=offset)
        db.upsert_top(connection, day, [TopArticle(article=article, views=value, rank=1)])
        db.upsert_article_daily(
            connection,
            [
                ArticleDailyItem(
                    project="en.wikipedia",
                    article=article,
                    granularity="daily",
                    timestamp=f"{day:%Y%m%d}00",
                    access="all-access",
                    agent="user",
                    views=value,
                )
            ],
        )
    return connection, start + timedelta(days=len(views) - 1)


def _settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", candidate_history_days=400)


def test_spike_features_are_computed(tmp_path: Path) -> None:
    connection, day = _connection([100] * 34 + [2000])
    candidate = Candidate(day=day, article="Alpha", views=2000, rank=1, reasons=("new",))

    feature = compute_features(connection, _settings(tmp_path), candidate)

    assert feature is not None
    assert feature.is_spike
    assert feature.views == 2000
    assert feature.z_score > 100
    assert feature.peak_ratio == pytest.approx(20.0)
    assert feature.spike_type == "Flash"
    assert feature.features["minimum_views_flag"] is False
    assert feature.score == 1900


def test_short_history_is_skipped(tmp_path: Path) -> None:
    connection, day = _connection([100] * 5)
    candidate = Candidate(day=day, article="Alpha", views=100, rank=1, reasons=("new",))
    assert compute_features(connection, _settings(tmp_path), candidate) is None


def test_missing_spike_day_is_skipped(tmp_path: Path) -> None:
    connection, day = _connection([100] * 35)
    candidate = Candidate(
        day=day + timedelta(days=1), article="Alpha", views=100, rank=1, reasons=("new",)
    )
    assert compute_features(connection, _settings(tmp_path), candidate) is None


def test_peak_shape_reports_rise_and_half_life() -> None:
    start = date(2024, 1, 1)
    days = [start + timedelta(days=offset) for offset in range(7)]
    views = [100.0, 95.0, 105.0, 1000.0, 500.0, 120.0, 100.0]
    rise, time_to_peak, half_life = peak_shape(days, views, days[-1], baseline=100.0)
    assert rise == 0.0
    assert time_to_peak == 0.0
    assert half_life == 1.0


def test_weekday_factor_is_clamped_for_short_history() -> None:
    day = date(2024, 1, 1)
    assert weekday_factor([day], [100.0], day) == 1.0


def test_weekday_adjustment_ignores_target_and_future_observations() -> None:
    start = date(2024, 1, 1)
    days = [start + timedelta(days=offset) for offset in range(22)]
    values = [200.0, *([100.0] * 6)] * 2 + [5000.0] * 8
    assert weekday_factor(days, values, days[14]) == 2


def test_feature_shape_finds_a_weekly_series_without_using_future_data(tmp_path: Path) -> None:
    history = [100] * 20 + [2000, *([100] * 6)] * 2 + [3000]
    connection, end = _connection([*history, 50000, 100])
    day = end - timedelta(days=2)
    candidate = Candidate(day=day, article="Alpha", views=3000, rank=1, reasons=("new",))
    feature = compute_features(connection, _settings(tmp_path), candidate)
    assert feature is not None
    assert feature.spike_type == "Recurring"
    assert feature.half_life_days is None
    assert feature.days_since_last_spike is None


@pytest.mark.parametrize(
    ("bursts", "expected"),
    [
        ({1: 5000}, False),
        ({10: 5000}, False),
        ({7: 5000, 8: 4900, 9: 4800}, False),
        ({7: 5000, 14: 4500}, True),
        ({7: 5000, 21: 4500}, False),
        ({7: 300, 14: 400}, False),
        ({30: 4900, 61: 4800}, True),
        ({12: 5000, 29: 4500}, False),
    ],
)
def test_periodicity_requires_separate_comparable_bursts_at_the_same_cadence(
    bursts: dict[int, int], expected: bool
) -> None:
    day = date(2026, 11, 25)
    offsets = range(70, 0, -1)
    days = [day - timedelta(days=offset) for offset in offsets] + [day]
    views = [float(bursts.get(offset, 100)) for offset in offsets] + [5000.0]
    assert periodic_peaks(days, views) is expected


def test_missing_days_do_not_prove_a_return_to_normal_traffic() -> None:
    day = date(2026, 11, 25)
    days = [day - timedelta(days=n) for n in (*range(25, 14, -1), 14, 7, 0)]
    assert not periodic_peaks(days, [100.0] * 11 + [5000.0] * 3)


def test_shape_rules_do_not_treat_a_recent_spike_as_a_cycle() -> None:
    assert (
        classify_shape(
            rise_days=0,
            half_life_days=1,
            peak_ratio=5,
            baseline=100,
            days_since_last_spike=None,
        )
        == "Flash"
    )
    assert (
        classify_shape(
            rise_days=3,
            half_life_days=None,
            peak_ratio=5,
            baseline=100,
            days_since_last_spike=None,
        )
        == "Slow burn"
    )
    assert (
        classify_shape(
            rise_days=0,
            half_life_days=1,
            peak_ratio=5,
            baseline=100,
            days_since_last_spike=10,
        )
        == "Flash"
    )
    assert (
        classify_shape(
            rise_days=0,
            half_life_days=None,
            peak_ratio=1.2,
            baseline=10_000,
            days_since_last_spike=None,
        )
        == "Always-on"
    )


@given(
    st.lists(
        st.floats(1, 1_000_000, allow_nan=False, allow_infinity=False),
        min_size=7,
        max_size=28,
    ),
    st.floats(0.1, 10, allow_nan=False, allow_infinity=False),
)
def test_robust_z_is_scale_invariant(baseline: list[float], scale: float) -> None:
    median = statistics.median(baseline)
    mad = statistics.median([abs(value - median) for value in baseline])
    assume(mad > 0)
    unscaled = robust_z(2 * median, baseline)
    scaled = robust_z(2 * median * scale, [value * scale for value in baseline])
    assert scaled == pytest.approx(unscaled, rel=1e-9, abs=1e-6)


@given(
    st.lists(
        st.floats(0, 1_000_000, allow_nan=False, allow_infinity=False),
        min_size=1,
        max_size=28,
    ),
    st.floats(0, 1_000_000, allow_nan=False, allow_infinity=False),
)
def test_robust_z_is_finite(baseline: list[float], views: float) -> None:
    assert math.isfinite(robust_z(views, baseline))
