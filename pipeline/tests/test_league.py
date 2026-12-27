import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from wikipulse import league, pulse, shadow_models
from wikipulse.config import Settings

START = date(2025, 2, 1)
TODAY = START + timedelta(days=100)
type Doc = dict[str, Any]


def _row(
    root: Path, n: int, key: str, *, bad: bool = False, loss: bool = False, sparse: bool = False
) -> Doc:
    day = START + timedelta(days=n)
    pages = []
    for i in range(10):
        contenders = {"WikiPulse": [120] * 3}
        if not sparse or i < 7:
            contenders["New"] = [180 if bad or (loss and not i) else 100] * 3
        pages.append(
            {
                "forecast": {
                    "category": "Sports" if not i else "Music",
                    "contenders": contenders,
                    "outlook": [{"days": d, "actual": 100} for d in (1, 3, 7)],
                }
            }
        )
    entry = {
        "id": f"issued-{day}",
        "issue": str(day),
        "mode": "issued",
        "recipe": key,
        "advance": {"horizons": [{"days": d, "rows": 10} for d in (1, 3, 7)]},
    }
    digest = pulse._write(root / "public" / f"issued-{day}.json", {**entry, "pages": pages})
    return {**entry, "sha256": digest}


def test_qualified_issue_days_only_and_automatic_rollback(tmp_path: Path) -> None:
    key = league.recipe()
    rows = [_row(tmp_path, i, key) for i in range(59)]
    delayed = _row(tmp_path, 59, key)
    late = _row(tmp_path, 96, key)
    incomplete = {
        **delayed,
        "advance": {"horizons": [{"days": d, "rows": int(d != 7)} for d in (1, 3, 7)]},
    }
    invalid = [
        late,
        incomplete,
        {**delayed, "mode": "replay"},
        {**delayed, "advance": None},
        {**delayed, "recipe": "different"},
        rows[0],
    ]
    report = league.evaluate(tmp_path, rows + invalid, TODAY)
    assert (report["mature"], report["active"]) == (59, "WikiPulse")
    rows.append(delayed)
    report = league.evaluate(tmp_path, rows, TODAY)
    assert report["active"] == "New"
    assert report["models"]["New"]["groups"]["day +3"] == {"rows": 600, "mae": 0, "baseMae": 20}
    assert league.evaluate(tmp_path, rows, TODAY) == report
    rows.extend(_row(tmp_path, i, key, bad=True) for i in range(60, 67))
    result = league.evaluate(tmp_path, rows, TODAY + timedelta(days=1))
    assert result["active"] == "WikiPulse"
    assert [e["reason"] for e in result["changes"]] == ["promote", "rollback"]
    with pytest.raises(ValueError, match="Changed scored"):
        league.evaluate(tmp_path, [{**rows[0], "sha256": "0" * 64}], TODAY)


@pytest.mark.parametrize("flag", ["loss", "sparse"])
def test_no_cherry_picking_or_sacrificing_a_topic(tmp_path: Path, flag: str) -> None:
    key = league.recipe()
    entries = [_row(tmp_path, i, key, **{flag: True}) for i in range(60)]
    result = league.evaluate(tmp_path, entries, TODAY)
    scores = result["models"]["New"]
    assert result["active"] == "WikiPulse"
    assert scores["groups"]["all"]["mae"] < scores["groups"]["all"]["baseMae"]
    assert not scores["qualified"]
    if flag == "loss":
        assert scores["groups"]["category: Sports"]["mae"] == 80
    else:
        assert scores["supported"] == 0
        assert scores["groups"]["all"]["mae"] == 6


@pytest.mark.parametrize("damaged", [b"{", b"null", b'{"recipe":"x","active":"New","changes":1}'])
def test_damaged_policy_and_model_overflow_leave_real_issue_on_baseline(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    damaged: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = settings.data_dir / "pulse"
    root.mkdir(parents=True)
    (root / "selection.json").write_bytes(damaged)

    def broken_model(*args: Any, **kwargs: Any) -> None:
        raise FloatingPointError("private model input")

    monkeypatch.setattr(shadow_models, "forecast", broken_model)
    pages: Doc = {"Page": {"outlook": [{"expected": n} for n in (23, 41, 50)]}}
    plan = league.freeze(settings, pd.DataFrame(), START, pages)
    assert plan["strategy"] == "WikiPulse"
    assert pages["Page"]["contenders"] == {"WikiPulse": [23, 41, 50]}
    assert "private model input" not in caplog.text
    assert "FloatingPointError" in caplog.text
    assert league.evaluate(root, [], TODAY)["active"] == "WikiPulse"
    assert json.loads((root / "selection.json").read_bytes())["recipe"] == league.recipe()


def test_selected_model_only_changes_new_centers(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = settings.data_dir / "pulse"
    pulse._write(root / "selection.json", {"recipe": league.recipe(), "active": "New"})

    def estimate(*args: Any, **kwargs: Any) -> Doc:
        return {"New": {"A": [2, 12, 20]}}

    monkeypatch.setattr(shadow_models, "forecast", estimate)
    pages: Doc = {
        name: {
            "picked": False,
            "outlook": [{"lower": 7, "upper": 13, "expected": 10} for _ in range(3)],
        }
        for name in ["A", "B"]
    }
    result = league.freeze(settings, pd.DataFrame(), START, pages)
    assert result["strategy"] == "New"
    assert [o["expected"] for o in pages["A"]["outlook"]] == [2, 12, 20]
    assert pages["A"]["contenders"]["WikiPulse"] == [10] * 3
    assert not pages["A"]["picked"]
    assert pages["A"]["outlook"][2]["upper"] == 20
    assert pages["B"]["outlook"][0]["expected"] == 10
    monkeypatch.setattr(league, "recipe", lambda: "changed")
    policy = league.evaluate(root, [], TODAY)
    assert policy["active"] == "WikiPulse"
    assert policy["changes"][0]["reason"] == "recipe changed"
    assert json.loads((root / "selection.json").read_bytes())["active"] == "WikiPulse"
