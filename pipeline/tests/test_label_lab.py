import json
from datetime import date, timedelta
from pathlib import Path

import duckdb
import joblib
import numpy as np
import pandas as pd
import pytest

from wikipulse import db, label_lab
from wikipulse.classifier import ClassifierError
from wikipulse.labels import LabelRow, append_label


def _spike(con: duckdb.DuckDBPyConnection, key: str, title: str, day: date, views: int) -> None:
    con.execute(
        """
        INSERT INTO spikes (spike_id, article, day, views, baseline, score, spike_type,
                            features, predicted_class, created_at)
        VALUES (?, ?, ?, ?, 10, 1, 'Flash', '{"hint":"sports"}', 'noise', now())
        """,
        [key, title, day, views],
    )


def test_related_traffic_is_same_day_and_history_is_strictly_prior() -> None:
    day = date(2026, 4, 5)
    title = "Ocean_City_Championship"
    with duckdb.connect(":memory:") as con:
        db.init_schema(con)
        _spike(con, "prior", title, day - timedelta(days=28), 100)
        _spike(con, "old", title, day - timedelta(days=29), 100)
        _spike(con, "a", title, day, 109)
        _spike(con, "b", "Ocean_City_Football", day, 30)
        _spike(con, "c", "Mountain_Village", day, 500)
        for lag, value in [(365, 109), (7, 19), (2, 9), (1, 9), (0, 109)]:
            con.execute(
                "INSERT INTO article_daily VALUES (?, ?, ?, now())",
                [day - timedelta(days=lag), title, value],
            )
        before = label_lab.spike_features(con)
        row = before.loc[before["spike_id"] == "a"].iloc[0]
        assert row["spikes_28d"] == 1
        assert row["related_count"] == 1
        assert row["related_views"] == 30
        assert row["annual_lift"] == 11
        assert row["weekday_lift"] == 2
        assert row["yesterday_ratio"] == 11
        assert row["calendar_title"] == 1
        tomorrow = day + timedelta(days=1)
        _spike(con, "d", "Ocean_City_League", tomorrow, 2000)
        con.execute("INSERT INTO article_daily VALUES (?, ?, 90000, now())", [tomorrow, title])
        con.execute("UPDATE spikes SET predicted_class='recurring', features='{}'")
        con.execute(
            "INSERT INTO article_meta VALUES (?, ?, 'sports', 'sports', 'sports', now())",
            [title, title],
        )
        after = label_lab.spike_features(con)
        pd.testing.assert_frame_equal(before, after[after["day"] <= day])


def test_activity_preserves_missing_values_and_requires_exact_keys(tmp_path: Path) -> None:
    days = [date(2026, 4, 5), date(2026, 4, 6)]
    frame = pd.DataFrame({"article": ["First", "First"], "day": days})
    absent = label_lab.with_activity(frame.copy(), tmp_path)
    assert absent[["edits", "editors", "desktop_share", "cross_lift"]].isna().all().all()
    activity = frame.iloc[:1].assign(edits=0, editors=0, desktop_change=-0.3, label="noise")
    activity.to_parquet(tmp_path / "revisions.parquet")
    frame.iloc[1:].assign(cross_lift=-1.2).to_parquet(tmp_path / "cross.parquet")
    joined = label_lab.with_activity(frame, tmp_path)
    assert joined.loc[0, "edits"] == 0
    assert joined["edits"].isna().iloc[1]
    assert joined.loc[0, "desktop_change"] == -0.3
    assert joined["cross_lift"].isna().iloc[0]
    assert joined.loc[1, "cross_lift"] == -1.2
    assert "label" not in joined
    pd.concat([activity, activity]).to_parquet(tmp_path / "revisions.parquet")
    with pytest.raises(pd.errors.MergeError):
        label_lab.with_activity(frame, tmp_path)


def test_repeated_titles_cannot_form_an_unseen_test() -> None:
    earlier = pd.DataFrame({"article": ["Anna", "Ben"]})
    later = pd.DataFrame({"article": ["Ben", "Ben"]})
    with pytest.raises(ClassifierError, match="No unseen articles"):
        label_lab._test_sets(earlier, later)


def test_absent_classes_and_rare_class_threshold_adjustment() -> None:
    prior = np.array([0.9, 0.0, 0.1])
    scores = np.array([[0.7, 0, 0.3], [0.99, 0, 0.01]])
    raw = label_lab._decide(scores, prior, 0.0)
    adjusted = label_lab._decide(scores, prior, 0.5)
    assert raw.tolist() == [0, 0]
    assert adjusted.tolist() == [2, 0]
    assert label_lab._macro(np.array([2, 0]), adjusted, 3) == pytest.approx(2 / 3)


def _archive(root: Path) -> None:
    data = root / "data"
    proposals = data / "reports" / "label-research" / "ai-proposals.jsonl"
    proposals.parent.mkdir(parents=True)
    rows = []
    activity = []
    with duckdb.connect(data / "wikipulse.duckdb") as con:
        db.init_schema(con)
        for day_number in range(1, 11):
            day = date(2026, 4, day_number)
            for title, trigger, views in (
                ("City_Football", "sports", 500),
                ("Founders_Day", "calendar", 90),
                ("Daily_Broadcast", "broadcast", 240),
            ):
                key = f"{title}_{day_number}"
                article = "City_Football_1" if day_number == 9 and trigger == "sports" else key
                _spike(con, key, article, day, views)
                append_label(
                    root / "labels" / "labels.csv",
                    LabelRow(
                        key,
                        article,
                        day,
                        "recurring" if trigger == "calendar" else "event",
                        "test",
                        db.utc_now(),
                        "not a predictor",
                    ),
                )
                rows.append(
                    json.dumps(
                        {
                            "id": key,
                            "article": article,
                            "day": str(day),
                            "trigger": trigger,
                            "confidence": "Possible match"
                            if day_number == 10 and views == 240
                            else "Closer match",
                            "why": trigger,
                            "description": trigger,
                        }
                    )
                )
                activity.append({"day": day, "article": article, "edits": views // 5})
    proposals.write_text("\n".join(rows))
    (data / "lab").mkdir()
    pd.DataFrame(activity).to_parquet(data / "lab" / "revisions.parquet")


def test_lab_bundles_reproduce_future_metrics_without_crossing_targets(tmp_path: Path) -> None:
    pytest.importorskip("catboost")
    pytest.importorskip("xgboost")
    _archive(tmp_path)
    output = tmp_path / "reports"
    report = label_lab.run(tmp_path, output)
    assert report == json.loads((output / "classification.json").read_text())
    human = report["human"]
    trigger = report["trigger"]
    assert human["labels"] == 30
    assert trigger["labels"] == 29
    assert trigger["unseen"]["test_rows"] == 4
    assert human["unseen"]["test_rows"] == 5
    assert "edits" in human["features"]
    assert "edits" not in human["ablations"]["without_activity"]["features"]
    assert "edits" not in trigger["features"]
    assert human["holdout"]["article_overlap"] == 1
    assert human["holdout"]["prior"]["probabilities"]["event"] == pytest.approx(2 / 3)
    with duckdb.connect(tmp_path / "data" / "wikipulse.duckdb", read_only=True) as con:
        frame = label_lab.spike_features(con)
    later = frame[frame["day"] >= date(2026, 4, 9)]
    for target, task in (("human", human), ("trigger", trigger)):
        assert task["unseen"]["article_overlap"] == 0
        assert task["holdout"]["train_end"] < task["holdout"]["test_start"]
        for fold in task["folds"]:
            assert fold["train_end"] < fold["validation_start"]
            assert fold["validation_end"] < task["holdout"]["test_start"]
        if target == "human":
            test = label_lab.with_activity(later, tmp_path / "data" / "lab")
            truth = ["recurring" if "Day" in title else "event" for title in test["article"]]
        else:
            test = later[later["article"] != "Daily_Broadcast_10"]
            truth = [
                "sports" if "City" in title else "calendar" if "Day" in title else "broadcast"
                for title in test["article"]
            ]
        for candidate in task["candidates"]:
            model = joblib.load(tmp_path / candidate["bundle"])
            assert model.trained_through == date(2026, 4, 8)
            predicted = model.predict(test)
            accuracy = float(np.mean(predicted == np.asarray(truth)))
            assert candidate["holdout"]["accuracy"] == pytest.approx(accuracy, abs=1e-6)
            probs = model.predict_proba(test)
            assert np.allclose(probs.sum(axis=1), 1)
            absent = "noise" if target == "human" else "life_event"
            assert np.all(probs[:, model.classes.index(absent)] == 0)
