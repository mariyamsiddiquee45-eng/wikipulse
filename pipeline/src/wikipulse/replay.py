"""Replay the local archive with rolling, strictly historical next-day models."""

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from numpy.typing import NDArray
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score

from wikipulse.config import Settings
from wikipulse.synthetic import generate_synthetic

FloatArray = NDArray[np.float64]
Record = dict[str, Any]
FEATURE_NAMES = (
    "Yesterday",
    "Two days ago",
    "One week ago",
    "Two weeks ago",
    "Four weeks ago",
    "Typical weekday",
    "Recent median",
    "Monthly median",
    "Weekly trend",
    "Latest change",
    "Recent volatility",
    "Monthly volatility",
    "Weekday sine",
    "Weekday cosine",
    "Previous rank",
    "Rank movement",
    "Days since a large jump",
)
BASELINES = ("Yesterday", "Last week", "Weekday median")
MODEL = "LightGBM"


@dataclass
class Replay:
    """Only article pages receive the full daily forecasts and feature contributions."""

    points: dict[str, list[Record]]
    report: Record


def design(frame: pd.DataFrame) -> pd.DataFrame:
    """Require a complete 28-day calendar window. Never substitute rows across a gap."""
    ordered = frame.sort_values(["article", "day"]).reset_index(drop=True)
    dates = pd.to_datetime(ordered["day"])
    valid = (ordered["article"] == ordered["article"].shift(28)) & (
        dates - dates.shift(28) == pd.Timedelta(days=28)
    )
    idx = np.flatnonzero(valid.to_numpy())
    if not len(idx):
        raise ValueError("No article has 28 complete days preceding a target.")
    past = np.lib.stride_tricks.sliding_window_view(
        ordered["views"].to_numpy(dtype=np.float64), 28
    )[idx - 28]
    logged = np.log1p(past)
    recent = logged[:, -7:]
    prior = logged[:, -1]
    typical = np.median(past[:, ::7], axis=1)
    weekly = np.median(recent, axis=1)
    monthly = np.median(logged, axis=1)
    angle = dates.iloc[idx].dt.day_of_week.to_numpy() * np.pi * 2 / 7
    ranks = ordered["rank"].to_numpy(dtype=np.float64, na_value=np.nan)
    jumps = np.diff(logged, axis=1) > np.log(2)
    since = np.where(jumps.any(axis=1), 1 + jumps[:, ::-1].argmax(axis=1), 28)
    values = np.column_stack(
        (
            prior,
            logged[:, -2],
            logged[:, -7],
            logged[:, -14],
            logged[:, -28],
            np.log1p(typical),
            weekly,
            monthly,
            weekly - monthly,
            prior - logged[:, -2],
            recent.std(axis=1),
            logged.std(axis=1),
            np.sin(angle),
            np.cos(angle),
            ranks[idx - 1],
            ranks[idx - 2] - ranks[idx - 1],
            since,
        )
    )
    result = pd.DataFrame(values, columns=FEATURE_NAMES)
    result["day"] = dates.to_numpy()[idx]
    for name in ("article", "views", "first_top", "published"):
        result[name] = ordered[name].to_numpy()[idx]
    result["latest"] = past[:, -1]
    result["weekly"] = past[:, -7]
    result["typical"] = typical
    return result.sort_values(["day", "article"]).reset_index(drop=True)


def _fit(train: pd.DataFrame) -> list[LGBMRegressor]:
    # Predict a correction to persistence, so the shared model scales across traffic tiers.
    target = np.log1p(train["views"].to_numpy()) - train["Yesterday"].to_numpy()
    matrix = train[list(FEATURE_NAMES)].to_numpy()
    models = []
    for quantile in (0.5, 0.1, 0.9):
        model = LGBMRegressor(
            objective="quantile",
            alpha=quantile,
            n_estimators=80,
            learning_rate=0.06,
            num_leaves=31,
            min_child_samples=40,
            n_jobs=3,
            random_state=42,
            verbosity=-1,
            deterministic=True,
            force_col_wise=True,
        )
        model.fit(matrix, target)
        models.append(model)
    return models


def _logs(models: list[LGBMRegressor], data: pd.DataFrame) -> FloatArray:
    matrix = data[list(FEATURE_NAMES)].to_numpy()
    changes = np.array([m.booster_.predict(matrix, num_threads=3) for m in models])
    return np.asarray(changes + matrix[:, 0], dtype=np.float64)


def _forecast(
    models: list[LGBMRegressor], data: pd.DataFrame, pad: float, floor: int
) -> pd.DataFrame:
    mid, low, high = _logs(models, data)
    out = data[["day", "article", "views", "published", "latest", "weekly", "typical"]].copy()
    out["expected"] = np.expm1(np.maximum(0, mid))
    out["lower"] = np.expm1(np.maximum(0, np.minimum(mid, low - pad)))
    out["upper"] = np.expm1(np.maximum.reduce([np.zeros_like(mid), mid, high + pad]))
    out["surprise"] = (out["views"] > out["upper"]) & (out["views"] >= floor)
    return out


def _scores(test: pd.DataFrame) -> list[Record]:
    actual = test["views"].to_numpy(dtype=float)
    total = float(actual.sum())
    scores = []
    for name, col in zip(
        (*BASELINES, MODEL), ("latest", "weekly", "typical", "expected"), strict=True
    ):
        error = np.abs(actual - test[col].to_numpy())
        scores.append(
            {
                "name": name,
                "mae": float(error.mean()),
                "wape": float(error.sum() / total) if total else None,
                "rmse": float(np.sqrt(np.mean(error**2))),
            }
        )
    return scores


def _detectors(models: list[LGBMRegressor], pad: float, settings: Settings) -> list[Record]:
    """Score the same planted peak days and non-peak days, without training on their flags."""
    raw = generate_synthetic(days=100, article_count=80, seed=41).frame
    raw["rank"] = np.nan
    raw["first_top"] = pd.NaT
    raw["published"] = True
    data = design(raw)
    predictions = _forecast(models, data, pad, settings.minimum_views)
    truth = raw.set_index(["article", "day"])["true_spike"]
    idx = pd.MultiIndex.from_arrays([data["article"], data["day"].dt.date])
    y = truth.loc[idx].to_numpy(dtype=bool)
    # The generator emits dense, article-major series. design returns date-major rows.
    history = (
        np.lib.stride_tricks.sliding_window_view(
            raw["views"].to_numpy(float).reshape(80, 100), 28, axis=1
        )[:, :-1, :]
        .transpose(1, 0, 2)
        .reshape(-1, 28)
    )
    center = np.median(history, axis=1)
    mad = 1.4826 * np.median(np.abs(history - center[:, None]), axis=1)
    adjusted = center * np.clip(data["typical"].to_numpy() / np.maximum(center, 1), 0.1, 10)
    actual = data["views"].to_numpy(float)
    z = (actual - adjusted) / np.where(mad > 0, mad, 1)
    residual = np.log1p(actual) - np.log1p(predictions["expected"].to_numpy())
    residuals = np.column_stack(
        (
            np.log1p(actual) - data["Yesterday"].to_numpy(),
            np.log1p(actual) - data["Monthly median"].to_numpy(),
            np.log1p(actual) - data["One week ago"].to_numpy(),
        )
    )
    split = len(y) // 3
    forest = IsolationForest(n_estimators=60, random_state=42, contamination=0.02)
    forest.fit(residuals[:split])
    anomaly = -forest.decision_function(residuals)
    anomaly[actual <= center] = -np.inf
    keep = actual >= settings.minimum_views
    results = []
    for name, score, flag in [
        ("Forecast residual", residual, residual > 0.5),
        ("Robust z-score", z, z >= settings.z_threshold),
        ("Isolation Forest", anomaly, anomaly > 0),
    ]:
        pred = (flag & keep)[split:]
        labels = y[split:]
        tp = int(np.sum(pred & labels))
        fp = int(np.sum(pred & ~labels))
        scores = np.where(keep & np.isfinite(score), score, -1e12)[split:]
        results.append(
            {
                "name": name,
                "rows": len(labels),
                "peaks": int(labels.sum()),
                "precision": tp / max(1, int(pred.sum())),
                "recall": tp / int(labels.sum()),
                "false_alarm": fp / int((~labels).sum()),
                "average_precision": float(average_precision_score(labels, scores)),
            }
        )
    return results


def _store_points(
    data: pd.DataFrame, scored: pd.DataFrame, model: LGBMRegressor, points: dict[str, list[Record]]
) -> None:
    published = scored.loc[scored["published"]]
    if published.empty:
        return
    flagged = published.index[published["surprise"]]
    contributions = {}
    if len(flagged):
        matrix = data.loc[flagged, list(FEATURE_NAMES)].to_numpy()
        weights = np.asarray(model.booster_.predict(matrix, pred_contrib=True, num_threads=3))
        for index, values in zip(flagged, weights[:, :-1], strict=True):
            contributions[index] = [
                {"name": FEATURE_NAMES[j], "effect": round(float(values[j]), 5)}
                for j in np.argsort(-np.abs(values))[:3]
                if abs(values[j]) >= 0.00001
            ]
    for index, article, day, expected, lower, upper, explain in zip(
        published.index,
        published["article"].to_numpy(),
        published["day"].dt.date.to_numpy(),
        published["expected"].to_numpy(),
        published["lower"].to_numpy(),
        published["upper"].to_numpy(),
        published["surprise"].to_numpy(),
        strict=True,
    ):
        drivers = contributions.get(index, [])
        points.setdefault(article, []).append(
            {
                "day": day.isoformat(),
                "expected": round(float(expected), 2),
                "lower": round(float(lower), 2),
                "upper": round(float(upper), 2),
                "surprise": bool(explain),
                "drivers": drivers,
            }
        )


def replay(
    connection: duckdb.DuckDBPyConnection,
    settings: Settings,
    start: date,
    end: date,
    models_dir: Path,
) -> Replay:
    """Train on past counts, calibrate on disjoint dates and replay the archived dates."""
    if (end - start).days < 41:
        raise ValueError("Local replay needs at least 42 archive days.")
    frame = connection.execute(
        """
        WITH first_seen AS (SELECT article, min(day) AS first_top FROM top_daily GROUP BY article)
        SELECT a.day,a.article,a.views,t.rank,f.first_top,
               a.article IN (SELECT article FROM spikes) AS published
        FROM article_daily a LEFT JOIN top_daily t USING (article,day)
        LEFT JOIN first_seen f USING (article)
        WHERE a.day BETWEEN ? AND ? ORDER BY a.article,a.day
    """,
        [start - timedelta(days=91), end],
    ).df()
    data = design(frame)
    holdout = end - timedelta(days=13)
    cuts = [holdout - timedelta(days=x) for x in (28, 14, 0)]
    if start < cuts[0]:
        cuts.insert(0, start)
    points: dict[str, list[Record]] = {}
    folds = []
    for begin, stop in zip(cuts, [*cuts[1:], end + timedelta(days=1)], strict=True):
        cutoff = pd.Timestamp(begin)
        cal_start = cutoff - pd.Timedelta(days=14)
        train = data.loc[(data.day < cal_start) & (data.day >= cal_start - pd.Timedelta(days=56))]
        calibration = data.loc[(data.day >= cal_start) & (data.day < cutoff)]
        targets = data.loc[(data.day >= cutoff) & (data.day < pd.Timestamp(stop))]
        if min(len(train), len(calibration), len(targets)) < 20:
            raise ValueError(f"Insufficient prior observations for {begin}.")
        models = _fit(train)
        _, low, high = _logs(models, calibration)
        truth = np.log1p(calibration["views"].to_numpy())
        pad = float(np.quantile(np.maximum(low - truth, truth - high), 0.85, method="higher"))
        scored = _forecast(models, targets, pad, settings.minimum_views)
        _store_points(targets, scored, models[0], points)
        if begin < holdout - timedelta(days=28):
            continue
        # Never select test articles based on a top-list appearance during the test.
        cohort = data.loc[(data.day < cutoff) & (data.first_top < cutoff), "article"].unique()
        test = scored.loc[scored.article.isin(cohort)]
        if test.empty:
            raise ValueError(f"No eligible prior top-list articles for {begin}.")
        folds.append(
            {
                "start": begin.isoformat(),
                "end": (stop - timedelta(days=1)).isoformat(),
                "rows": len(test),
                "articles": int(test.article.nunique()),
                "expected_rows": len(cohort) * (stop - begin).days,
                "scores": _scores(test),
            }
        )
    models_dir.mkdir(exist_ok=True, parents=True)
    joblib.dump(
        {"models": models, "pad": pad, "features": FEATURE_NAMES, "issued": holdout.isoformat()},
        models_dir / "forecast.joblib",
    )
    tiers = []
    for name, lo, hi in [
        ("Below 1,000", 0, 1000),
        ("1,000-9,999", 1000, 10000),
        ("10,000+", 10000, np.inf),
    ]:
        subset = test.loc[(test.typical >= lo) & (test.typical < hi)]
        if not subset.empty:
            tiers.append({"name": name, "rows": len(subset), "scores": _scores(subset)})
    missed = test.assign(error=(test.views - test.expected).abs()).nlargest(10, "error")
    matrix = data.loc[test.index, list(FEATURE_NAMES)].to_numpy()
    importance = np.abs(
        np.asarray(models[0].booster_.predict(matrix, pred_contrib=True, num_threads=3))[:, :-1]
    ).mean(axis=0)
    report = {
        "folds": folds,
        "tiers": tiers,
        "train_rows": len(train),
        "train_articles": int(train.article.nunique()),
        "calibration_rows": len(calibration),
        "features": list(FEATURE_NAMES),
        "drivers": [
            {"name": FEATURE_NAMES[j], "effect": float(importance[j])}
            for j in np.argsort(-importance)
        ],
        "coverage": float(test.views.between(test.lower, test.upper).mean()),
        "width": float((test.upper - test.lower).mean()),
        "detectors": _detectors(models, pad, settings),
        "misses": [
            {
                "article": article,
                "day": day.isoformat(),
                "actual": int(actual),
                "expected": round(float(expected)),
            }
            for article, day, actual, expected in zip(
                missed["article"].to_numpy(),
                missed["day"].dt.date.to_numpy(),
                missed["views"].to_numpy(),
                missed["expected"].to_numpy(),
                strict=True,
            )
        ],
    }
    return Replay(points, report)
