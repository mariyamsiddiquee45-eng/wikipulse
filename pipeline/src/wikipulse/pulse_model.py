"""Day-ahead breakout ranks and direct count forecasts from completed UTC days only."""

from dataclasses import dataclass
from datetime import date
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
from numpy.typing import NDArray

from wikipulse.pulse_signals import KINDS, Signals
from wikipulse.tournament import _calendar

Float = NDArray[np.float64]
Matrix = NDArray[np.float32]
Index = NDArray[np.int64]
Mask = NDArray[np.bool_]
Report = dict[str, Any]
_DAYS = (1, 3, 7)
_BLOCKS = 3
_CALIBRATION = 14
_TRAIN = 2 * 365
_MAX_BLOCK = 14
_BLEND = (0.0, 0.25, 0.5, 0.75, 1.0)
_RECENCY = 365.0
# Label maturity between training, calibration, testing, and final observation.
_MARGIN = 3 * (max(_DAYS) + 1) + _CALIBRATION


@dataclass(frozen=True)
class _Panel:
    dates: pd.DatetimeIndex
    titles: list[str]
    views: Float
    day: Index
    base: Float
    page: Index
    last: Float
    seasonal: dict[int, Float]
    growth: Float
    threshold: Float
    eligible: Mask
    scale: Float
    features: Matrix
    traffic: Index


def _panel(history: pd.DataFrame, titles: list[str], cutoff: date) -> _Panel:
    titles = sorted(titles)
    source = history.loc[history.article.isin(titles) & (history.day <= cutoff)]
    if source.empty:
        raise ValueError("No counts through cutoff for the tracked pages")
    dates = pd.date_range(source.day.min(), cutoff)
    if len(dates) < 90:
        raise ValueError("Need at least 90 calendar days for training and evaluation")
    views = (
        source.pivot(index="day", columns="article", values="views")
        .reindex(index=dates.date, columns=titles)
        .to_numpy(dtype=float)
    )
    # Earlier days remain available for anniversary features, not as training rows.
    first = max(28, len(dates) - _TRAIN - _MARGIN - _BLOCKS * _MAX_BLOCK)
    t, p = np.nonzero(np.isfinite(views[first:]))
    t += first
    past = views[t[:, None] - np.arange(29), p[:, None]]
    current = np.median(past[:, 7::7], axis=1)
    # For +7 the previous target weekday is still in the future (cutoff + 1).
    matched = {d: past[:, 7 - (d + 1) % 7 :: 7] for d in _DAYS}
    keep = np.isfinite(matched[1]).all(axis=1)
    if not np.any(keep & (t == len(dates) - 1)):
        raise ValueError("No tracked page has sufficient matching weekdays at cutoff")
    # Only +1 weekdays define breakout eligibility. Other weekday features
    # can be missing without removing this page from the forecast or ranking.
    seasonal = {1: np.median(matched[1][keep], axis=1)}
    for d in (3, 7):
        weekdays = matched[d][keep]
        available = np.isfinite(weekdays).any(axis=1)
        if available.all():
            seasonal[d] = np.nanmedian(weekdays, axis=1)
        else:
            seasonal[d] = np.full(len(weekdays), np.nan)
            seasonal[d][available] = np.nanmedian(weekdays[available], axis=1)
    t, p, past, current = t[keep], p[keep], past[keep], current[keep]
    last, previous = past[:, 0], past[:, 1]
    growth = np.divide(last, previous, out=np.full_like(last, np.nan), where=previous > 0)
    threshold = np.maximum(1000, np.ceil(3 * seasonal[1]))
    eligible = last < np.maximum(1000, 3 * current)

    log = np.log1p(past)
    level = log[:, 0]
    rise = level - log[:, 1]
    peak_age = np.nanargmax(log, axis=1)
    volatility = np.nanstd(log, axis=1)
    # A month-wide median is less sensitive than the four weekdays to a second
    # unrelated spike; weekday effects enter separately in the correction.
    recent = np.nanmedian(log, axis=1)
    # Buckets are recomputed at each origin, not inferred from future popularity.
    traffic = np.searchsorted(np.log1p([1000, 10000]), recent, side="right")
    features = np.column_stack(
        (
            level,
            rise,
            rise - (log[:, 1] - log[:, 2]),
            level[:, None] - log[:, [3, 7, 14, 28]],
            level - np.log1p(current),
            level - np.nanmedian(log[:, :7], axis=1),
            level - recent,
            peak_age,
            level - log[np.arange(len(t)), peak_age],
            volatility,
            np.nanstd(log[:, :7], axis=1),
            traffic,
            level - np.nanmedian(log[:, 14:], axis=1),
        )
    ).astype(np.float32)
    return _Panel(
        dates,
        titles,
        views,
        t,
        recent,
        p,
        last,
        seasonal,
        growth,
        threshold,
        eligible,
        0.1 + volatility,
        features,
        traffic,
    )


def _design(panel: _Panel, days: int) -> tuple[Matrix, Float]:
    lead = days + 1
    t, p = panel.day, panel.page
    targets = panel.dates + pd.Timedelta(days=lead)
    year = panel.dates.get_indexer(targets - pd.DateOffset(years=1))
    year[(targets.month == 2) & (targets.day == 29)] = -1
    anniversary = year[t]
    # Compare the same calendar date with its neighbours a week either side, last year.
    matched = anniversary >= 7
    annual = np.full(len(t), np.nan)
    prior = np.full(len(t), np.nan)
    a, q = anniversary[matched], p[matched]
    annual[matched] = np.log1p(panel.views[a, q])
    prior[matched] = annual[matched] - 0.5 * (
        np.log1p(panel.views[a - 7, q]) + np.log1p(panel.views[a + 7, q])
    )
    # The 52-week lag preserves weekday, unlike a calendar anniversary.
    weekly_year = np.full(len(t), np.nan)
    same_weekday = t + lead - 364
    prior_year = same_weekday >= 0
    weekly_year[prior_year] = np.log1p(panel.views[same_weekday[prior_year], p[prior_year]])
    two_years = panel.dates.get_indexer(targets - pd.DateOffset(years=2))
    two_years[(targets.month == 2) & (targets.day == 29)] = -1
    older = np.full(len(t), np.nan)
    valid = two_years[t] >= 0
    older[valid] = np.log1p(panel.views[two_years[t[valid]], p[valid]])
    recent = panel.views[t - (7 - lead % 7), p]
    seasonal = np.log1p(panel.seasonal[days])
    x = np.column_stack(
        (
            panel.features,
            seasonal - np.log1p(panel.last),
            np.log1p(recent) - seasonal,
            np.log1p(panel.threshold) - np.log1p(panel.last),
            annual - seasonal,
            prior,
            weekly_year - seasonal,
            older - seasonal,
            _calendar(targets)[t],
        )
    ).astype(np.float32, copy=False)
    actual = np.full(len(t), np.nan)
    mature = t + lead < len(panel.dates)
    actual[mature] = panel.views[t[mature] + lead, p[mature]]
    return x, actual


def _calendar_inputs(panel: _Panel, snapshots: Signals, days: int) -> Matrix:
    """A missing snapshot is unknown, not a negative observation."""
    values = np.full((len(panel.day), len(KINDS)), np.nan, dtype=np.float32)
    positions = {name: i for i, name in enumerate(panel.titles)}
    for day, (entries, available) in snapshots.items():
        origin = (day - panel.dates[0].date()).days
        start, stop = np.searchsorted(panel.day, [origin, origin + 1])
        if start == stop:
            continue
        for kind in available:
            values[start:stop, KINDS.index(kind)] = 0
        pages = panel.page[start:stop]
        for title, events in entries.items():
            page = positions.get(title)
            if page is None:
                continue
            index = np.searchsorted(pages, page)
            if index == len(pages) or pages[index] != page:
                continue
            for kind, when in events.items():
                distance = abs((when - day).days - days - 1)
                values[start + index, KINDS.index(kind)] = (
                    1.0 if kind == "news" else 1 / (distance + 1)
                )
    return values


def _languages(panel: _Panel, multilingual: pd.DataFrame) -> Matrix | None:
    if multilingual.empty:
        return None
    source = multilingual.loc[
        multilingual.article.isin(panel.titles)
        & (multilingual.day <= panel.dates[-1].date())
        & (multilingual.language != "en")
    ]
    if source.empty:
        return None
    counts = source.pivot(index="day", columns=["article", "language"], values="views")
    # A small pseudocount limits the influence of changes from a handful of readers.
    log = (10 + counts.reindex(panel.dates.date)).apply(np.log)
    daily = log.diff().T.groupby(level=0)
    weekly = log.diff(7).T.groupby(level=0)
    return np.column_stack(
        [
            signal.reindex(panel.titles).to_numpy(dtype=float)[panel.page, panel.day]
            for signal in (daily.max(), daily.mean(), weekly.max())
        ]
    ).astype(np.float32)


def _learn(
    x: Matrix,
    y: Float,
    fit: Mask,
    predict: Mask,
    *,
    binary: bool = False,
    rounds: int = 28,
    learning_rate: float = 0.15,
    min_data_in_leaf: int = 20,
    weight: Float | None = None,
) -> Float:
    model = lgb.train(
        {
            "objective": "binary" if binary else "regression_l1",
            "learning_rate": learning_rate,
            "num_leaves": 15,
            "max_bin": 63,
            "bin_construct_sample_cnt": 8192,
            "min_data_in_leaf": min_data_in_leaf,
            "num_threads": 2,
            "deterministic": True,
            "force_col_wise": True,
            "seed": 1729,
            "verbosity": -1,
        },
        lgb.Dataset(
            x[fit],
            label=y[fit],
            weight=None if weight is None else weight[fit],
        ),
        num_boost_round=rounds,
        keep_training_booster=True,
    )
    return np.asarray(model.predict(x[predict], num_threads=2), dtype=float)


def _ranks(day: Index, growth: Float, scores: Float) -> Index:
    # Input is sorted by date, then title. Equal scores break on growth, then title.
    order = np.lexsort((-np.nan_to_num(growth, nan=-1), -scores, day))
    counts = np.bincount(day)
    starts = np.cumsum(counts) - counts
    ranks = np.empty_like(day)
    ranks[order] = 1 + np.arange(len(day)) - starts[day]
    return ranks


def _score_floor(day: Index, scores: Float, ranks: Index, outcomes: Float) -> float:
    """Choose the broadest supported rule on earlier top tens, not on today's results."""
    known = (ranks <= 10) & np.isfinite(outcomes)
    for floor in (0.05, 0.1, 0.2, 0.35, 0.5, 0.65, 0.8):
        subset = known & (scores >= floor)
        if subset.sum() < 10 or np.unique(day[subset]).size < 5:
            continue
        if outcomes[subset].mean() >= 0.25:
            return floor
    return float("inf")


def _rank_block(
    panel: _Panel,
    x: Matrix,
    actual: Float,
    start: int,
    test: Mask,
    ranks: Index,
    baseline: Index,
    picks: Mask,
) -> None:
    candidates = test & panel.eligible
    if not candidates.any():
        return
    mature = panel.day + 2
    # Rank the whole calibration pool before dropping unknown outcomes. Leave
    # two days for each label to mature before the next stage.
    split = start - 43
    cal = panel.eligible & (panel.day >= split) & (mature <= start)
    fit = panel.eligible & np.isfinite(actual) & (mature <= split) & (mature > split - _TRAIN)
    labels = np.where(np.isfinite(actual), actual >= panel.threshold, np.nan)
    day, growth = panel.day[candidates], panel.growth[candidates]
    baseline[candidates] = _ranks(day, growth, np.zeros_like(day, dtype=float))
    if not cal.any() or np.unique(labels[fit]).size < 2:
        ranks[candidates] = baseline[candidates]
        return
    scores = _learn(
        x,
        labels,
        fit,
        cal | candidates,
        binary=True,
        rounds=120,
        learning_rate=0.08,
        min_data_in_leaf=30,
    )
    past, current = np.split(scores, [int(cal.sum())])
    order = _ranks(panel.day[cal], panel.growth[cal], past)
    floor = _score_floor(panel.day[cal], past, order, labels[cal])
    ranks[candidates] = _ranks(day, growth, current)
    picks[candidates] = (ranks[candidates] <= 10) & (current >= floor)


def _breakouts(actual: Float, panel: _Panel, ranks: Index, baseline: Index, picks: Mask) -> Report:
    ranked = (ranks > 0) & (panel.day < len(panel.dates) - 1)
    known = ranked & np.isfinite(actual)
    positive = known & (actual >= panel.threshold)
    picked = known & picks
    quotas = np.bincount(panel.day[picks], minlength=len(panel.dates))
    fast = known & (baseline <= quotas[panel.day])
    hits = int(positive[picked].sum())
    return {
        "rows": int(known.sum()),
        "missing": int((ranked & ~known).sum()),
        "selective": True,
        "checked": int(picked.sum()),
        "positives": int(positive.sum()),
        "precision": hits / int(picked.sum()) if picked.any() else None,
        "recall": hits / int(positive.sum()) if positive.any() else None,
        "baselinePrecision": float(positive[fast].mean()) if fast.any() else None,
    }


def _estimate(
    x: Matrix,
    panel: _Panel,
    actual: Float,
    fit: Mask,
    predict: Mask,
    *,
    weight: Float | None = None,
) -> tuple[Float, Float]:
    """Return log-scale forecasts from a robust monthly level and the latest count.

    A level correction handles reversals after a spike. Forecasting the change from
    the last count instead lets sustained shifts persist without learning their full
    magnitude. The caller chooses their blend and sample weighting on earlier labels.
    """
    truth = np.log1p(actual)
    last = np.log1p(panel.last)
    level = panel.base[predict] + _learn(x, truth - panel.base, fit, predict, weight=weight)
    change = last[predict] + _learn(
        x, truth - last, fit, predict, rounds=72, learning_rate=0.085, weight=weight
    )
    return np.maximum(0, level), np.maximum(0, change)


def _forecast_block(
    panel: _Panel,
    x: Matrix,
    actual: Float,
    days: int,
    start: int,
    test: Mask,
    language_count: int = 0,
) -> tuple[Float, Float, Float, Float | None]:
    # Last calibration label must be observable by the first test origin. Likewise,
    # every fit label must be observable by the first calibration origin.
    mature = panel.day + days + 1
    cal_start = start - days - _CALIBRATION
    known = np.isfinite(actual)
    cal = known & (panel.day >= cal_start) & (mature <= start)
    fit = known & (mature <= cal_start) & (mature > cal_start - _TRAIN)
    if not fit.any() or cal.sum() < 4:
        raise ValueError("Insufficient observed training or calibration targets")
    predict = cal | test
    n = int(cal.sum())
    # Choose the origin blend and training sample weighting on observed calibration
    # labels only. Short histories have no anniversary features, so the level origin
    # loses to the latest count; longer histories and drifting traffic vary by block.
    # Never fit this choice on the reported block.
    age = panel.day[fit].max() - panel.day
    weights: list[Float | None] = [
        None,
        np.where(fit, np.exp(-np.log(2) * np.maximum(age, 0) / _RECENCY), 0.0),
    ]
    best: tuple[float, float, Float | None, Float] | None = None
    for weight in weights:
        level, change = _estimate(x, panel, actual, fit, predict, weight=weight)
        for alpha in _BLEND:
            estimate = np.maximum(0, alpha * level + (1 - alpha) * change)
            error = float(np.abs(np.rint(np.expm1(estimate[:n])) - actual[cal]).mean())
            if best is None or error < best[0]:
                best = (error, alpha, weight, estimate)
    if best is None:
        raise ValueError("No calibration estimate available")
    _, alpha, weight, estimates = best
    errors = np.abs(np.log1p(actual[cal]) - estimates[:n]) / panel.scale[cal]
    quantile = int(np.ceil(0.8 * (n + 1))) - 1
    radius = np.partition(errors, quantile)[quantile] * panel.scale[test]
    center = estimates[n:]
    lower = np.floor(np.expm1(np.maximum(0, center - radius)))
    upper = np.ceil(np.expm1(center + radius))
    extra = None
    if language_count and days == 1:
        usable = np.isfinite(x[:, -language_count:]).any(axis=1)
        paired = test & usable & known
        if paired.any() and (fit & usable).any():
            adjusted_level, adjusted_change = _estimate(
                x[:, :-language_count], panel, actual, fit, paired, weight=weight
            )
            adjusted = np.maximum(0, alpha * adjusted_level + (1 - alpha) * adjusted_change)
            extra = np.full(test.sum(), np.nan)
            extra[paired[test]] = np.rint(np.expm1(adjusted))
    return np.rint(np.expm1(center)), lower, upper, extra


def _mae(y: Float, prediction: Float) -> float:
    return float(np.abs(y - prediction).mean())


def predict(
    history: pd.DataFrame,
    titles: list[str],
    cutoff: date,
    multilingual: pd.DataFrame,
    *,
    roster_since: date | None = None,
    signals: Signals | None = None,
) -> Report:
    """Evaluate rolling time splits and forecast 1, 3 and 7 days from cutoff + 1 UTC."""
    panel = _panel(history, titles, cutoff)
    n = len(panel.dates)
    # Short histories still leave 28 lag days and at least two weeks to fit.
    block = min(_MAX_BLOCK, (n - 28 - _MARGIN - 14) // _BLOCKS)
    # All three horizons use the same target dates. Even the earliest +7 origin
    # must be on or after title selection, not just before the target count.
    first = n - block * _BLOCKS
    if roster_since is not None:
        selected = (roster_since - panel.dates[0].date()).days
        first = max(first, selected + max(_DAYS) + 1)
    evaluate = first < n
    metrics: Report = {
        "start": panel.dates[min(first, n - 1)].date().isoformat(),
        "rosterSince": roster_since.isoformat() if roster_since else None,
        "end": cutoff.isoformat(),
        "horizons": [],
        "cross": None,
    }
    ranks = np.zeros_like(panel.day)
    baseline = np.zeros_like(ranks)
    picks = np.zeros(len(ranks), dtype=bool)
    latest = np.flatnonzero(panel.day == n - 1)
    outlook: dict[int, list[Report]] = {int(i): [] for i in latest}
    languages = _languages(panel, multilingual)
    for days in _DAYS:
        x, actual = _design(panel, days)
        if signals or languages is not None:
            features = [x]
            if signals:
                features.append(_calendar_inputs(panel, signals, days))
            if languages is not None:
                features.append(languages)
            x = np.column_stack(features)
            del features
        expected, lower, upper, cross = np.full((4, len(actual)), np.nan)
        lead = days + 1
        for start in [*range(first - lead, n - lead, block), n - 1]:
            stop = n if start == n - 1 else min(start + block, n - lead)
            test = (panel.day >= start) & (panel.day < stop)
            if not test.any():
                continue
            if days == 1:
                _rank_block(panel, x, actual, start, test, ranks, baseline, picks)
            expected[test], lower[test], upper[test], extra = _forecast_block(
                panel,
                x,
                actual,
                days,
                start,
                test,
                languages.shape[1] if languages is not None else 0,
            )
            if extra is not None:
                cross[test] = extra
        if evaluate and days == 1:
            metrics.update(_breakouts(actual, panel, ranks, baseline, picks))
            paired = np.isfinite(cross)
            if paired.any():
                metrics["cross"] = {
                    "rows": int(paired.sum()),
                    "withMae": _mae(actual[paired], expected[paired]),
                    "withoutMae": _mae(actual[paired], cross[paired]),
                }
        # All retrospective comparators must use the same observed cases.
        known = np.isfinite(actual) & np.isfinite(expected) & np.isfinite(panel.seasonal[days])
        y = actual[known]
        for i in latest:
            outlook[int(i)].append(
                {
                    "days": days,
                    "expected": int(expected[i]),
                    "lower": int(lower[i]),
                    "upper": int(upper[i]),
                }
            )
        if not len(y):
            continue
        metrics["horizons"].append(
            {
                "days": days,
                "rows": len(y),
                "mae": _mae(y, expected[known]),
                "baselineMae": _mae(y, panel.last[known]),
                "seasonalMae": _mae(y, panel.seasonal[days][known]),
                "coverage": float(((lower[known] <= y) & (y <= upper[known])).mean()),
            }
        )
    signals_today = signals[cutoff].by_title if signals and cutoff in signals else {}
    pages = {
        panel.titles[panel.page[i]]: {
            "rank": int(ranks[i]) or None,
            "picked": bool(picks[i]),
            "threshold": int(panel.threshold[i]),
            "growth": float(panel.growth[i]) if np.isfinite(panel.growth[i]) else None,
            "outlook": outlook[int(i)],
            "signals": {
                key: str(value)
                for key, value in signals_today.get(panel.titles[panel.page[i]], {}).items()
            },
        }
        for i in latest
    }
    return {"metrics": metrics if metrics["horizons"] else None, "pages": pages}
