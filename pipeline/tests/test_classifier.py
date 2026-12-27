import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, cast

import duckdb
import pandas as pd

from wikipulse import db
from wikipulse.classifier import (
    FEATURE_COLUMNS,
    classifier_ready,
    classify_spikes,
    cross_validate,
    expanding_splits,
    train_classifier,
)
from wikipulse.config import Settings
from wikipulse.labels import LabelRow, append_label
from wikipulse.synthetic import generate_synthetic, synthetic_training_frame


def test_expanding_splits_never_leak_future_days() -> None:
    days = pd.Series(
        [date(2024, 1, 1) + timedelta(days=index) for index in range(20) for _ in range(3)]
    )
    splits = expanding_splits(days, n_splits=4)

    assert len(splits) >= 3
    for train_mask, validation_mask in splits:
        assert validation_mask.any()
        assert days[train_mask].max() < days[validation_mask].min()


def test_each_fold_uses_its_own_training_majority_and_missing_values() -> None:
    labels = ["noise", "noise", "noise", "recurring"] + ["recurring"] * 6
    frame = pd.DataFrame(
        {
            "day": [date(2024, 1, 1) + timedelta(days=i) for i in range(10)],
            "spike_id": [str(i) for i in range(10)],
            "label": labels,
            "rank_jump": [-1, None, 2, 3, 4, None, 5, 1000, 1001, 1002],
            "week_ratio": [None] * 10,
        }
    )

    model, metrics, pooled = cross_validate(frame, "logistic", n_splits=2)

    assert pooled["majority"].tolist() == ["noise", "noise", "recurring", "recurring", "recurring"]
    assert metrics["majority"]["accuracy"] == 0.6
    assert metrics["majority"]["macro_f1"] == 0.375
    assert metrics["majority"]["confusion_matrix"] == [[0, 0], [2, 3]]
    assert metrics["rows"] == 5
    assert pooled["event_probability"].eq(0.0).all()
    assert model is not None
    assert model.named_steps["impute"].statistics_[FEATURE_COLUMNS.index("rank_jump")] == 3


def test_logistic_meets_metric_floor_on_synthetic_data() -> None:
    dataset = generate_synthetic(days=120, article_count=100, seed=5, spike_rate=0.03)
    frame = synthetic_training_frame(dataset)

    model, metrics, pooled = cross_validate(frame, "logistic", n_splits=3)

    assert model is not None
    assert not pooled.empty
    assert metrics["event_f1"] >= 0.70
    assert metrics["macro_f1"] >= 0.65
    assert metrics["brier"] <= 0.25


def test_lightgbm_meets_metric_floor_on_synthetic_data() -> None:
    dataset = generate_synthetic(days=120, article_count=60, seed=9, spike_rate=0.03)
    frame = synthetic_training_frame(dataset)

    model, metrics, _pooled = cross_validate(frame, "lightgbm", n_splits=2)

    assert model is not None
    assert metrics["event_f1"] >= 0.70


def test_training_and_classification_roundtrip(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    dataset = generate_synthetic(days=90, article_count=40, seed=13, spike_rate=0.05)
    frame = synthetic_training_frame(dataset)
    sample = frame.sample(n=240, random_state=0)

    spike_rows = []
    for record in sample.to_dict("records"):
        features = {
            column: (None if pd.isna(record.get(column)) else float(record[column]))
            for column in FEATURE_COLUMNS
        }
        spike_rows.append(
            (
                str(record["spike_id"]),
                record["day"],
                str(record["article"]),
                int(record["views"]),
                float(record["z_score"]),
                "Flash",
                json.dumps(features),
                db.utc_now(),
            )
        )
    connection.executemany(
        """
        INSERT INTO spikes (spike_id, day, article, views, score, spike_type, features, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        spike_rows,
    )

    labels_path = tmp_path / "labels.csv"
    for record in sample.to_dict("records"):
        append_label(
            labels_path,
            LabelRow(
                spike_id=str(record["spike_id"]),
                article=str(record["article"]),
                date=record["day"],
                label=cast(Literal["event", "noise", "recurring"], str(record["label"])),
                labeler="synthetic",
                labeled_at=datetime(2024, 6, 1),
            ),
        )

    report = train_classifier(connection, settings, labels_path, kinds=("logistic",), n_splits=2)

    assert report.model_path.exists()
    assert report.report_path.exists()
    assert report.labels == 240
    metadata = json.loads((settings.models_dir / "classifier.json").read_text())
    holdout = metadata["holdout"]
    assert holdout["train_end"] < holdout["test_start"]
    assert report.metrics["folds"][-1]["test_end"] == holdout["train_end"]
    assert report.metrics["majority"]["rows"] == report.metrics["rows"]
    assert not classifier_ready(settings)  # Only two classes have evidence.
    held_out = sample[sample["day"] >= date.fromisoformat(holdout["test_start"])]
    assert holdout["test_rows"] == len(held_out)
    for name in ("metrics", "majority"):
        scores = holdout[name]
        assert scores["rows"] == len(held_out)
        for label, values in scores["per_class"].items():
            assert values["support"] == sum(held_out["label"] == label)
    assert classify_spikes(connection, settings) == 240
    scored = connection.execute(
        "SELECT count(*) FROM spikes WHERE class_probability IS NOT NULL"
    ).fetchone()
    assert scored == (240,)


def test_importance_reflects_reversed_signal_only_on_future_days(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    labels = tmp_path / "labels.csv"
    with duckdb.connect(":memory:") as connection:
        db.init_schema(connection)
        for i in range(80):
            day = date(2024, 1, 1) + timedelta(days=i // 8)
            event = i % 2 == 0
            views = 10000 if event == (i < 64) else 1000
            connection.execute(
                """
                INSERT INTO spikes
                    (spike_id, day, article, views, score, spike_type, features, created_at)
                VALUES (?, ?, ?, ?, 1, 'Flash', ?, ?)
                """,
                [str(i), day, str(i), views, json.dumps({"views": views}), db.utc_now()],
            )
            append_label(
                labels,
                LabelRow(
                    str(i),
                    str(i),
                    day,
                    "event" if event else "noise",
                    "synthetic",
                    datetime(2024, 1, 20),
                ),
            )
        result = train_classifier(connection, settings, labels, kinds=("logistic",))

    report = json.loads((settings.reports_dir / "classifier.json").read_text())
    assert result.metrics["accuracy"] == 1
    assert report["holdout"]["metrics"]["accuracy"] == 0
    assert report["permutation_importance"]["views"] < 0
