"""Learn provisional trigger categories without reading or writing human labels."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

import duckdb
import joblib
import numpy as np
import pandas as pd
from pydantic import BaseModel, ValidationError
from sklearn.compose import ColumnTransformer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, StandardScaler

from wikipulse.classifier import (
    ClassifierError,
    classification_metrics,
    date_holdout,
    holdout_summary,
)

_TRAFFIC = ["views", "baseline", "peak_ratio", "rise_days", "days_since_last_spike"]
_FEATURES = ["article", *_TRAFFIC]


class _Proposal(BaseModel):
    id: str
    article: str
    day: date
    confidence: str
    provenance: Literal["AI research · provisional, not a human label"] | None = None
    trigger: Literal[
        "unknown",
        "announcement",
        "broadcast",
        "calendar",
        "incident",
        "life_event",
        "other_news",
        "public_affairs",
        "release",
        "sports",
        "viral",
        "wikipedia",
    ]


def _read_proposals(path: Path) -> tuple[pd.DataFrame, int, str]:
    digest = hashlib.sha256()
    rows: list[tuple[str, str, date, str]] = []
    seen: set[str] = set()
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            digest.update(line)
            if not line.strip():
                continue
            try:
                proposal = _Proposal.model_validate_json(line, strict=True)
            except ValidationError as exc:
                raise ClassifierError(f"Invalid AI proposal at line {number}") from exc
            if proposal.id in seen:
                raise ClassifierError(f"Duplicate AI proposal for {proposal.id}")
            seen.add(proposal.id)
            if proposal.confidence == "Closer match" and proposal.trigger != "unknown":
                rows.append((proposal.id, proposal.article, proposal.day, proposal.trigger))
    if not rows:
        raise ClassifierError("No direct AI proposals with a known trigger")
    labels = pd.DataFrame(rows, columns=["spike_id", "article", "day", "label"])
    return labels, len(seen), digest.hexdigest()


def _spikes(
    db: duckdb.DuckDBPyConnection,
    *,
    ids: list[str] | None = None,
    start: date = date.min,
    end: date = date.max,
) -> pd.DataFrame:
    # Backfilled article_meta snapshots can describe events after the spike.
    where = "spike_id IN (SELECT unnest(?))" if ids is not None else "day BETWEEN ? AND ?"
    return db.execute(
        f"""
        SELECT spike_id, article, day, views, baseline, peak_ratio, rise_days, days_since_last_spike
        FROM spikes WHERE {where} ORDER BY day, spike_id
        """,  # noqa: S608 - fixed clauses with bound values
        [ids] if ids is not None else [start, end],
    ).fetchdf(date_as_object=True)


def _title(article: str) -> str:
    return article.replace("_", " ").casefold()


def _pipeline() -> Pipeline:
    title = TfidfVectorizer(
        preprocessor=_title, analyzer="char_wb", ngram_range=(2, 5), max_features=16000
    )
    traffic = Pipeline(
        [
            ("impute", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("log", FunctionTransformer(np.log1p)),
            ("scale", StandardScaler()),
        ]
    )
    features = ColumnTransformer(
        [("title", title, "article"), ("traffic", traffic, _TRAFFIC)],
        # Reduce the influence of raw traffic relative to the unit-length title vector.
        transformer_weights={"traffic": 0.2},
    )
    model = LogisticRegression(solver="lbfgs", class_weight="balanced", C=4, max_iter=1000)
    return Pipeline([("features", features), ("model", model)])


def fit_research(
    db: duckdb.DuckDBPyConnection, proposals: Path, models_dir: Path
) -> dict[str, object]:
    """Evaluate on future, unseen articles, then refit for local forward-only scoring."""
    labels, count, source_hash = _read_proposals(proposals)
    spikes = _spikes(db, ids=labels["spike_id"].tolist())
    frame = spikes.merge(labels, on=["spike_id", "article", "day"], validate="one_to_one")
    train, later = date_holdout(frame)
    if train["label"].nunique() < 2:
        raise ClassifierError("Need two direct trigger categories before the date holdout")
    test = later[~later["article"].isin(train["article"])]
    if test.empty:
        raise ClassifierError("No new articles in the trigger date holdout")

    model = _pipeline().fit(train[_FEATURES], train["label"])
    classes = sorted(frame["label"].unique().tolist())
    metrics = classification_metrics(test["label"], model.predict(test[_FEATURES]), classes)
    holdout = holdout_summary(train, test, metrics)
    holdout.update(
        train_articles=int(train["article"].nunique()),
        test_articles=int(test["article"].nunique()),
        excluded_repeat_rows=len(later) - len(test),
    )
    metadata: dict[str, object] = {
        "model": "tfidf_logistic",
        "provenance": "Provisional AI trigger proposals only; not verified human labels",
        "confidence": "Closer match",
        "source_file": proposals.name,
        "source_sha256": source_hash,
        "data_hash": hashlib.sha256(frame.to_csv(index=False).encode()).hexdigest(),
        "generated_at": datetime.now(UTC).isoformat(),
        "proposals": count,
        "direct_known": len(labels),
        "unmatched": len(labels) - len(frame),
        "labels": len(frame),
        "classes": classes,
        "features": _FEATURES,
        "trained_through": frame["day"].max().isoformat(),
        "holdout": holdout,
        "limitations": [
            "Scores measure agreement with provisional AI proposals, not actual causes.",
            "Unknown and weaker matches are omitted, not treated as noise.",
            "Only stored spike titles and traffic through each spike day are used. "
            "Summary and description snapshots can postdate the spike and are excluded.",
            "The saved model refits all matched direct proposals after evaluation. "
            "Its scores are uncalibrated and do not establish that any trigger occurred.",
        ],
    }
    final_model = _pipeline().fit(frame[_FEATURES], frame["label"])
    models_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(final_model, models_dir / "research_classifier.joblib")
    (models_dir / "research_classifier.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8"
    )
    return metadata


def predict_research(
    db: duckdb.DuckDBPyConnection,
    models_dir: Path,
    start: date | None = None,
    end: date | None = None,
) -> list[dict[str, object]]:
    """Return provisional top categories for spikes strictly after the refit, without DB writes."""
    metadata = json.loads((models_dir / "research_classifier.json").read_text(encoding="utf-8"))
    first = date.fromisoformat(metadata["trained_through"]) + timedelta(days=1)
    frame = _spikes(db, start=max(first, start or date.min), end=end or date.max)
    if frame.empty:
        return []
    model = joblib.load(models_dir / "research_classifier.joblib")
    probabilities = model.predict_proba(frame[_FEATURES])
    return [
        {
            "spike_id": row.spike_id,
            "article": row.article,
            "day": str(row.day),
            "trigger": str(model.classes_[index]),
            "score": float(scores[index]),
        }
        for row, scores, index in zip(
            frame.itertuples(), probabilities, probabilities.argmax(axis=1), strict=True
        )
    ]
