from datetime import timedelta

import duckdb
import pandas as pd

from wikipulse.forward import CUTOFF, cohort
from wikipulse.semantics import independent, review
from wikipulse.signals import revision_counts
from wikipulse.topics import topic


def test_missing_and_incomplete_revisions_are_not_zero_activity() -> None:
    page = {"query": {"pages": [{"pageid": 101}]}}
    assert revision_counts(page) == (0, 0)
    assert revision_counts({"query": {"pages": [{"missing": True}]}}) is None
    assert revision_counts({**page, "continue": {"rvcontinue": "more"}}) is None
    edits = [{"userid": 3}, {"userid": 3}, {"userid": 0}, {"userid": 2}]
    assert revision_counts({"query": {"pages": [{"pageid": 19, "revisions": edits}]}}) == (4, 2)


def test_roster_ignores_new_titles_and_future_events() -> None:
    with duckdb.connect() as db:
        db.execute(
            """CREATE TABLE article_daily AS SELECT 'Earlier' AS article,
                ?::date - i::int AS day, 600 AS views FROM range(70) r(i)""",
            [CUTOFF],
        )
        db.execute("CREATE TABLE spikes(article VARCHAR, day DATE)")
        db.execute("INSERT INTO spikes VALUES ('Earlier', ?)", [CUTOFF + timedelta(days=1)])
        db.execute(
            "INSERT INTO article_daily SELECT 'New', ?::date + i::int, 3000 FROM range(70) r(i)",
            [CUTOFF],
        )
        assert cohort(db) == [("Earlier", "no recorded spike")]


def test_metadata_beats_a_misleading_name() -> None:
    assert topic("Summer_Cup", "British television series") == "Film & TV"
    assert topic("FIFA_World_Cup") == "Sport"
    assert topic("Mary") == "Other"


def test_different_page_does_not_make_syndicated_story_unseen() -> None:
    cols = ["article", "headline_key", "source_url"]
    train = pd.DataFrame([["A", "headline", "url"]], columns=cols)
    test = pd.DataFrame(
        [
            ["B", "headline", "other"],
            ["C", "new", "url"],
            ["A", "other", "other"],
            ["D", "new", "other"],
        ],
        columns=cols,
    )
    assert independent(train, test).article.tolist() == ["D"]


def test_review_balances_cases_and_avoids_relabelling() -> None:
    row = {
        "id": "1",
        "human": None,
        "article": "A",
        "schedule": "annual",
        "views": 2100,
        "rhythm": "continued",
        "trigger": None,
        "baseline": 100,
    }
    candidates = [
        row,
        {**row, "id": "2", "views": 2500},
        {**row, "article": "B", "id": "3"},
        {**row, "article": "C", "id": "4", "schedule": None},
        {**row, "article": "D", "id": "5", "human": "event", "views": 5000},
    ]
    picks = review(candidates, 2)
    assert [item["id"] for item in picks] == ["2", "4"]
    assert "question" not in row
