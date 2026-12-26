from datetime import date, datetime
from pathlib import Path

import pytest

from wikipulse import db
from wikipulse.config import Settings
from wikipulse.label_site import Review, ReviewConflict
from wikipulse.labels import LabelRow, append_label, load_labels


@pytest.fixture
def review(tmp_path: Path) -> Review:
    settings = Settings(data_dir=tmp_path)
    path = tmp_path / "labels.csv"
    day = date(2025, 1, 9)
    with db.connect(settings) as connection:
        for spike_id in ["a", "b", "c"]:
            connection.execute(
                """
                INSERT INTO spikes (spike_id, article, day, views, baseline, score, spike_type,
                                    features, created_at)
                VALUES (?, ?, ?, 4000, 200, 5, 'Flash', '{}', now())
                """,
                [spike_id, f"Article_{spike_id}", day],
            )
            connection.execute(
                "INSERT INTO article_daily VALUES ('2025-01-07', ?, 250, now())",
                [f"Article_{spike_id}"],
            )
    append_label(path, LabelRow("a", "Article_a", day, "event", "prior", datetime(2025, 1, 10)))
    return Review(settings.db_path, path, "new")


def test_save_resume_and_undo_preserve_previous_labels(review: Review) -> None:
    original = review.path.read_bytes()
    state = review.state()
    item = state["item"]
    assert state["remaining"] == 2
    assert item["id"] != "a"
    assert item["history"] == {"2025-01-07": 250}
    review.decide(state["revision"], "recurring", "Annual, confirmed")
    row = load_labels(review.path)[item["id"]]
    assert (row.label, row.labeler, row.note) == ("recurring", "new", "Annual, confirmed")
    assert row.article == item["article"].replace(" ", "_")
    restarted = Review(review.db_path, review.path, "new").state()
    assert restarted["remaining"] == 1
    assert restarted["item"]["id"] != item["id"]
    with pytest.raises(ReviewConflict):
        review.decide(state["revision"], "noise")
    review.decide(review.revision, "undo")
    assert review.path.read_bytes() == original
    assert review.state()["item"] == item
    assert review.note == row.note


def test_skip_revisit_and_finish(review: Review) -> None:
    first = review.state()["item"]
    review.decide(review.revision, "skip")
    review.decide(review.revision, "event")
    assert review.state()["item"] is None
    assert first["id"] not in load_labels(review.path)
    review.decide(review.revision, "revisit")
    assert review.state()["item"] == first
    review.decide(review.revision, "noise")
    assert load_labels(review.path)[first["id"]].label == "noise"
    assert review.state()["remaining"] == 0


def test_undo_refuses_external_changes(review: Review) -> None:
    review.decide(review.revision, "event")
    with review.path.open("a") as handle:
        handle.write("\n")
    before = review.path.read_bytes()
    with pytest.raises(ReviewConflict):
        review.decide(review.revision, "undo")
    assert review.path.read_bytes() == before
