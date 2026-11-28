from datetime import date, timedelta

from wikipulse.forecast import benchmark, make_observations


def test_lags_follow_calendar_and_exclude_future_values() -> None:
    start = date(2024, 1, 1)
    target = start + timedelta(days=31)
    series = {start + timedelta(days=i): 100 + i for i in range(40)}
    before = make_observations({"Article": series}, target, target)
    series[target - timedelta(days=1)] = 99_999
    series[target + timedelta(days=1)] = 99_999
    assert make_observations({"Article": series}, target, target) == before
    assert before[0].baselines[0] == 129
    del series[target - timedelta(days=2)]
    assert make_observations({"Article": series}, target, target) == []


def test_forecast_benchmark_compares_common_dates_and_reports_coverage() -> None:
    start = date(2024, 1, 1)
    series = {
        name: {
            start + timedelta(days=i): scale * (1 + i % 7) for i in range(120)
        }
        for name, scale in (("Low", 100), ("Mid", 1000), ("High", 10000))
    }
    first, last = start + timedelta(days=30), start + timedelta(days=119)
    report = benchmark(series, first, last, holdout_days=14)

    assert report["expected_holdout_article_days"] == 42
    assert report["observed_holdout_article_days"] == 42
    assert report["selected_on_validation"] == "same_weekday"
    assert report["beats_baseline_on_holdout"] is False
