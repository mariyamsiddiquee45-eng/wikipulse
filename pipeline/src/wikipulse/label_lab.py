"""Local, date-ordered comparisons for human labels and provisional trigger proposals."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Any, get_args

import duckdb
import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from numpy.typing import NDArray
from sklearn.compose import ColumnTransformer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler
from threadpoolctl import threadpool_limits  # type: ignore[import-untyped]

from wikipulse.classifier import (
    FEATURE_COLUMNS,
    ClassifierError,
    build_training_frame,
    classification_metrics,
    date_holdout,
    holdout_summary,
)
from wikipulse.labels import LABELS, LabelRow, load_labels
from wikipulse.research_classifier import _Proposal, _read_proposals, _spikes, _title
from wikipulse.topics import topic

type Report = dict[str, Any]
type Matrix = NDArray[np.float64]
type Codes = NDArray[np.int64]

_SEED = 42
_KEYS = ["spike_id", "article", "day"]
_TRAFFIC = [
    "views",
    "baseline",
    "z_score",
    "peak_ratio",
    "rise_days",
    "rank",
    "rank_jump",
    "yesterday_ratio",
    "week_ratio",
    "week_trend",
    "prior_max_ratio",
]
_CALENDAR = [
    "days_since_last_spike",
    "weekday_lift",
    "annual_lift",
    "prior_burst_rate",
    "spikes_28d",
    "weekly_gap",
    "calendar_title",
    "current_year",
    "weekday",
]
_RELATED = ["related_count", "related_views", "topic_peers"]
_TITLE = ["article", "topic", "words", "has_number", "qualified"]
_CONTEXT = {
    "revisions": ["edits", "editors"],
    "device": ["desktop_share", "desktop_change"],
    "cross": ["cross_lift"],
}
_ACTIVITY = [column for fields in _CONTEXT.values() for column in fields]
_FAMILIES = ("logistic", "lightgbm", "catboost", "xgboost")
_POWERS = (0.0, 0.5, -0.5, 1.0)
_WORDS = re.compile(r"[^\W\d_]{4,}")
_COMMON = {"with", "from", "that", "this", "film", "series", "season", "list", "united", "states"}


def _related(frame: pd.DataFrame) -> None:
    # The comparison population is all spikes, never just rows picked for annotation.
    counts = np.zeros(len(frame), dtype=int)
    views = np.zeros(len(frame), dtype=float)
    traffic = frame["views"].to_numpy()
    for _, group in frame.groupby("day", sort=False):
        tokens = {
            i: set(_WORDS.findall(article.casefold())) - _COMMON
            for i, article in zip(group.index, group["article"], strict=True)
        }
        index: dict[str, set[int]] = {}
        for i, words in tokens.items():
            for word in words:
                index.setdefault(word, set()).add(i)
        for i, words in tokens.items():
            peers = {j for word in words for j in index[word] if j != i}
            counts[i] = len(peers)
            views[i] = sum(traffic[j] for j in peers)
    frame["related_count"] = counts
    frame["related_views"] = views
    same_topic = frame.groupby(["day", "topic"])["article"].transform("size") - 1
    frame["topic_peers"] = same_topic.where(frame["topic"] != "Other", 0)


def spike_features(db: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Build end-of-day predictors without using labels, summaries or future observations."""
    frame = db.execute("""
        WITH prior_days AS (
            SELECT s.spike_id, s.baseline, h.views, s.day - h.day AS lag_days
            FROM spikes s JOIN article_daily h ON h.article = s.article
                AND (h.day BETWEEN s.day - 56 AND s.day - 1
                     OR h.day BETWEEN s.day - 368 AND s.day - 362)
        ), history AS (
            SELECT spike_id,
                max(views) FILTER (lag_days = 1) AS yesterday,
                median(views) FILTER (lag_days <= 7) AS week,
                median(views) FILTER (lag_days BETWEEN 8 AND 28) AS earlier,
                median(views) FILTER (lag_days <= 28) AS typical,
                max(views) FILTER (lag_days <= 28) AS prior_max,
                median(views) FILTER (lag_days IN (7, 14, 21, 28)) AS weekday_level,
                max(views) FILTER (lag_days BETWEEN 362 AND 368) AS anniversary,
                avg((views >= 2 * greatest(baseline, 1))::INT)
                    FILTER (lag_days <= 56) AS prior_burst_rate
            FROM prior_days GROUP BY spike_id
        )
        SELECT s.spike_id, s.article, s.day, s.views, s.baseline, s.z_score, s.peak_ratio,
            s.rise_days, t.rank, s.rank_jump, s.days_since_last_spike,
            (s.views + 1.) / (h.yesterday + 1.) AS yesterday_ratio,
            (s.views + 1.) / (h.week + 1.) AS week_ratio,
            (h.week + 1.) / (h.earlier + 1.) AS week_trend,
            (h.prior_max + 1.) / (h.typical + 1.) AS prior_max_ratio,
            (h.weekday_level + 1.) / (h.typical + 1.) AS weekday_lift,
            (h.anniversary + 1.) / (h.typical + 1.) AS annual_lift,
            h.prior_burst_rate, isodow(s.day) AS weekday,
            count(*) OVER (PARTITION BY s.article ORDER BY s.day
                RANGE BETWEEN INTERVAL 28 DAYS PRECEDING AND INTERVAL 1 DAY PRECEDING)
                AS spikes_28d
        FROM spikes s LEFT JOIN history h USING (spike_id)
        LEFT JOIN top_daily t ON t.article = s.article AND t.day = s.day
        ORDER BY s.day, s.spike_id
    """).fetchdf(date_as_object=True)
    titles = frame["article"].str.replace("_", " ")
    frame["topic"] = frame["article"].map(topic)
    frame["words"] = titles.str.count(r"\S+")
    frame["has_number"] = titles.str.contains(r"\d").astype(int)
    frame["qualified"] = titles.str.contains("(", regex=False).astype(int)
    frame["calendar_title"] = titles.str.contains(
        r"\b(?:day|week|month|holiday|anniversary|annual|festival|season|episode|series|"
        r"tournament|league|championships?|cup|awards?|elections?|grand prix)\b",
        case=False,
    ).astype(int)
    frame["current_year"] = [
        int(str(day.year) in title) for day, title in zip(frame["day"], titles, strict=True)
    ]
    frame["weekly_gap"] = frame["days_since_last_spike"].isin([7, 14, 21, 28]).astype(int)
    _related(frame)
    return frame


def with_activity(frame: pd.DataFrame, lab: Path) -> pd.DataFrame:
    """Attach optional human-cohort signals by exact article and day; zero is an observation."""
    keys = ["article", "day"]
    for source, fields in (
        ("revisions", _CONTEXT["revisions"] + _CONTEXT["device"]),
        ("cross", _CONTEXT["cross"]),
    ):
        path = lab / f"{source}.parquet"
        if path.is_file():
            activity = pd.read_parquet(path)
            activity["day"] = pd.to_datetime(activity["day"]).dt.date
            columns = [*keys, *(name for name in fields if name in activity)]
            frame = frame.merge(activity[columns], how="left", on=keys, validate="many_to_one")
    for column in _ACTIVITY:
        if column not in frame:
            frame[column] = np.nan
    return frame


def _signed_log(values: Matrix) -> Matrix:
    return np.sign(values) * np.log1p(np.abs(values))


def _encoder(features: list[str], linear: bool) -> ColumnTransformer:
    categories = [name for name in ("topic", "weekday") if name in features]
    numeric = [name for name in features if name != "article" and name not in categories]
    scale = make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        FunctionTransformer(_signed_log),
        StandardScaler(),
    )
    blocks: list[tuple[str, Any, Any]] = [("numeric", scale, numeric)]
    if categories:
        blocks.append(("categorical", OneHotEncoder(handle_unknown="ignore"), categories))
    if "article" in features:
        title = TfidfVectorizer(
            preprocessor=_title,
            analyzer="char_wb",
            ngram_range=(2, 5),
            lowercase=False,
            max_features=8000 if linear else 96,
        )
        blocks.append(("title", title, "article"))
    return ColumnTransformer(
        blocks,
        sparse_threshold=1.0 if linear else 0.0,
        transformer_weights={"title": 4.0, "categorical": 2.0} if linear else None,
    )


def _estimator(family: str, complexity: float) -> Any:
    if family == "logistic":
        return LogisticRegression(C=complexity, max_iter=600, random_state=_SEED)
    if family == "lightgbm":
        return LGBMClassifier(
            n_estimators=40,
            learning_rate=0.09,
            num_leaves=int(complexity),
            min_child_samples=6,
            reg_lambda=1.0,
            verbosity=-1,
            force_col_wise=True,
            random_state=_SEED,
            n_jobs=1,
        )
    if family == "catboost":
        from catboost import CatBoostClassifier

        return CatBoostClassifier(
            iterations=36,
            learning_rate=0.12,
            depth=int(complexity),
            border_count=16,
            rsm=0.4,
            verbose=False,
            allow_writing_files=False,
            random_seed=_SEED,
            thread_count=1,
        )
    if family == "xgboost":
        from xgboost import XGBClassifier

        return XGBClassifier(
            n_estimators=36,
            learning_rate=0.1,
            max_depth=int(complexity),
            tree_method="hist",
            max_bin=32,
            colsample_bytree=0.65,
            random_state=_SEED,
            n_jobs=1,
        )
    raise ClassifierError(f"Unknown family {family}")


@dataclass(frozen=True)
class _Trial:
    family: str
    complexity: float
    weight_power: float

    def parameters(self, threshold: float) -> Report:
        key = {"logistic": "C", "lightgbm": "num_leaves"}.get(self.family, "depth")
        return {
            key: self.complexity,
            "weight_power": self.weight_power,
            "threshold_power": threshold,
        }


def _grid(family: str) -> list[_Trial]:
    sizes = {
        "logistic": (0.08, 0.8, 4.0),
        "lightgbm": (5, 12),
        "catboost": (3, 4),
        "xgboost": (2, 4),
    }
    weights = (0.0, 0.5, 1.0) if family == "logistic" else (0.0, 1.0)
    return [_Trial(family, size, power) for power in weights for size in sizes[family]]


def _codes(frame: pd.DataFrame, classes: list[str]) -> Codes:
    return np.asarray(pd.Categorical(frame["label"], categories=classes).codes, dtype=np.int64)


def _fit(trial: _Trial, x: Any, y: Codes) -> Any:
    # XGBoost requires contiguous local codes even when a fold hasn't seen every class.
    _, local, counts = np.unique(y, return_inverse=True, return_counts=True)
    weights = counts[local].astype(float) ** -trial.weight_power
    model = _estimator(trial.family, trial.complexity)
    model.fit(
        pd.DataFrame(x) if trial.family == "lightgbm" else x,
        local,
        sample_weight=weights / weights.mean(),
    )
    return model


def _probabilities(family: str, model: Any, x: Any, prior: Matrix) -> Matrix:
    params = {"thread_count": 1} if family == "catboost" else {}
    scores = model.predict_proba(pd.DataFrame(x) if family == "lightgbm" else x, **params)
    aligned = np.zeros((x.shape[0], len(prior)))
    aligned[:, prior > 0] = scores
    return aligned


def _decide(probabilities: Matrix, prior: Matrix, power: float) -> Codes:
    # A shared power limits threshold search when a rare class is missing from validation.
    adjusted = probabilities / np.where(prior > 0, prior, 1.0) ** power
    return np.asarray(adjusted.argmax(axis=1), dtype=np.int64)


@dataclass
class Candidate:
    """A development-only fit, including the predictor transform and decision rule."""

    target: str
    family: str
    features: list[str]
    classes: list[str]
    trained_through: date
    encoder: ColumnTransformer
    estimator: Any
    prior: Matrix
    threshold_power: float

    def predict_proba(self, frame: pd.DataFrame) -> Matrix:
        """Return raw, uncalibrated model probabilities on the fixed class axis."""
        x = self.encoder.transform(frame[self.features])
        return _probabilities(self.family, self.estimator, x, self.prior)

    def predict(self, frame: pd.DataFrame) -> NDArray[np.str_]:
        """Apply the validation-selected multiclass decision thresholds."""
        return np.asarray(self.classes)[
            _decide(self.predict_proba(frame), self.prior, self.threshold_power)
        ]


def _splits(train: pd.DataFrame) -> list[tuple[pd.DataFrame, pd.DataFrame]]:
    # Half the rows, not half the dates: the earliest dates often have one annotation each.
    days = np.sort(train["day"].unique())
    start = max(1, int(days.searchsorted(train["day"].iloc[len(train) // 2])))
    folds = []
    for window in np.array_split(days[start:], 4):
        if len(window):
            earlier = train[train["day"] < window[0]]
            if earlier["label"].nunique() >= 2:
                folds.append((earlier, train[train["day"].isin(window)]))
    if not folds:
        raise ClassifierError("Need earlier examples of two classes before a validation window")
    return folds


def _macro(actual: Codes, predicted: Codes, n: int) -> float:
    tp = np.bincount(actual[actual == predicted], minlength=n)
    total = np.bincount(actual, minlength=n) + np.bincount(predicted, minlength=n)
    return float(np.mean(2 * tp / np.maximum(total, 1)))


def _search(
    grid: list[_Trial],
    features: list[str],
    classes: list[str],
    folds: list[tuple[pd.DataFrame, pd.DataFrame]],
) -> tuple[_Trial, float, Report]:
    started = perf_counter()
    n = len(classes)
    truth = np.concatenate([_codes(later, classes) for _, later in folds])
    priors = np.empty((len(truth), n))
    pooled = np.empty((len(grid), len(truth), n))
    offset = 0
    for earlier, later in folds:
        encoder = _encoder(features, grid[0].family == "logistic")
        x = encoder.fit_transform(earlier[features])
        validation = encoder.transform(later[features])
        y = _codes(earlier, classes)
        prior = np.bincount(y, minlength=n) / len(y)
        section = slice(offset, offset + len(later))
        priors[section] = prior
        for i, trial in enumerate(grid):
            model = _fit(trial, x, y)
            pooled[i, section] = _probabilities(trial.family, model, validation, prior)
        offset += len(later)

    trials = []
    for i, trial in enumerate(grid):
        scores = {p: _macro(truth, _decide(pooled[i], priors, p), n) for p in _POWERS}
        power = max(scores, key=scores.__getitem__)
        trials.append(
            {**trial.parameters(power), "macro_f1": scores[power], "argmax_f1": scores[0.0]}
        )
    best = max(range(len(grid)), key=lambda i: trials[i]["macro_f1"])
    power = trials[best]["threshold_power"]
    predicted = _decide(pooled[best], priors, power)
    labels = np.asarray(classes)
    validation = classification_metrics(pd.Series(labels[truth]), labels[predicted], classes)
    return (
        grid[best],
        power,
        {
            "model": grid[best].family,
            "parameters": grid[best].parameters(power),
            "validation": validation,
            "trials": trials,
            "search_seconds": perf_counter() - started,
        },
    )


def _intervals(
    test: pd.DataFrame,
    predicted: Codes,
    classes: list[str],
    majority: int,
    group: str,
) -> Report:
    actual = _codes(test, classes)
    ids, units = pd.factorize(test[group])
    n = len(classes)
    rng = np.random.default_rng(_SEED)
    weights = rng.multinomial(len(units), np.full(len(units), 1 / len(units)), size=1000)

    def counts(codes: Codes) -> Matrix:
        grouped = np.zeros((len(units), n))
        np.add.at(grouped, (ids, codes), 1)
        return weights @ grouped

    def interval(values: Matrix) -> list[float]:
        return [float(q) for q in np.quantile(values, [0.025, 0.975])]

    observed = counts(actual)
    correct = np.zeros((len(units), n))
    np.add.at(correct, (ids, actual), actual == predicted)
    tp = weights @ correct
    f1 = 2 * tp / np.maximum(1, observed + counts(predicted))
    macro = f1.mean(axis=1)
    total = observed.sum(axis=1)
    baseline = 2 * observed[:, majority] / (total + observed[:, majority]) / n
    return {
        "units": len(units),
        "macro_f1": interval(macro),
        "accuracy": interval(tp.sum(axis=1) / total),
        "macro_f1_minus_majority": interval(macro - baseline),
        "per_class_f1": {name: interval(f1[:, i]) for i, name in enumerate(classes)},
    }


def _test_sets(train: pd.DataFrame, later: pd.DataFrame) -> dict[str, pd.DataFrame]:
    unseen = later[~later["article"].isin(train["article"])]
    if unseen.empty:
        raise ClassifierError("No unseen articles in the date holdout")
    return {"holdout": later, "unseen": unseen}


def _evaluate(
    train: pd.DataFrame,
    tests: dict[str, pd.DataFrame],
    classes: list[str],
    trial: _Trial,
    power: float,
    features: list[str],
    target: str,
    report: Report,
) -> tuple[Candidate, Codes]:
    started = perf_counter()
    encoder = _encoder(features, trial.family == "logistic")
    x = encoder.fit_transform(train[features])
    y = _codes(train, classes)
    prior = np.bincount(y, minlength=len(classes)) / len(y)
    fitted = Candidate(
        target,
        trial.family,
        features,
        classes,
        train["day"].max(),
        encoder,
        _fit(trial, x, y),
        prior,
        power,
    )
    report["fit_seconds"] = perf_counter() - started
    started = perf_counter()
    later = tests["holdout"]
    scores = fitted.predict_proba(later)
    predictions = _decide(scores, prior, power)
    report["predict_seconds"] = perf_counter() - started
    for name, test in tests.items():
        rows = later.index.get_indexer(test.index)
        metrics = classification_metrics(
            test["label"], np.asarray(classes)[predictions[rows]], classes
        )
        truth = np.eye(len(classes))[_codes(test, classes)]
        metrics["brier"] = float(np.mean(np.sum((scores[rows] - truth) ** 2, axis=1)))
        report[name] = metrics
    return fitted, predictions


def _summary(
    train: pd.DataFrame,
    test: pd.DataFrame,
    fitted: Candidate,
    metrics: Report,
    n_later: int,
    predictions: Codes,
) -> Report:
    result = holdout_summary(train, test, metrics)
    classes = fitted.classes
    prior = fitted.prior
    observed = np.eye(len(classes))[_codes(test, classes)]
    result.update(
        train_articles=int(train["article"].nunique()),
        test_articles=int(test["article"].nunique()),
        article_overlap=len(set(train["article"]) & set(test["article"])),
        excluded_repeat_rows=n_later - len(test),
        prior={
            "probabilities": dict(zip(classes, prior.tolist(), strict=True)),
            "brier": float(np.mean(np.sum((observed - prior) ** 2, axis=1))),
            "accuracy": result["majority"]["accuracy"],
            "macro_f1": result["majority"]["macro_f1"],
        },
        uncertainty={
            group: _intervals(test, predictions, classes, int(prior.argmax()), group)
            for group in ("article", "day")
        },
    )
    return result


def _counts(frame: pd.DataFrame, classes: list[str]) -> dict[str, int]:
    counts = frame["label"].value_counts()
    return {name: int(counts.get(name, 0)) for name in classes}


def _experiment(
    target: str,
    frame: pd.DataFrame,
    classes: list[str],
    models: Path,
) -> Report:
    started = perf_counter()
    train, later = date_holdout(frame)
    folds = _splits(train)
    tests = _test_sets(train, later)
    activity = [name for name in _ACTIVITY if name in train and train[name].notna().any()]
    groups = {"traffic": _TRAFFIC, "calendar": _CALENDAR, "related": _RELATED, "title": _TITLE}
    if activity:
        groups["activity"] = activity
    features = [column for group in groups.values() for column in group]
    searches = [_search(_grid(family), features, classes, folds) for family in _FAMILIES]
    best, power, winner = max(searches, key=lambda result: result[2]["validation"]["macro_f1"])
    ablations = {"traffic_only": _TRAFFIC}
    for group, names in groups.items():
        if group != "traffic":
            ablations["without_" + group] = [name for name in features if name not in names]
    for group, names in _CONTEXT.items():
        if 0 < len(set(activity).intersection(names)) < len(activity):
            ablations["without_" + group] = [name for name in features if name not in names]
    summaries: Report = {}
    for trial, threshold, report in searches:
        fitted, predictions = _evaluate(
            train, tests, classes, trial, threshold, features, target, report
        )
        path = models / f"{target}_{trial.family}.joblib"
        joblib.dump(fitted, path)
        report["bundle"] = f"data/models/lab/{path.name}"
        report["bytes"] = path.stat().st_size
        if report is winner:
            summaries = {
                name: _summary(
                    train,
                    test,
                    fitted,
                    report[name],
                    len(later),
                    predictions[later.index.get_indexer(test.index)],
                )
                for name, test in tests.items()
            }
    comparisons: Report = {}
    for name, subset in ablations.items():
        comparison: Report = {"features": subset}
        _evaluate(train, tests, classes, best, power, subset, target, comparison)
        comparisons[name] = comparison
    validation = winner["validation"]
    limitations = [
        "These dates have been examined before. This is a retrospective comparison.",
        "Absent classes contribute zero to macro F1, including in bootstrap samples.",
        "The sample is selected. Scores are not calibrated probabilities.",
    ]
    unsupported = [name for name, row in validation["per_class"].items() if not row["support"]]
    if unsupported:
        limitations.append(
            "Validation contains no examples of "
            + ", ".join(unsupported)
            + ". Model selection cannot estimate recall for these classes."
        )
    if target == "trigger":
        limitations.append(
            "Agreement with provisional AI proposals does not establish causes. "
            "Unknown and weaker matches are excluded."
        )
    else:
        limitations.append(
            "Labels can reflect later information. Splits use spike day, not annotation time."
        )
        if "cross_lift" in activity:
            limitations.append(
                "Foreign page traffic uses current Wikidata sitelinks to identify a matching "
                "edition. Page mappings may have changed since the spike."
            )
    return {
        "labels": len(frame),
        "classes": classes,
        "counts": _counts(frame, classes),
        "train_counts": _counts(train, classes),
        "validation": validation,
        "folds": [
            {
                "train_end": str(a["day"].max()),
                "validation_start": str(b["day"].min()),
                "validation_end": str(b["day"].max()),
                "train_counts": _counts(a, classes),
                "validation_counts": _counts(b, classes),
            }
            for a, b in folds
        ],
        "model": best.family,
        "parameters": winner["parameters"],
        "bundle": winner["bundle"],
        "features": features,
        "feature_groups": groups,
        "observed_activity": {
            name: {"train": int(train[name].count()), "holdout": int(later[name].count())}
            for name in _ACTIVITY
            if name in frame
        },
        "candidates": [report for _, _, report in searches],
        "ablations": comparisons,
        "historical_split": "holdout" if target == "human" else "unseen",
        **summaries,
        "data_sha256": hashlib.sha256(frame.to_csv(index=False).encode()).hexdigest(),
        "limitations": limitations,
        "elapsed_seconds": perf_counter() - started,
    }


def _historical(
    data: Path, labels: dict[str, LabelRow], weak: pd.DataFrame, result: Report
) -> None:
    # Compare the recorded evaluation, never the production model refit on the test rows.
    with duckdb.connect(data / "wikipulse.duckdb", read_only=True) as db:
        db.execute("SET threads=1")
        for target, name in (("human", "classifier"), ("trigger", "research_classifier")):
            path = data / "models" / f"{name}.json"
            if not path.is_file():
                continue
            task = result[target]
            previous = json.loads(path.read_text(encoding="utf-8"))
            comparable = task[task["historical_split"]]
            if target == "human":
                old = build_training_frame(db, labels)[
                    ["spike_id", "day", "label", *FEATURE_COLUMNS]
                ]
            else:
                old = _spikes(db, ids=weak["spike_id"].tolist()).merge(
                    weak, on=_KEYS, validate="one_to_one"
                )
            digest = hashlib.sha256(old.to_csv(index=False).encode()).hexdigest()
            if (
                digest != previous["data_hash"]
                or any(
                    previous["holdout"][k] != comparable[k]
                    for k in ("train_rows", "test_rows", "train_end", "test_start", "test_end")
                )
                or previous["classes"] != task["classes"]
            ):
                task["limitations"].append(
                    "Archived benchmark inputs differ; no direct comparison."
                )
                continue
            baseline = previous["holdout"]["metrics"]
            task["historical"] = {
                "model": previous["model"],
                "data_sha256": digest,
                "accuracy": baseline["accuracy"],
                "macro_f1": baseline["macro_f1"],
                "macro_f1_delta": comparable["metrics"]["macro_f1"] - baseline["macro_f1"],
            }


def run(root: Path, output: Path) -> Report:
    """Fit both targets independently and write lab-only candidate bundles and metrics."""
    started = perf_counter()
    data = root / "data"
    human_path = root / "labels" / "labels.csv"
    labels = load_labels(human_path)
    human = pd.DataFrame(
        [(row.spike_id, row.article, row.date, row.label) for row in labels.values()],
        columns=[*_KEYS, "label"],
    )
    proposals = data / "reports" / "label-research" / "ai-proposals.jsonl"
    weak, count, digest = _read_proposals(proposals)
    triggers = sorted(set(get_args(_Proposal.model_fields["trigger"].annotation)) - {"unknown"})
    models = data / "models" / "lab"
    models.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(data / "wikipulse.duckdb", read_only=True) as db:
        db.execute("SET threads=1")
        features = spike_features(db)
    result: Report = {
        "protocol": {
            "seed": _SEED,
            "split": "Last fifth of distinct spike dates. Unseen excludes development articles.",
            "selection": (
                "Pooled expanding-window macro F1 on a fixed class axis. Ties prefer earlier "
                "trials. Candidate and ablation holdout scores are not used for selection."
            ),
            "weighting": (
                "Training weights proportional to inverse frequency raised to weight_power, "
                "normalized to mean one."
            ),
            "decision": (
                "Argmax of raw probability divided by training prior to threshold_power. "
                "No class-specific threshold fitting."
            ),
            "threshold_grid": list(_POWERS),
            "features": (
                "Spike-day titles, traffic through day end, calendar and same-day related spikes. "
                "No summaries, proposal text, notes, label availability or predictions."
            ),
            "activity": (
                "Only human models use revisions, desktop use and cross-edition traffic. "
                "Training medians replace gaps without missingness flags. Coverage is selective."
            ),
            "ablations": (
                "Refit selected model at fixed settings and thresholds. Title ablation drops "
                "direct text and topic, retaining calendar and related-traffic signals."
            ),
            "uncertainty": (
                "Paired 95% percentile intervals from 1000 cluster resamples by article or day "
                "separately. Fixed model. No allowance for selection."
            ),
            "brier": (
                "Mean sum of squared class errors before thresholding. The empirical-prior "
                "argmax equals the training majority."
            ),
            "bundles": "Family winners trained through train_end only. No production changes.",
        },
    }
    with threadpool_limits(limits=1):
        for target, source, classes, total, sha in (
            (
                "human",
                human,
                sorted(LABELS),
                len(labels),
                hashlib.sha256(human_path.read_bytes()).hexdigest(),
            ),
            ("trigger", weak, triggers, count, digest),
        ):
            frame = features.merge(source, on=_KEYS, validate="one_to_one")
            if target == "human":
                frame = with_activity(frame, data / "lab")
            task = _experiment(target, frame, classes, models)
            task.update(
                source_rows=total,
                eligible_rows=len(source),
                unmatched=len(source) - len(frame),
                source_sha256=sha,
            )
            result[target] = task
    _historical(data, labels, weak, result)
    result["elapsed_seconds"] = perf_counter() - started
    output.mkdir(parents=True, exist_ok=True)
    (output / "classification.json").write_text(
        json.dumps(result, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    return result
