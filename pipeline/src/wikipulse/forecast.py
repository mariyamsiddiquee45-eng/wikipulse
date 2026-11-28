"""Evaluate one-day pageview forecasts on chronological, disjoint date blocks."""

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

FEATURES = (
    "latest_log",
    "weekly_log",
    "weekday_median_log",
    "last_7_median_log",
    "last_28_median_log",
    "trend_log",
    "volatility_log",
    "observed_fraction",
    "weekday_sin",
    "weekday_cos",
)
BASELINES = ("latest_count", "same_weekday", "weekday_median")


@dataclass(frozen=True)
class Observation:
    """A target count and the features available before its issue cutoff."""

    article: str
    day: date
    views: int
    features: tuple[float, ...]
    baselines: tuple[float, float, float]


def make_observations(
    series: Mapping[str, Mapping[date, int]],
    start: date,
    end: date,
    availability_lag: int = 2,
) -> list[Observation]:
    """Use calendar-day lags and exclude targets with insufficient prior history."""
    if not 1 <= availability_lag <= 7 or start > end:
        raise ValueError("Require an availability lag of 1-7 days and start at or before end.")
    rows = []
    for article, observations in sorted(series.items()):
        for day, views in sorted(observations.items()):
            if not start <= day <= end:
                continue
            prior = observations.get(day - timedelta(days=availability_lag))
            weekly = observations.get(day - timedelta(days=7))
            matching = [
                observations[day - timedelta(days=lag)]
                for lag in (7, 14, 21, 28)
                if day - timedelta(days=lag) in observations
            ]
            recent = [
                observations[day - timedelta(days=lag)]
                for lag in range(availability_lag, availability_lag + 28)
                if day - timedelta(days=lag) in observations
            ]
            short = [
                observations[day - timedelta(days=lag)]
                for lag in range(availability_lag, availability_lag + 7)
                if day - timedelta(days=lag) in observations
            ]
            if prior is None or weekly is None or len(matching) < 3:
                continue
            if len(recent) < 21 or len(short) < 5:
                continue
            expected = float(median(matching))
            short_center = math.log1p(median(short))
            long_center = math.log1p(median(recent))
            volatility = median(abs(math.log1p(value) - long_center) for value in recent)
            angle = day.weekday() * math.tau / 7
            rows.append(
                Observation(
                    article,
                    day,
                    views,
                    (
                        math.log1p(prior),
                        math.log1p(weekly),
                        math.log1p(expected),
                        short_center,
                        long_center,
                        short_center - long_center,
                        volatility,
                        len(recent) / 28,
                        math.sin(angle),
                        math.cos(angle),
                    ),
                    (float(prior), float(weekly), expected),
                )
            )
    return sorted(rows, key=lambda row: (row.day, row.article))


def _metrics(
    rows: Sequence[Observation], predictions: Sequence[float]
) -> dict[str, float | int | None]:
    errors = [
        abs(row.views - prediction) for row, prediction in zip(rows, predictions, strict=True)
    ]
    actual = sum(row.views for row in rows)
    return {
        "rows": len(rows),
        "mae_views": sum(errors) / len(rows),
        "wape": sum(errors) / actual if actual else None,
    }


def benchmark(
    series: Mapping[str, Mapping[date, int]],
    start: date,
    end: date,
    *,
    holdout_days: int,
    availability_lag: int = 2,
) -> dict[str, object]:
    """Select on validation, estimate intervals on calibration, then score the holdout."""
    import numpy as np
    from sklearn import __version__ as sklearn_version
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if holdout_days < 7:
        raise ValueError("Use at least seven holdout days.")
    holdout_start = end - timedelta(days=holdout_days - 1)
    development_days = (holdout_start - start).days
    if development_days < 35:
        raise ValueError("Use at least 35 development days in addition to the holdout.")
    calibration_start = holdout_start - timedelta(days=max(7, development_days // 5))
    selection_start = calibration_start - timedelta(days=max(7, development_days // 5))
    rows = make_observations(series, start, end, availability_lag)

    # Training labels must have been published by the first issue date of the next block.
    delay = timedelta(days=availability_lag)
    training = [row for row in rows if row.day <= selection_start - delay]
    selection = [row for row in rows if selection_start <= row.day <= calibration_start - delay]
    calibration = [row for row in rows if calibration_start <= row.day <= holdout_start - delay]
    holdout = [row for row in rows if row.day >= holdout_start]
    if min(map(len, (training, selection, calibration, holdout))) < 8:
        raise ValueError("Each evaluation block needs at least eight eligible article-days.")

    def predict(fit: list[Observation], targets: list[Observation]) -> dict[str, list[float]]:
        predictions = {
            name: [row.baselines[index] for row in targets] for index, name in enumerate(BASELINES)
        }
        feature_matrix = np.asarray([row.features for row in fit])
        target_matrix = np.asarray([row.features for row in targets])
        labels = np.log1p([row.views for row in fit])
        models = {
            "ridge_lags": (make_pipeline(StandardScaler(), Ridge(alpha=10.0)), 3),
            "ridge_full": (make_pipeline(StandardScaler(), Ridge(alpha=10.0)), len(FEATURES)),
            "gradient_boosting": (
                HistGradientBoostingRegressor(
                    max_iter=100,
                    max_leaf_nodes=15,
                    learning_rate=0.08,
                    early_stopping=False,
                    random_state=42,
                ),
                len(FEATURES),
            ),
        }
        for name, (model, columns) in models.items():
            model.fit(feature_matrix[:, :columns], labels)
            values = model.predict(target_matrix[:, :columns])
            predictions[name] = np.expm1(np.maximum(values, 0)).tolist()
        return predictions

    validation_predictions = predict(training, selection)
    validation_errors = {
        name: float(_metrics(selection, values)["mae_views"] or 0)
        for name, values in validation_predictions.items()
    }
    best_baseline = min(BASELINES, key=validation_errors.__getitem__)
    selected = min(validation_errors, key=validation_errors.__getitem__)
    refit = [row for row in rows if row.day <= calibration_start - delay]
    evaluation = calibration + holdout
    predictions = predict(refit, evaluation)
    selected_predictions = predictions[selected]
    calibration_predictions = selected_predictions[: len(calibration)]
    residuals = sorted(
        abs(row.views - prediction)
        for row, prediction in zip(calibration, calibration_predictions, strict=True)
    )
    index = min(len(residuals) - 1, math.ceil((len(residuals) + 1) * 0.8) - 1)
    radius = residuals[index]
    final = selected_predictions[len(calibration) :]
    lower = [max(0.0, center - radius) for center in final]
    upper = [center + radius for center in final]
    covered = sum(
        low <= row.views <= high for row, low, high in zip(holdout, lower, upper, strict=True)
    )
    tiers = {
        "below_1000": [i for i, row in enumerate(holdout) if row.baselines[2] < 1_000],
        "1000_to_9999": [i for i, row in enumerate(holdout) if 1_000 <= row.baselines[2] < 10_000],
        "10000_plus": [i for i, row in enumerate(holdout) if row.baselines[2] >= 10_000],
    }
    misses = sorted(
        (
            {
                "article": row.article,
                "day": row.day.isoformat(),
                "actual": row.views,
                "forecast": prediction,
                "absolute_error": abs(row.views - prediction),
            }
            for row, prediction in zip(holdout, final, strict=True)
        ),
        key=lambda row: float(str(row["absolute_error"])),
        reverse=True,
    )[:10]
    result = {
        name: _metrics(holdout, values[len(calibration) :]) for name, values in predictions.items()
    }
    digest = hashlib.sha256(
        json.dumps(
            sorted(
                (article, day.isoformat(), views)
                for article, counts in series.items()
                for day, views in counts.items()
            ),
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return {
        "data_sha256": digest,
        "libraries": {"numpy": np.__version__, "scikit-learn": sklearn_version},
        "articles": sorted(series),
        "availability_lag_days": availability_lag,
        "block_rows": {
            "training": len(training),
            "selection": len(selection),
            "calibration": len(calibration),
            "holdout": len(holdout),
        },
        "source": "Wikimedia Analytics API / English Wikipedia / all-access / user",
        "start": start.isoformat(),
        "selection_start": selection_start.isoformat(),
        "calibration_start": calibration_start.isoformat(),
        "holdout_start": holdout_start.isoformat(),
        "end": end.isoformat(),
        "features": list(FEATURES),
        "expected_holdout_article_days": len(series) * holdout_days,
        "observed_holdout_article_days": sum(
            holdout_start <= day <= end for counts in series.values() for day in counts
        ),
        "validation_mae_views": validation_errors,
        "selected_on_validation": selected,
        "best_baseline_on_validation": best_baseline,
        "holdout": result,
        "beats_baseline_on_holdout": float(result[selected]["mae_views"] or 0)
        < float(result[best_baseline]["mae_views"] or 0),
        "traffic_tiers": {
            name: _metrics(
                [holdout[index] for index in indexes], [final[index] for index in indexes]
            )
            for name, indexes in tiers.items()
            if indexes
        },
        "interval": {
            "nominal_coverage": 0.8,
            "holdout_coverage": covered / len(holdout),
            "calibration_rows": len(calibration),
            "mean_width_views": sum(high - low for low, high in zip(lower, upper, strict=True))
            / len(holdout),
        },
        "largest_errors": misses,
    }
