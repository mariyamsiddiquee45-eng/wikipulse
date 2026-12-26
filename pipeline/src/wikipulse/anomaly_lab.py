"""Compare causal spike scores on archived traffic, with paired intervention replays."""

import json
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from numpy.typing import NDArray
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score

from wikipulse.labels import label_counts, load_labels

Float = NDArray[np.float64]
Int = NDArray[np.int64]
Bool = NDArray[np.bool_]
Record = dict[str, Any]

NAMES = ("Robust z-score", "Isolation Forest", "Forecast residual", "Tuned fusion")
MODEL_SEEDS = (11, 37, 83)
CAL_SEEDS = (71, 73, 79)
TEST_SEEDS = (101, 103, 107, 109, 113)
BUDGET = 0.02
PROFILES = {"peak": [1, 0, 0, 0], "ramp": [0.25, 0.5, 0.75, 1], "multiday": [1, 1, 0.75, 0.5]}
STRENGTH = (0.5, 1.5, 4.0)


def _archive(root: Path) -> tuple[pd.DataFrame, Float, Record]:
    with duckdb.connect(str(root / "data/wikipulse.duckdb"), read_only=True) as db:
        frame = db.execute(
            """
            WITH first_seen AS (
                SELECT article, min(day) AS first_top FROM top_daily GROUP BY article
            )
            SELECT a.article, a.day, a.views, f.first_top, t.rank AS top_rank,
                   p.rank AS previous_rank, e.rank AS edit_rank,
                   d.top_ok AND y.top_ok AS rank_covered, d.edits_ok
            FROM article_daily a JOIN first_seen f USING (article)
            LEFT JOIN top_daily t USING (article, day)
            LEFT JOIN top_daily p ON p.article = a.article AND p.day = a.day - 1
            LEFT JOIN edits e ON e.article = a.article AND e.day = a.day
            LEFT JOIN days d ON d.day = a.day
            LEFT JOIN days y ON y.day = a.day - 1
            WHERE a.day >= f.first_top - 28 AND a.day <= (SELECT max(day) FROM top_daily)
            ORDER BY a.article, a.day
            """
        ).df()
        bounds = db.execute("SELECT min(day), max(day) FROM top_daily").fetchone()
        spikes = set(db.execute("SELECT spike_id, article, day FROM spikes").fetchall())
    if not bounds or bounds[0] is None or (bounds[1] - bounds[0]).days < 69:
        raise ValueError("Need at least 70 calendar days of top lists for anomaly replay.")
    labels = load_labels(root / "labels/labels.csv").values()
    matched = [row for row in labels if (row.spike_id, row.article, row.date) in spikes]
    lookup = {(row.article, row.date): row.label for row in matched}
    # Natural keys are unique. Equal endpoints 28 rows and 28 days apart exclude every gap.
    valid = (frame.article == frame.article.shift(28)) & (
        frame.day - frame.day.shift(28) == pd.Timedelta(days=28)
    )
    rows = frame.loc[valid & (frame.day >= frame.first_top)].copy()
    rows["label"] = [lookup.get(key) for key in zip(rows.article, rows.day.dt.date, strict=True)]
    audit = {
        "first_day": bounds[0].isoformat(),
        "last_day": bounds[1].isoformat(),
        "labels": {
            "file": label_counts(labels),
            "matched_spike_id_article_day": label_counts(matched),
            "unmatched": len(labels) - len(matched),
            "eligible_all_periods_including_first_top": _counts(rows),
        },
    }
    return rows, frame.views.to_numpy(dtype=float), audit


def _counts(rows: pd.DataFrame) -> dict[str, int]:
    return {str(k): int(v) for k, v in rows.label.value_counts().items()}


@dataclass
class _Features:
    z: Float
    changes: Float
    above_median: Bool
    predictors: Float


def _features(rows: pd.DataFrame, views: Float, times: Record | None = None) -> _Features:
    windows = np.lib.stride_tricks.sliding_window_view(views, 29)[rows.index.to_numpy() - 28]
    past, today = windows[:, :-1], windows[:, -1]
    center = np.median(past, axis=1)
    typical = np.median(past[:, ::7], axis=1)
    start = perf_counter()
    adjusted = np.clip(typical, 0.1 * center, 10 * center)
    mad = 1.4826 * np.median(np.abs(past - center[:, None]), axis=1)
    z = (today - adjusted) / np.where(mad > 0, mad, 1.0)
    if times is not None:
        times[NAMES[0]]["score_seconds"] = perf_counter() - start
    logs = np.log1p(past)
    recent = logs[:, -7:]
    monthly = np.log1p(center)
    week = np.median(recent, axis=1)
    changes = np.log1p(today)[:, None] - np.column_stack((logs[:, -1], logs[:, -7], week, monthly))
    angle = rows.day.dt.day_of_week.to_numpy() * (2 * np.pi / 7)
    predictors = np.column_stack(
        (
            logs[:, [-1, -2, -7, -14, -28]],
            np.log1p(typical),
            week,
            monthly,
            week - monthly,
            logs[:, -1] - logs[:, -2],
            recent.std(axis=1),
            logs.std(axis=1),
            np.sin(angle),
            np.cos(angle),
        )
    )
    return _Features(z, changes, today > center, predictors)


@dataclass
class _Models:
    forests: list[IsolationForest]
    forecasts: list[LGBMRegressor]


def _fit(data: _Features, times: Record) -> _Models:
    start = perf_counter()
    forests = [
        IsolationForest(n_estimators=64, n_jobs=1, random_state=seed).fit(data.changes)
        for seed in MODEL_SEEDS
    ]
    times[NAMES[1]]["fit_seconds"] = perf_counter() - start
    start = perf_counter()
    forecasts = [
        LGBMRegressor(
            objective="quantile",
            alpha=0.9,
            n_estimators=80,
            learning_rate=0.08,
            num_leaves=15,
            min_child_samples=40,
            colsample_bytree=0.85,
            random_state=seed,
            deterministic=True,
            force_col_wise=True,
            verbosity=-1,
            n_jobs=1,
        ).fit(data.predictors, data.changes[:, 0])
        for seed in MODEL_SEEDS
    ]
    times[NAMES[2]]["fit_seconds"] = perf_counter() - start
    return _Models(forests, forecasts)


def _scores(data: _Features, models: _Models, times: Record | None = None) -> Float:
    start = perf_counter()
    anomaly = np.mean([-m.score_samples(data.changes) for m in models.forests], axis=0)
    anomaly[~data.above_median] = 0
    mid = perf_counter()
    forecasts = [m.booster_.predict(data.predictors, num_threads=1) for m in models.forecasts]
    residual = data.changes[:, 0] - np.mean(forecasts, axis=0)
    if times is not None:
        times[NAMES[1]]["score_seconds"] = mid - start
        times[NAMES[2]]["score_seconds"] = perf_counter() - mid
    return np.column_stack((data.z, anomaly, residual))


@dataclass
class _Plant:
    starts: Int
    shape: Int
    strength: Float
    owner: Int
    delay: Int

    @property
    def positions(self) -> Int:
        return self.starts[self.owner] + self.delay


def _inject(rows: pd.DataFrame, views: Float, seed: int) -> tuple[_Plant, Float]:
    # Require the longest profile to fit irrespective of shape. Never span a gap or split.
    valid = (rows.article == rows.article.shift(-3)) & (
        rows.day.shift(-3) - rows.day == pd.Timedelta(days=3)
    )
    rng = np.random.default_rng(seed)
    candidates = rng.permutation(np.flatnonzero(valid.to_numpy()))
    # One event per title makes alert-episode matching unambiguous, even for long streaks.
    _, first = np.unique(rows.article.to_numpy()[candidates], return_index=True)
    count = min(len(first), max(1, round(len(rows) / 100)))
    if not count:
        raise ValueError("Need an eligible four-day run to plant an anomaly.")
    starts = candidates[rng.choice(first, count, replace=False)]
    cells = rng.permutation(np.arange(count) % (len(PROFILES) * len(STRENGTH)))
    shape = cells % len(PROFILES)
    strength = np.asarray(STRENGTH)[cells // len(PROFILES)]
    profile = np.asarray(list(PROFILES.values()))[shape]
    owner, delay = np.nonzero(profile)
    plant = _Plant(starts, shape, strength, owner, delay)
    indices = rows.index.to_numpy()
    previous = indices[starts, None] - np.arange(1, 8)
    size = strength * np.maximum(1, np.median(views[previous], axis=1))
    changed = views.copy()
    changed[indices[plant.positions]] += np.maximum(1, np.rint(size[owner] * profile[owner, delay]))
    return plant, changed


def _trials(
    rows: pd.DataFrame, views: Float, models: _Models, seeds: tuple[int, ...]
) -> tuple[list[_Plant], Float]:
    plants = []
    trials = []
    for seed in seeds:
        plant, changed = _inject(rows, views, seed)
        plants.append(plant)
        trials.append(_scores(_features(rows, changed), models))
    return plants, np.stack(trials)


def _threshold(scores: Float) -> float:
    # Strict exceedance, so ties cannot exceed the calibration alert budget.
    return float(np.quantile(scores, 1 - BUDGET, method="higher"))


def _tails(reference: Float, scores: Float) -> Float:
    n = len(reference) + 1
    transformed = np.empty_like(scores)
    for i, column in enumerate(reference.T):
        ranks = np.searchsorted(np.sort(column), scores[..., i], side="left")
        transformed[..., i] = np.log(n / (n - ranks))
    return transformed


def _hit(plant: _Plant, flags: Bool) -> Bool:
    return np.bincount(plant.owner[flags[plant.positions]], minlength=len(plant.starts)) > 0


def _objective(original: Float, trials: Float, plants: list[_Plant]) -> float:
    cutoff = _threshold(original)
    baseline = original > cutoff
    gains = []
    for plant, scores in zip(plants, trials, strict=True):
        flags = scores > cutoff
        new_events = _hit(plant, flags) & ~_hit(plant, baseline)
        new_points = flags[plant.positions] & ~baseline[plant.positions]
        gains.append((new_events.mean() + new_points.mean()) / 2)
    return float(np.mean(gains))


def _fuse(transformed: Float, weights: Float) -> Float:
    return np.asarray(np.einsum("...i,i->...", transformed, weights), dtype=float)


def _calibrate(
    original: Float, trials: Float, plants: list[_Plant]
) -> tuple[Float, Float, Float, Float]:
    clean = _tails(original, original)
    planted = _tails(original, trials)
    grid = [
        np.array([i, j, 10 - i - j]) / 10
        for i in range(10)
        for j in range(min(10, 11 - i))
        if i + j > 0
    ]
    gains = [_objective(_fuse(clean, w), _fuse(planted, w), plants) for w in grid]
    best = int(np.argmax(gains))
    weights = grid[best]
    utility = [_objective(column, trials[..., i], plants) for i, column in enumerate(original.T)]
    scores = np.column_stack((original, _fuse(clean, weights)))
    thresholds = np.array([_threshold(column) for column in scores.T])
    rates = (scores > thresholds).mean(axis=0)
    return weights, thresholds, rates, np.array([*utility, gains[best]])


def _ratio(a: int, b: int) -> float | None:
    return a / b if b else None


def _overlap(hits: int, predicted: int, planted: int) -> Record:
    return {
        "planted": planted,
        "predicted": predicted,
        "hits": hits,
        "precision": _ratio(hits, predicted),
        "recall": _ratio(hits, planted),
        "f1": _ratio(2 * hits, predicted + planted),
    }


def _summarize_events(events: pd.DataFrame) -> Record:
    return {
        "events": len(events),
        "hits": int(events.hit.sum()),
        "recall": float(events.hit.mean()),
        "new_hits": int(events.new_hit.sum()),
        "new_recall": float(events.new_hit.mean()),
        "onset_recall": float((events.delay == 0).mean()),
    }


def _evaluate(
    rows: pd.DataFrame, plants: list[_Plant], scores: Float, threshold: float, baseline: Bool
) -> tuple[Record, pd.DataFrame]:
    flags = scores > threshold
    truth = np.zeros_like(flags)
    events = []
    consecutive = (
        (rows.article == rows.article.shift()) & (rows.day.diff() == pd.Timedelta(days=1))
    ).to_numpy(dtype=bool)
    episodes = int((flags & ~(consecutive & np.roll(flags, 1, axis=1))).sum())
    for i, plant in enumerate(plants):
        truth[i, plant.positions] = True
        detected = flags[i, plant.positions]
        delay = np.full(len(plant.starts), 4)
        np.minimum.at(delay, plant.owner[detected], plant.delay[detected])
        events.append(
            pd.DataFrame(
                {
                    "article": rows.article.to_numpy()[plant.starts],
                    "shape": np.asarray(list(PROFILES))[plant.shape],
                    "strength": plant.strength,
                    "seed": TEST_SEEDS[i],
                    "delay": delay,
                    "hit": delay < 4,
                    "new_hit": (delay < 4) & ~_hit(plant, baseline),
                }
            )
        )
    pooled = pd.concat(events, ignore_index=True)
    latencies = pooled.loc[pooled.hit, "delay"]
    point = _overlap(int((flags & truth).sum()), int(flags.sum()), int(truth.sum()))
    new_hits = int((flags & truth & ~baseline).sum())
    point.update(
        average_precision=float(average_precision_score(truth.ravel(), scores.ravel())),
        new_hits=new_hits,
        new_recall=new_hits / int(truth.sum()),
        additional_off_window_alerts=int((flags & ~truth & ~baseline).sum()),
    )
    event = _overlap(int(pooled.hit.sum()), episodes, len(pooled))
    event.update(
        _summarize_events(pooled),
        median_delay_days=float(latencies.median()) if len(latencies) else None,
        mean_delay_days=float(latencies.mean()) if len(latencies) else None,
    )
    details = {
        f"by_{key}": {str(k): _summarize_events(group) for k, group in pooled.groupby(key)}
        for key in ("shape", "strength", "seed")
    }
    return {"point": point, "event": event, **details}, pooled


def _paired_intervals(events: list[pd.DataFrame]) -> Float:
    # Resample titles, keeping their matched events across seeds and models together.
    article, names = pd.factorize(events[0].article)
    counts = np.bincount(article)
    totals = np.array([np.bincount(article, weights=e.new_hit) for e in events])
    draw = np.random.default_rng(47).integers(len(names), size=(500, len(names)))
    deltas = (totals - totals[0])[:, draw].sum(axis=2) / counts[draw].sum(axis=1)
    return np.asarray(np.quantile(deltas, [0.025, 0.975], axis=1).T, dtype=float)


def _proxy(rows: pd.DataFrame, flags: Bool, covered: Bool, corroborated: Bool) -> Record:
    observed = covered & corroborated
    n = int(covered.sum())
    alerts = int((covered & flags).sum())
    matches = int((observed & flags).sum())
    count = int(observed.sum())
    return {
        "covered_dates": int(rows.day[covered].nunique()),
        "covered_rows": n,
        "alerts": alerts,
        "proxy_rows": count,
        "matched_alerts": matches,
        "proxy_rate": _ratio(count, n),
        "proxy_rate_among_alerts": _ratio(matches, alerts),
        "lift": _ratio(matches * n, alerts * count),
    }


def _unmodified(rows: pd.DataFrame, flags: Bool) -> Record:
    edits = rows.edits_ok.to_numpy(dtype=bool, na_value=False)
    ranks = rows.rank_covered.to_numpy(dtype=bool, na_value=False)
    edited = rows.edit_rank.notna().to_numpy()
    ranked = rows.top_rank.notna().to_numpy()
    jump = (rows.top_rank.fillna(1001) <= 200) & (rows.previous_rank.fillna(1001) > 500)
    return {
        "rows": len(rows),
        "alerts": int(flags.sum()),
        "alert_rate": _ratio(int(flags.sum()), len(rows)),
        "most_edited": _proxy(rows, flags, edits, edited),
        "most_edited_among_ranked": _proxy(rows, flags, edits & ranked, edited),
        "top_rank_jump": _proxy(rows, flags, ranks, jump.to_numpy(dtype=bool)),
        "flagged_labels": _counts(rows.loc[flags]),
    }


def _period(rows: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> Record:
    return {
        "start": start.date().isoformat(),
        "end": end.date().isoformat(),
        "rows": len(rows),
        "dates": int(rows.day.nunique()),
        "articles": int(rows.article.nunique()),
    }


def run(root: Path, output: Path) -> dict[str, Any]:
    """Write the matched archive replay, label audit and operating costs to anomalies.json."""
    start = perf_counter()
    rows, views, audit = _archive(root)
    end = pd.Timestamp(audit["last_day"])
    day = pd.Timedelta(days=1)
    test_start = end - 41 * day
    cal_start = test_start - 14 * day
    prior = rows.loc[rows.day > rows.first_top]
    train = prior.loc[prior.day < cal_start]
    cal = prior.loc[(prior.day >= cal_start) & (prior.day < test_start)]
    test = prior.loc[prior.day >= test_start]
    newcomers = rows.loc[(rows.day >= test_start) & (rows.day == rows.first_top)]
    if min(len(train), len(cal), len(test)) < 100:
        raise ValueError("Need at least 100 eligible article-days per anomaly split.")
    audit["labels"].update(test_prior_top=_counts(test), test_first_top=_counts(newcomers))
    times: Record = {name: {"fit_seconds": 0.0, "score_seconds": 0.0} for name in NAMES}
    models = _fit(_features(train, views), times)
    reference = _scores(_features(cal, views), models)
    plants, trials = _trials(cal, views, models, CAL_SEEDS)
    tuning = perf_counter()
    weights, thresholds, rates, utility = _calibrate(reference, trials, plants)
    times[NAMES[-1]]["fit_seconds"] = perf_counter() - tuning
    scoring = perf_counter()
    data = _features(test, views, times)
    shared = perf_counter() - scoring - times[NAMES[0]]["score_seconds"]
    clean = _scores(data, models, times)
    fusion = perf_counter()
    original = np.column_stack((clean, _fuse(_tails(reference, clean), weights)))
    times[NAMES[-1]]["score_seconds"] = perf_counter() - fusion
    test_seconds = perf_counter() - scoring
    plants, trials = _trials(test, views, models, TEST_SEEDS)
    test_scores = [*np.moveaxis(trials, 2, 0), _fuse(_tails(reference, trials), weights)]
    if not newcomers.empty:
        raw = _scores(_features(newcomers, views), models)
        first_scores = np.column_stack((raw, _fuse(_tails(reference, raw), weights)))
    else:
        first_scores = np.empty((0, len(NAMES)))
    detectors = []
    outcomes = []
    for i, name in enumerate(NAMES):
        threshold = float(thresholds[i])
        alerts = original[:, i] > threshold
        metrics, events = _evaluate(test, plants, test_scores[i], threshold, alerts)
        outcomes.append(events)
        detectors.append(
            {
                "name": name,
                "threshold": threshold,
                "calibration_alert_rate": float(rates[i]),
                "calibration_utility": float(utility[i]),
                "unmodified": _unmodified(test, alerts),
                "first_top_flagged_labels": _counts(newcomers.loc[first_scores[:, i] > threshold]),
                **metrics,
            }
        )
    for detector, interval in zip(detectors, _paired_intervals(outcomes), strict=True):
        detector["new_event_recall_delta_vs_mad_95pct"] = interval.tolist()
    report = {
        "archive": audit,
        "train": _period(train, pd.Timestamp(audit["first_day"]), cal_start - day),
        "calibration": _period(cal, cal_start, test_start - day),
        "test": _period(test, test_start, end),
        "first_top_audit": _period(newcomers, test_start, end),
        "model_seeds": list(MODEL_SEEDS),
        "calibration_seeds": list(CAL_SEEDS),
        "test_seeds": list(TEST_SEEDS),
        "calibration_alert_budget": BUDGET,
        "fusion_weights": dict(zip(NAMES[:3], weights.tolist(), strict=True)),
        "selected_on_calibration": NAMES[int(np.argmax(utility))],
        "profiles": PROFILES,
        "strengths": list(STRENGTH),
        "detectors": detectors,
        "efficiency": {
            "seconds_total_before_write": perf_counter() - start,
            "unmodified_test_seconds": test_seconds,
            "test_rows_per_second": len(test) / test_seconds,
            "shared_features_seconds": shared,
            "incremental_seconds_after_shared_features": times,
        },
        "protocol": [
            "Prior top-list appearance and 28 consecutive prior days required. Only past views "
            "and calendar enter forecasts. No views floor. First appearances audited separately.",
            "Weekday-adjusted 28-day MAD z; Isolation Forest on log changes from yesterday, "
            "last week and 7/28-day medians, gated above monthly median; residual above the "
            "LightGBM 90th percentile forecast of log change. Learned scores average seeds.",
            "Strictly above each untouched calibration 98th percentile. Fusion mixes negative "
            "log empirical tail probabilities in 0.1 steps (at least two components). Select "
            "by mean calibration new point and new event recall, equally weighted.",
            "One draw per ~100 rows, at most one per article per seed. Sample eligible titles "
            "then a four-day start uniformly. Add rounded multiples of prior seven-day median "
            "(minimum one view), recompute histories. Separate calibration and test replays.",
            "Pooled intervention overlap only: one alert run per contiguous article streak, "
            "one match per overlapping planted event, delay from onset to first hit. New hits "
            "exclude points or entire windows already alerted without injection. Paired 95% "
            "percentile intervals resample titles 500 times across test seeds, not dates.",
            "Unmodified alert rate is a false-alarm proxy, not a false-positive rate. Edits "
            "use covered most-edited lists only. Rank jump means outside top 500 yesterday "
            "to top 200 today; rank also depends on traffic. Neither proxy establishes cause.",
        ],
        "limitations": [
            "Backfilled candidate histories are selected, sparse and may end at a spike. "
            "Results do not represent Wikipedia, prospective monitoring or unseen articles.",
            "Injection precision depends on planted prevalence; off-window alerts may be "
            "real events. Seeds reuse archived days. Intervals do not capture calendar shocks.",
            "File labels are matched to existing spike ID, article and date only. They describe "
            "previously selected spikes, not a blind review of alerts and non-alerts. Real "
            "precision, recall and missed-event coverage remain unknown.",
        ],
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "anomalies.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return report
