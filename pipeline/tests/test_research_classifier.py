import json
from datetime import date
from pathlib import Path

import duckdb
import pytest

from wikipulse import db
from wikipulse.classifier import ClassifierError
from wikipulse.research_classifier import fit_research, predict_research


def _archive(connection: duckdb.DuckDBPyConnection, proposals: Path) -> None:
    db.init_schema(connection)
    rows = [
        (1, "Tennis_Championship_A", "sports", "Closer match"),
        (2, "Tennis_Championship_B", "sports", "Closer match"),
        (3, "Film_release_A", "release", "Closer match"),
        (4, "Tennis_Championship_C", "sports", "Closer match"),
        (5, "Tennis_Championship_A", "sports", "Closer match"),
        (5, "Film_release_B", "release", "Closer match"),
        (5, "Film_release_C", "release", "Closer match"),
        (6, "Tennis_Championship_D", "unknown", "Closer match"),
        (7, "Film_release_D", "incident", "Possible match"),
    ]
    with proposals.open("w") as handle:
        for i, (day, article, trigger, confidence) in enumerate(rows):
            when = date(2024, 1, day)
            connection.execute(
                """
                INSERT INTO spikes
                    (spike_id, article, day, views, score, spike_type, features, created_at)
                VALUES (?, ?, ?, 2000, 1, 'Flash', '{}', ?)
                """,
                [str(i), article, when, db.utc_now()],
            )
            proposal = {
                "id": str(i),
                "day": when.isoformat(),
                "article": article,
                "trigger": trigger,
                "confidence": confidence,
                "why": trigger,
                "description": trigger,
                "source": {"title": trigger},
                "next_spike": "2025-01-01",
            }
            handle.write(json.dumps(proposal) + "\n")


def test_only_direct_known_proposals_on_distinct_future_articles(tmp_path: Path) -> None:
    proposals = tmp_path / "proposals.jsonl"
    with duckdb.connect(":memory:") as connection:
        _archive(connection, proposals)
        fit_research(connection, proposals, tmp_path)
        report = json.loads((tmp_path / "research_classifier.json").read_text())
        assert report["classes"] == ["release", "sports"]
        assert report["labels"] == 7
        holdout = report["holdout"]
        assert holdout["train_end"] == "2024-01-04"
        assert holdout["test_start"] == holdout["test_end"] == "2024-01-05"
        assert holdout["excluded_repeat_rows"] == 1
        assert holdout["majority_class"] == "sports"
        assert holdout["majority"]["confusion_matrix"] == [[0, 2], [0, 0]]
        assert holdout["metrics"]["per_class"]["release"]["support"] == 2
        assert holdout["metrics"]["accuracy"] == 1

        future = predict_research(connection, tmp_path, end=date(2024, 1, 6))
        assert [row["day"] for row in future] == ["2024-01-06"]
        assert future[0]["trigger"] == "sports"
        assert connection.execute("SELECT count(predicted_class) FROM spikes").fetchone() == (0,)
        assert not (tmp_path / "classifier.joblib").exists()


def test_research_cannot_use_notes_or_links_as_predictors(tmp_path: Path) -> None:
    proposals = tmp_path / "proposals.jsonl"
    with duckdb.connect(":memory:") as connection:
        _archive(connection, proposals)
        original = fit_research(connection, proposals, tmp_path)
        scores = predict_research(connection, tmp_path)
        stripped = [
            {k: v for k, v in json.loads(row).items() if k not in {"source", "why", "description"}}
            for row in proposals.read_text().splitlines()
        ]
        proposals.write_text("\n".join(map(json.dumps, stripped)))
        changed = fit_research(connection, proposals, tmp_path)
        assert changed["data_hash"] == original["data_hash"]
        assert changed["holdout"] == original["holdout"]
        assert predict_research(connection, tmp_path) == scores


def test_research_rejects_duplicate_proposals(tmp_path: Path) -> None:
    proposals = tmp_path / "proposals.jsonl"
    with duckdb.connect(":memory:") as connection:
        _archive(connection, proposals)
        proposals.write_text(proposals.read_text() * 2)
        with pytest.raises(ClassifierError, match="Duplicate AI proposal"):
            fit_research(connection, proposals, tmp_path)
