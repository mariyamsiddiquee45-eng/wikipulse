"""One-day panel forecasts. Choose on rolling origins, calibrate, then test once."""

import hashlib
import json
import math
import resource
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pandas.tseries.holiday import USFederalHolidayCalendar

from wikipulse.topics import topic

Float = NDArray[np.float64]
Matrix = NDArray[np.float32]
Index = NDArray[np.int64]
Mask = NDArray[np.bool_]
Report = dict[str, Any]
Forecasts = dict[str, Float]

_SEED = 1729
_FOLDS, _BLOCK, _CAL, _TEST = 3, 14, 14, 14
_RESERVED = _FOLDS * _BLOCK + _CAL + _TEST
_BASELINES = ("Yesterday", "Weekly", "Seasonal median", "ETS")
_TREES = ("LightGBM", "XGBoost", "CatBoost")
_GRID = (
    {"depth": 4, "rounds": 60, "rate": 0.11},
    {"depth": 6, "rounds": 90, "rate": 0.08},
    {"depth": 3, "rounds": 125, "rate": 0.055},
    {"depth": 5, "rounds": 160, "rate": 0.045},
    {"depth": 7, "rounds": 125, "rate": 0.065},
)
_GROUPS = {
    "lags": (
        "log_level",
        "lag2",
        "lag3",
        "lag7",
        "lag14",
        "lag28",
        "seasonal_median",
        "weekly_transition",
        "median_weekly_transition",
        "median7",
        "median28",
        "volatility7",
        "volatility28",
        "observations",
    ),
    "decay": ("peak_lag", "drop_since_peak", "last_doubling_lag", "change_in_slope"),
    "long_season": ("13_weeks", "52_weeks", "anniversary", "anniversary_change"),
    "calendar": (
        "weekday_sin",
        "weekday_cos",
        "year_sin",
        "year_cos",
        "month_day",
        "holiday",
        "days_until_holiday",
        "days_since_holiday",
    ),
    "peers": ("topic_weekly_change", "prefix_weekly_change"),
}


@dataclass(frozen=True)
class _Panel:
    dates: pd.DatetimeIndex
    titles: list[str]
    views: Float


def _read(path: Path) -> _Panel:
    # Encode titles in DuckDB instead of materializing millions of Python strings.
    with duckdb.connect(config={"threads": 2, "memory_limit": "384MB"}) as db:
        db.read_parquet(str(path)).create_view("panel")
        first, last, invalid = db.sql("""
            SELECT min(day), max(day), count(*) FILTER (
                WHERE article IS NULL OR day IS NULL OR views IS NULL OR views < 0
            ) FROM panel
        """).fetchall()[0]
        if invalid or first is None:
            raise ValueError("Need nonempty article/day/count data without nulls or negatives.")
        dates = pd.date_range(first, last)
        if len(dates) < _RESERVED + 56:
            raise ValueError(f"Need at least {_RESERVED + 56} calendar days.")
        db.execute("""
            CREATE TEMP TABLE pages AS
            SELECT article, (row_number() OVER (ORDER BY article) - 1)::INT AS id
            FROM (SELECT DISTINCT article FROM panel)
        """)
        titles = [r[0] for r in db.sql("SELECT article FROM pages ORDER BY id").fetchall()]
        rows = db.execute(
            "SELECT id, day::DATE - ?::DATE AS t, views FROM panel JOIN pages USING (article)",
            [first],
        ).fetchnumpy()
    values = np.full((len(dates), len(titles)), np.nan)
    values[rows["t"], rows["id"]] = rows["views"]
    if np.isfinite(values).sum() != len(rows["t"]):
        raise ValueError("Duplicate article-day in panel.")
    return _Panel(dates, titles, values)


def _calendar(days: pd.DatetimeIndex) -> Matrix:
    week = days.day_of_week * (math.tau / 7)
    year = days.day_of_year * (math.tau / 365.2425)
    # Distances saturate at eight. Sentinels keep both lookups in range even
    # during a long gap between holidays, without a guessed maximum gap.
    pad = pd.Timedelta(days=9)
    start, end = days[0] - pad, days[-1] + pad
    holidays = USFederalHolidayCalendar().holidays(start, end)
    fixed = [start, end]
    fixed.extend(
        pd.Timestamp(y, m, d)
        for y in range(start.year, end.year + 1)
        for m, d in ((1, 1), (7, 4), (10, 31), (12, 25))
    )
    holidays = holidays.union(pd.DatetimeIndex(fixed)).sort_values()
    before = holidays.searchsorted(days, side="right") - 1
    after = holidays.searchsorted(days)
    lead = (holidays[after] - days).days
    lag = (days - holidays[before]).days
    return np.column_stack(
        (
            np.sin(week),
            np.cos(week),
            np.sin(year),
            np.cos(year),
            days.day,
            lead == 0,
            np.minimum(lead, 8),
            np.minimum(lag, 8),
        )
    ).astype(np.float32)


def _peer_change(change: Float, group: Index, excluded: Mask) -> Float:
    # Exclude both the focal page and the reserved generalization cohort.
    valid = ~excluded & np.isfinite(change)
    contribution = np.where(valid, change, 0)
    total = np.bincount(group, contribution)[group] - contribution
    count = np.bincount(group, valid)[group] - valid
    return np.divide(total, count, where=count > 0, out=np.full_like(total, np.nan))


@dataclass(frozen=True)
class _History:
    panel: _Panel
    topics: NDArray[np.str_]
    excluded: Mask
    eligible: Index
    calendar: Matrix
    anniversary: Index
    peers: tuple[Matrix, Matrix]
    ets: Matrix
    ets_seconds: float


def _history(panel: _Panel) -> _History:
    values = panel.views
    n, pages = values.shape
    rng = np.random.default_rng(_SEED)
    excluded = np.zeros(pages, dtype=bool)
    excluded[rng.choice(pages, pages // 10, replace=False)] = True
    topics = np.array([topic(title) for title in panel.titles])
    prefixes = [title.replace("_", " ").casefold().partition(" ")[0] for title in panel.titles]
    groups = [np.unique(keys, return_inverse=True)[1] for keys in (topics, prefixes)]
    peers = (np.empty_like(values, dtype=np.float32), np.empty_like(values, dtype=np.float32))
    ets = np.empty_like(values, dtype=np.float32)
    level = np.full(pages, np.nan)
    season = np.zeros((7, pages))
    present = np.isfinite(values)
    eligible = np.zeros_like(present)
    count = np.zeros(pages, dtype=np.int16)
    ets_seconds = 0.0
    for t in range(n):
        # ETS(A,N,A) innovations on log1p counts, first observation initializes level.
        start = perf_counter()
        s = season[t % 7]
        estimate = level + s
        ets[t] = np.expm1(np.maximum(estimate, 0))
        observed = np.log1p(values[t])
        error = np.where(present[t], observed - estimate, 0)
        error[np.isnan(error)] = 0
        level = np.where(np.isnan(level), observed, level + 0.35 * error)
        s += 0.12 * error
        ets_seconds += perf_counter() - start
        if t >= 28:
            matches = present[t - 28 : t : 7].sum(axis=0)
            eligible[t] = (
                present[t] & present[t - 1] & present[t - 7] & (matches >= 3) & (count >= 21)
            )
            change = np.log1p(values[t - 1]) - np.log1p(values[t - 8])
            for feature, group in zip(peers, groups, strict=True):
                feature[t] = _peer_change(change, group, excluded)
            count -= present[t - 28]
        count += present[t]
    dates = panel.dates
    anniversary = dates.get_indexer(dates - pd.DateOffset(years=1))
    anniversary[(dates.month == 2) & (dates.day == 29)] = -1
    return _History(
        panel,
        topics,
        excluded,
        np.flatnonzero(eligible),
        _calendar(dates),
        anniversary,
        peers,
        ets,
        ets_seconds,
    )


def _sample(history: _History, stop: int) -> Index:
    values = history.panel.views
    size = values.shape[1]
    pool = history.eligible[: history.eligible.searchsorted(stop * size)]
    pool = pool[~history.excluded[pool % size]]
    if len(pool) < 16:
        raise ValueError("Too few eligible training examples before the first forecast.")
    if len(pool) <= 64000:
        return np.asarray(pool, dtype=np.int64)
    # One random draw per equal chronological stratum, plus rare post-jump contexts.
    edges = np.linspace(0, len(pool), 52001, dtype=np.int64)
    rng = np.random.default_rng(_SEED)
    chosen = rng.integers(edges[:-1], edges[1:])
    flat = values.ravel()
    high = flat[pool - size] >= 2 * (1 + flat[pool - 7 * size])
    high[chosen] = False
    extra = np.flatnonzero(high)
    if len(extra) > 12000:
        extra = rng.choice(extra, 12000, replace=False)
    return np.sort(np.concatenate((pool[chosen], pool[extra])))


@dataclass(frozen=True)
class _Rows:
    day: Index
    page: Index
    actual: Float
    x: Matrix
    sequence: Matrix
    baselines: Forecasts
    baseline_costs: Report


def _rows(h: _History, selected: Index) -> _Rows:
    values = h.panel.views
    t, p = np.divmod(selected, values.shape[1])
    past = values[t[:, None] - np.arange(28, 0, -1), p[:, None]]
    costs: Report = {}
    start = perf_counter()
    yesterday = past[:, -1]
    costs["Yesterday"] = _cost(0, perf_counter() - start, len(t))
    start = perf_counter()
    weekly = past[:, -7]
    costs["Weekly"] = _cost(0, perf_counter() - start, len(t))
    start = perf_counter()
    weekly_center = np.nanmedian(past[:, ::7], axis=1)
    costs["Seasonal median"] = _cost(0, perf_counter() - start, len(t))
    level = np.log1p(yesterday)
    relative = (np.log1p(past) - level[:, None]).astype(np.float32)
    differences = np.diff(relative, axis=1)
    # Previous changes into the forecast weekday capture Sunday-to-Monday shifts.
    transitions = differences[:, 6::7]
    available = np.isfinite(transitions).any(axis=1)
    typical = np.full(len(t), np.nan, dtype=np.float32)
    typical[available] = np.nanmedian(transitions[available], axis=1)
    jumps = differences > math.log(2)
    last = np.where(jumps.any(axis=1), 1 + jumps[:, ::-1].argmax(axis=1), 28)
    reverse = relative[:, ::-1]

    def lag(index: Index) -> Float:
        return np.where(index >= 0, np.log1p(values[index.clip(min=0), p]), np.nan)

    anniversary = lag(h.anniversary[t])
    x = np.column_stack(
        (
            level,
            reverse[:, [1, 2, 6, 13, 27]],
            np.log1p(weekly_center) - level,
            transitions[:, -1],
            typical,
            np.nanmedian(reverse[:, :7], axis=1),
            np.nanmedian(relative, axis=1),
            np.nanstd(reverse[:, :7], axis=1),
            np.nanstd(relative, axis=1),
            np.isfinite(relative).sum(axis=1),
            1 + np.nanargmax(reverse, axis=1),
            np.nanmax(relative, axis=1),
            last,
            reverse[:, 2] - 2 * reverse[:, 1],
            lag(t - 91) - level,
            lag(t - 364) - level,
            anniversary - level,
            anniversary - lag(h.anniversary[t] - 1),
            h.calendar[t],
            h.peers[0][t, p],
            h.peers[1][t, p],
        )
    ).astype(np.float32)
    baselines = dict(
        zip(
            _BASELINES,
            (yesterday, weekly, weekly_center, h.ets[t, p].astype(float)),
            strict=True,
        )
    )
    return _Rows(t, p, values[t, p], x, relative, baselines, costs)


def _tree(name: str, params: Report) -> Any:
    depth, rounds, rate = params["depth"], params["rounds"], params["rate"]
    if name == "LightGBM":
        from lightgbm import LGBMRegressor

        return LGBMRegressor(
            objective="regression_l1",
            max_depth=depth,
            num_leaves=2**depth - 1,
            n_estimators=rounds,
            learning_rate=rate,
            n_jobs=2,
            random_state=_SEED,
            deterministic=True,
            force_col_wise=True,
            verbosity=-1,
        )
    if name == "XGBoost":
        from xgboost import XGBRegressor

        return XGBRegressor(
            objective="reg:absoluteerror",
            tree_method="hist",
            max_depth=depth,
            n_estimators=rounds,
            learning_rate=rate,
            n_jobs=2,
            random_state=_SEED,
        )
    from catboost import CatBoostRegressor

    return CatBoostRegressor(
        loss_function="MAE",
        depth=depth,
        iterations=rounds,
        learning_rate=rate,
        thread_count=2,
        random_seed=_SEED,
        allow_writing_files=False,
        allow_const_label=True,
        bootstrap_type="No",
        verbose=False,
    )


def _rss() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2)


def _cost(fit: float, predict: float, rows: int) -> Report:
    return {
        "fit_seconds": fit,
        "predict_seconds": predict,
        "predictions": rows,
        "process_high_water_mib": _rss(),
    }


def _predict(
    train: _Rows, evaluation: _Rows, chosen: dict[str, int] | None = None
) -> tuple[Forecasts, Report]:
    from wikipulse import tournament_neural

    predictions = evaluation.baselines.copy()
    costs = evaluation.baseline_costs.copy()
    target = (np.log1p(train.actual) - np.log1p(train.baselines["Yesterday"])).astype(np.float32)
    previous = np.log1p(evaluation.baselines["Yesterday"])

    def record(key: str, change: Float | Matrix, start: float, fitted: float) -> None:
        predictions[key] = np.expm1(np.maximum(0, previous + change))
        costs[key] = _cost(fitted - start, perf_counter() - fitted, len(change))

    def tree(name: str, key: str, params: Report, drop: str | None = None) -> None:
        x, future = train.x, evaluation.x
        if drop:
            keep = [g != drop for g, columns in _GROUPS.items() for _ in columns]
            x, future = x[:, keep], future[:, keep]
        model = _tree(name, params)
        start = perf_counter()
        model.fit(x, target)
        fitted = perf_counter()
        if name == "LightGBM":
            change = model.booster_.predict(future, num_threads=2)
        elif name == "CatBoost":
            change = model.predict(future, thread_count=2)
        else:
            change = model.predict(future)
        record(key, change, start, fitted)

    for name in _TREES:
        if chosen is None:
            for trial, params in enumerate(_GRID):
                tree(name, f"{name}:{trial}", params)
        else:
            tree(name, name, _GRID[chosen[name]])
    for net in ("GRU", "N-BEATS"):
        start = perf_counter()
        predict = tournament_neural.fit(net, train.sequence, target, _SEED)
        fitted = perf_counter()
        record(net, predict(evaluation.sequence), start, fitted)
    if chosen is not None:
        for group in _GROUPS:
            tree("LightGBM", f"without_{group}", _GRID[chosen["LightGBM"]], group)
    return predictions, costs


def _metrics(actual: Float, predicted: Float) -> Report:
    error = np.abs(actual - predicted)
    total = float(actual.sum())
    return {
        "rows": len(error),
        "mae": float(error.mean()) if len(error) else None,
        "wape": float(error.sum() / total) if total else None,
        "rmse": float(np.sqrt(np.mean(error**2))) if len(error) else None,
    }


def _scores(actual: Float, forecasts: Forecasts, mask: Mask) -> Report:
    truth = actual[mask]
    return {key: _metrics(truth, prediction[mask]) for key, prediction in forecasts.items()}


def _blend(forecasts: Forecasts, weights: dict[str, float]) -> Float:
    (first, a), (second, b) = weights.items()
    return forecasts[first] * a + forecasts[second] * b


def _range(h: _History, start: int, end: int) -> tuple[_Rows, _Rows, Report]:
    size = len(h.panel.titles)
    lo, hi = h.eligible.searchsorted([start * size, end * size])
    selected = h.eligible[lo:hi]
    test_start = (len(h.panel.dates) - _TEST) * size
    selected = selected[(selected >= test_start) | ~h.excluded[selected % size]]
    if not len(selected):
        raise ValueError("An evaluation window has no eligible rows.")
    fit = _rows(h, _sample(h, start))
    test = _rows(h, selected)
    dates = h.panel.dates
    scope = {
        "fit_rows": len(fit.day),
        "fit_articles": len(np.unique(fit.page)),
        "fit_through": dates[fit.day[-1]].date().isoformat(),
        "start": dates[start].date().isoformat(),
        "end": dates[end - 1].date().isoformat(),
        "rows": len(test.day),
        "possible_rows": size * (end - start),
    }
    return fit, test, scope


def _select(h: _History) -> tuple[dict[str, int], dict[str, float], Report]:
    folds: list[Report] = []
    truth = []
    guesses = []
    start = len(h.panel.dates) - _RESERVED
    for _ in range(_FOLDS):
        fit, block, scope = _range(h, start, start + _BLOCK)
        predictions, costs = _predict(fit, block)
        folds.append(
            {
                **scope,
                "costs": costs,
                "metrics": {key: _metrics(block.actual, pred) for key, pred in predictions.items()},
            }
        )
        truth.append(block.actual)
        guesses.append(predictions)
        start += _BLOCK
    y = np.concatenate(truth)
    pooled = {key: np.concatenate([g[key] for g in guesses]) for key in guesses[0]}
    scores = {key: _metrics(y, pred) for key, pred in pooled.items()}
    choices = {}
    for name in _TREES:
        errors = [scores[f"{name}:{i}"]["mae"] for i in range(len(_GRID))]
        choices[name] = int(np.argmin(errors))
    final = {key: pooled[key] for key in (*_BASELINES, "GRU", "N-BEATS")}
    final.update({name: pooled[f"{name}:{trial}"] for name, trial in choices.items()})
    # A discrete, nonnegative two-model stack fitted only to out-of-fold predictions.
    first = min(final, key=lambda key: np.abs(y - final[key]).sum())
    candidates = [
        {first: w / 10, other: (10 - w) / 10}
        for other in final
        if other != first
        for w in range(1, 10)
    ]
    weights = min(candidates, key=lambda pair: np.abs(y - _blend(final, pair)).mean())
    final["Ensemble"] = _blend(final, weights)
    results = {key: _metrics(y, pred) for key, pred in final.items()}
    return (
        choices,
        weights,
        {
            "folds": folds,
            "grid": list(_GRID),
            "trial_metrics": scores,
            "chosen_indices": choices,
            "weights": weights,
            "metrics": results,
            "selected": min(results, key=lambda key: results[key]["mae"]),
            "best_baseline": min(_BASELINES, key=lambda key: results[key]["mae"]),
        },
    )


def _strata(history: _History) -> tuple[NDArray[np.str_], Index, Report]:
    initial = history.panel.views[:-_RESERVED]
    counts = np.isfinite(initial).sum(axis=0)
    known = counts > 0
    centers = np.nanmedian(initial[:, known], axis=0)
    cuts = np.quantile(centers, [1 / 3, 2 / 3])
    tiers = np.full(len(counts), "unknown")
    tiers[known] = np.array(["low", "middle", "high"])[np.searchsorted(cuts, centers)]
    rng = np.random.default_rng(_SEED)
    cohort: list[int] = []
    for tier in ("low", "middle", "high"):
        pool = np.flatnonzero((tiers == tier) & (counts >= 42))
        cohort.extend(rng.choice(pool, min(4, len(pool)), replace=False))
    return (
        tiers,
        np.array(cohort, dtype=np.int64),
        {
            "median_views_cutpoints": cuts.tolist(),
            "through": history.panel.dates[len(initial) - 1].date().isoformat(),
            "articles": {str(t): int((tiers == t).sum()) for t in np.unique(tiers)},
        },
    )


def _prophet(panel: _Panel, cohort: Index, rows: _Rows, test: Mask, forecasts: Forecasts) -> Report:
    from prophet import Prophet

    mask = test & np.isin(rows.page, cohort)
    result = np.empty(mask.sum())
    pages = rows.page[mask]
    days = rows.day[mask]
    fit_time = predict_time = 0.0
    for i, (page, day) in enumerate(zip(pages, days, strict=True)):
        data = pd.DataFrame({"ds": panel.dates[:day], "y": np.log1p(panel.views[:day, page])})
        model = Prophet(weekly_seasonality=True, daily_seasonality=False, uncertainty_samples=0)
        start = perf_counter()
        model.fit(data.dropna().tail(365), seed=_SEED)
        fitted = perf_counter()
        future = pd.DataFrame({"ds": [panel.dates[day]]})
        prediction = float(model.predict(future)["yhat"].to_numpy()[0])
        result[i] = math.expm1(max(prediction, 0))
        fit_time += fitted - start
        predict_time += perf_counter() - fitted
    return {
        "scope": "Separate comparison only; seeded sample of up to four pages per initial "
        "traffic tier with >=42 initial observations. No replacement for test gaps. "
        "Prophet on log1p views, refit at each origin with up to 365 preceding "
        "observations. All metrics use identical one-day-ahead test rows.",
        "cohort": [panel.titles[i] for i in cohort],
        "possible_rows": len(cohort) * _TEST,
        "scored_articles": len(np.unique(pages)),
        "cost": _cost(fit_time, predict_time, len(pages)),
        "metrics": {
            "Prophet": _metrics(rows.actual[mask], result),
            **_scores(rows.actual, forecasts, mask),
        },
    }


def _interval(y: Float, predicted: Float, test: Mask, peak: Mask, nominal: float) -> Report:
    error = np.abs(np.log1p(y[~test]) - np.log1p(predicted[~test]))
    k = math.ceil((len(error) + 1) * nominal) - 1
    if k >= len(error):
        raise ValueError("Too few calibration rows for requested interval coverage.")
    radius = float(np.partition(error, k)[k])
    center = np.log1p(predicted[test])
    low, high = np.expm1(np.maximum(0, center - radius)), np.expm1(center + radius)
    covered = np.abs(np.log1p(y[test]) - center) <= radius
    return {
        "nominal": nominal,
        "calibration_rows": len(error),
        "log_radius": radius,
        "coverage": float(covered.mean()),
        "mean_width_views": float((high - low).mean()),
        "peak_coverage": float(covered[peak[test]].mean()) if peak[test].any() else None,
        "ordinary_coverage": float(covered[~peak[test]].mean()) if (~peak[test]).any() else None,
    }


def _bootstrap(days: Index, actual: Float, selected: Float, reference: Float) -> Report:
    # Sample whole dates jointly for all articles and both models, preserving weekly runs.
    candidate = np.bincount(days, np.abs(actual - selected), minlength=_TEST)
    baseline = np.bincount(days, np.abs(actual - reference), minlength=_TEST)
    counts = np.bincount(days, minlength=_TEST)
    starts = np.random.default_rng(_SEED).integers(0, _TEST, size=(2000, _TEST // 7, 1))
    draw = ((starts + np.arange(7)) % _TEST).reshape(len(starts), _TEST)
    n = counts[draw].sum(axis=1)
    base = baseline[draw].sum(axis=1)
    delta = base - candidate[draw].sum(axis=1)
    positive = base > 0
    return {
        "mae_reduction": float((baseline.sum() - candidate.sum()) / len(actual)),
        "mae_reduction_ci95": np.quantile(delta[n > 0] / n[n > 0], [0.025, 0.975]).tolist(),
        "relative_reduction": (
            float(1 - candidate.sum() / baseline.sum()) if baseline.sum() else None
        ),
        "relative_ci95": np.quantile(delta[positive] / base[positive], [0.025, 0.975]).tolist()
        if positive.any()
        else None,
        "relative_draws": int(positive.sum()),
    }


def _evaluate(h: _History) -> Report:
    tiers, cohort, strata = _strata(h)
    choices, weights, validation = _select(h)
    winner = validation["selected"]
    n = len(h.panel.dates)
    fit, rows, scope = _range(h, n - _TEST - _CAL, n)
    test = rows.day >= n - _TEST
    if not test.any() or test.all():
        raise ValueError("Need eligible rows in both calibration and test blocks.")
    preds, costs = _predict(fit, rows, choices)
    start = perf_counter()
    preds["Ensemble"] = _blend(preds, weights)
    costs["Ensemble"] = _cost(0, perf_counter() - start, len(test))
    y = rows.actual
    peak = y >= np.maximum(100, 3 * preds["Seasonal median"])
    ablations = {
        key: _metrics(y[test], preds.pop(key)[test])
        for key in list(preds)
        if key.startswith("without_")
    }
    test_start = h.panel.dates[-_TEST].date().isoformat()
    possible = len(h.panel.titles) * _TEST
    comparison = {
        name: _bootstrap(
            rows.day[test] - (n - _TEST), y[test], preds[winner][test], preds[name][test]
        )
        for name in dict.fromkeys(("Yesterday", validation["best_baseline"]))
    }

    def split(labels: NDArray[np.str_]) -> Report:
        groups = labels[rows.page]
        return {str(g): _scores(y, preds, test & (groups == g)) for g in np.unique(labels)}

    return {
        "validation": validation,
        "traffic_tiers": strata,
        "final_fit": {**scope, "costs": costs},
        "test": {
            "start": test_start,
            "end": scope["end"],
            "possible_rows": possible,
            "observed_rows": int(np.isfinite(h.panel.views[-_TEST:]).sum()),
            "scored_rows": int(test.sum()),
            "coverage": float(test.sum() / possible),
            "articles": len(np.unique(rows.page[test])),
            "metrics": _scores(y, preds, test),
            "peaks": _scores(y, preds, test & peak),
            "ordinary": _scores(y, preds, test & ~peak),
            "tiers": split(tiers),
            "topics": split(h.topics),
            "reserved_articles": _scores(y, preds, test & h.excluded[rows.page]),
            "seen_pool": _scores(y, preds, test & ~h.excluded[rows.page]),
            "intervals": {
                key: [_interval(y, pred, test, peak, level) for level in (0.8, 0.95)]
                for key, pred in preds.items()
            },
            "selected": winner,
            "improvement_over": comparison,
            "lightgbm_ablations": {"full": _metrics(y[test], preds["LightGBM"][test]), **ablations},
        },
        "prophet_subset": _prophet(h.panel, cohort, rows, test, preds),
    }


def run(panel: Path, output: Path) -> dict[str, Any]:
    """Write forecast.json for a fixed article/day/views Parquet panel and return its contents."""
    started = perf_counter()
    with panel.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    data = _read(panel)
    import torch

    prepared = perf_counter()
    history = _history(data)
    feature_seconds = perf_counter() - prepared
    threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        report = _evaluate(history)
    finally:
        torch.set_num_threads(threads)
    report["panel"] = {
        "sha256": digest,
        "articles": len(data.titles),
        "days": len(data.dates),
        "start": data.dates[0].date().isoformat(),
        "end": data.dates[-1].date().isoformat(),
        "observations": int(np.isfinite(data.views).sum()),
        "reserved_articles": int(history.excluded.sum()),
    }
    report["protocol"] = {
        "seed": _SEED,
        "forecast_horizon_days": 1,
        "availability_lag_days": 1,
        "validation_blocks": _FOLDS,
        "block_days": _BLOCK,
        "calibration_days": _CAL,
        "test_days": _TEST,
        "feature_groups": {k: list(v) for k, v in _GROUPS.items()},
        "eligibility": "Observed target and lags 1,7; >=3 of lags 7,14,21,28 and >=21 prior "
        "days in 28. Missing days excluded, trees retain NaN, networks receive "
        "an observation mask and zero centered input at gaps.",
        "fit": "Expanding origins. Global models exclude seeded 10% of articles and their "
        "peer contributions; their own prior observations remain available at inference. "
        "Excluded articles are withheld from global fitting, selection and calibration. "
        "Up to 64k examples: 52k chronological strata + up to 12k with lag1 >= "
        "2*(1+lag7). Final fit before calibration. No global refit on calibration or test. "
        "Daily lags and ETS update after each completed day, including within test.",
        "baselines": "Lag 1, lag 7, median of last 4 same weekdays, weekly ETS(A,N,A) on "
        "log1p counts (alpha=.35, gamma=.12, zero initial seasons, skip missing).",
        "features": "Trees predict log1p change with absolute loss; lags relative to yesterday. "
        "US federal observed and fixed holidays with 7-day leads/lags. Peer means "
        "use log changes lag1 vs lag8 by title topic and first token, excluding self. "
        "GRU and generic N-BEATS use only 28-day masked, centered log histories.",
        "selection": "Lowest pooled validation MAE; per-tree grid and blend of validation leader "
        "with one other candidate in 10% steps. Validation scores include tuning. "
        "Ablations refit LightGBM dropping one group, retaining persistence offset.",
        "metrics": "MAE, RMSE in views; WAPE = sum absolute errors / sum views, null if zero. "
        "Peak means actual >= max(100, 3 * seasonal median); evaluation only. "
        "Tiers are terciles of initial article medians. Topics are title heuristics.",
        "uncertainty": "Positive reduction favors selected model. Paired circular 7-day date "
        "bootstrap, 2000 draws, percentile 95% limits. Only two weeks of test. "
        "Intervals use finite-sample quantiles of absolute calibration log1p "
        "errors. Temporal dependence and distribution shifts limit coverage claims.",
    }
    report["libraries"] = {
        p: version(p)
        for p in (
            "numpy",
            "pandas",
            "duckdb",
            "torch",
            "lightgbm",
            "catboost",
            "xgboost-cpu",
            "prophet",
        )
    }
    report["resources"] = {
        "elapsed_seconds": perf_counter() - started,
        "history_seconds_including_ets_and_peers": feature_seconds,
        "ets_online_update_and_predict_seconds_all_dates": history.ets_seconds,
        "process_peak_mib": _rss(),
        "measurement": "Wall clock, CPU only. Timed fits and inference exclude shared features. "
        "Lag baselines time array views; ensemble time excludes constituent models. "
        "RSS is cumulative Linux process high-water, not incremental model memory.",
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "forecast.json").write_text(json.dumps(report, allow_nan=False, indent=2) + "\n")
    return report
