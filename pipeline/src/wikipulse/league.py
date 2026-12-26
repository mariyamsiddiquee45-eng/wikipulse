"""Only time-stamped, pre-target challengers can earn a change of production model."""

import hashlib
import json
import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import pandas as pd

from wikipulse.config import Settings
from wikipulse.topics import topic

BASE = "WikiPulse"
DAYS = (1, 3, 7)
WINDOW = 90
MIN_ISSUES = 60
logger = logging.getLogger(__name__)
type Document = dict[str, Any]


def recipe() -> str:
    """Version the whole contest, not the daily weights fitted to expanding data."""
    digest = hashlib.sha256()
    for name in (
        "league",
        "pulse_model",
        "pulse_inputs",
        "pulse_signals",
        "pulse_languages",
        "tournament",
        "shadow_models",
        "challengers",
        "benchmark_weights",
        "topics",
    ):
        digest.update(Path(__file__).with_name(name + ".py").read_bytes())
    digest.update(Path(__file__).with_name("subjects.json").read_bytes())
    for package in (
        "lightgbm",
        "neuralforecast",
        "timesfm",
        "chronos-forecasting",
        "xgboost-cpu",
        "torch",
        "catboost",
        "statsmodels",
    ):
        try:
            digest.update(f"{package}:{version(package)}".encode())
        except PackageNotFoundError:
            digest.update(f"{package}:absent".encode())
    return digest.hexdigest()


def _policy(root: Path) -> Document:
    # This is a derived decision, not evidence. Rebuild from verified issues if damaged.
    try:
        state = json.loads((root / "selection.json").read_bytes())
        if not isinstance(state, dict) or not isinstance(state.get("active"), str):
            raise ValueError("Invalid active strategy")
        if not isinstance(state.get("recipe"), str):
            raise ValueError("Missing recipe")
        if "reviewed" in state:
            date.fromisoformat(state["reviewed"])
        changes = state.get("changes", [])
        if not isinstance(changes, list) or any(
            not isinstance(item, dict)
            or any(not isinstance(item.get(k), str) for k in ("date", "from", "to", "reason"))
            for item in changes
        ):
            raise ValueError("Invalid decision history")
    except FileNotFoundError:
        return {}
    except (TypeError, ValueError, RecursionError):
        logger.warning("Damaged model selection; using baseline until re-evaluation")
        return {}
    return state


def _selection(state: Document, key: str) -> str:
    return str(state["active"]) if state.get("recipe") == key else BASE


def freeze(
    settings: Settings, history: pd.DataFrame, cutoff: date, pages: dict[str, Document]
) -> dict[str, str]:
    """Attach simultaneous forecasts and apply only a previously qualified strategy."""
    from wikipulse import shadow_models

    key = recipe()
    selected = _selection(_policy(settings.data_dir / "pulse"), key)
    try:
        estimates = shadow_models.forecast(
            history,
            list(pages),
            cutoff,
            settings.data_dir / "lab/weights",
            heavy=settings.heavy_challengers,
        )
    except (RuntimeError, ImportError, OSError, ValueError, KeyError, ArithmeticError) as exc:
        # Optional challengers never get to take down the daily production issue.
        logger.warning("Challenger round unavailable: %s", type(exc).__name__)
        estimates = {}
    active = (
        selected
        if estimates.get(selected) or (selected == "Blend" and estimates.get("Weekly ETS"))
        else BASE
    )
    for name, page in pages.items():
        center = [point["expected"] for point in page["outlook"]]
        choices = {m: rows[name] for m, rows in estimates.items() if name in rows}
        if "Weekly ETS" in choices:
            choices["Blend"] = [
                round(0.75 * a + 0.25 * b)
                for a, b in zip(center, choices["Weekly ETS"], strict=True)
            ]
        page["contenders"] = {BASE: center, **choices}
        page["category"] = topic(name)
        if active == BASE or active not in choices:
            continue
        for point, value in zip(page["outlook"], choices[active], strict=True):
            # Keep the trained interval and previous center inside the displayed range.
            point.update(
                expected=value, lower=min(point["lower"], value), upper=max(point["upper"], value)
            )
    return {
        "recipe": key,
        "strategy": active,
        "model": "sha256:" + hashlib.sha256(f"{key}:{active}".encode()).hexdigest(),
    }


@dataclass
class _Pair:
    rows: int = 0
    error: int = 0
    baseline: int = 0

    def add(self, error: int, baseline: int) -> None:
        self.rows += 1
        self.error += error
        self.baseline += baseline

    def public(self) -> Document:
        return {
            "rows": self.rows,
            "mae": self.error / self.rows if self.rows else None,
            "baseMae": self.baseline / self.rows if self.rows else None,
        }

    def worse(self, margin: float) -> bool:
        return self.error > self.baseline * (1 + margin)


def _table(issues: list[Document]) -> dict[str, Document]:
    # A missing challenger prediction falls back to the baseline in production.
    # Score that same policy on the entire pool, not just convenient complete pages.
    names = {
        m
        for issue in issues
        for p in issue["pages"]
        if p["forecast"]
        for m in p["forecast"].get("contenders", {})
        if m != BASE
    }
    summary = {}
    for name in sorted(names):
        groups: dict[str, _Pair] = defaultdict(_Pair)
        daily: list[_Pair] = []
        supported = 0
        for issue in issues:
            day = _Pair()
            count = 0
            for p in issue["pages"]:
                f = p["forecast"]
                if not f or BASE not in f.get("contenders", {}):
                    continue
                choices = f["contenders"]
                for j, point in enumerate(f["outlook"]):
                    y = point["actual"]
                    if y is None:
                        continue
                    base = abs(choices[BASE][j] - y)
                    error = abs(choices.get(name, choices[BASE])[j] - y)
                    if name in choices:
                        count += 1
                    day.add(error, base)
                    for group in ("all", f"day +{point['days']}", f"category: {f['category']}"):
                        groups[group].add(error, base)
            if day.rows and count >= 0.8 * day.rows:
                supported += 1
            daily.append(day)
        total = groups["all"]
        recent = daily[-7:]
        regressed = (
            len(recent) == 7
            and sum(d.worse(0.1) for d in recent) >= 5
            and sum(d.error for d in recent) > 1.1 * sum(d.baseline for d in recent)
        )
        losses = any(g.worse(0.05) for key, g in groups.items() if key != "all" and g.rows >= 30)
        wins = sum(d.error < d.baseline for d in daily)
        # A small win on a lucky outlier must not decide the deployment.
        qualified = (
            supported >= MIN_ISSUES
            and total.rows >= 1000
            and total.baseline > 0
            and total.error <= 0.95 * total.baseline
            and wins >= math.ceil(0.6 * len(daily))
            and not losses
            and not regressed
        )
        summary[name] = {
            "supported": supported,
            "wins": wins,
            "qualified": qualified,
            "regressed": regressed,
            "groups": {k: v.public() for k, v in sorted(groups.items())},
        }
    return summary


def evaluate(root: Path, entries: list[Document], today: date) -> Document:
    """Compare only verified receipts after day seven, and write a reversible policy decision."""
    from wikipulse.pulse import _write

    key = recipe()
    path = root / "selection.json"
    state = _policy(root)
    active = _selection(state, key)
    issues = []
    seen: set[str] = set()
    for entry in sorted(entries, key=lambda item: item["issue"], reverse=True):
        if entry["mode"] != "issued" or not entry.get("advance") or entry.get("recipe") != key:
            continue
        day = date.fromisoformat(entry["issue"])
        if day + timedelta(days=7) >= today or entry["issue"] in seen:
            continue
        if entry["id"] != f"issued-{day}":
            raise ValueError("Invalid advance receipt")
        horizons = entry["advance"]["horizons"]
        if {h["days"] for h in horizons if h["rows"] > 0} != set(DAYS):
            continue
        payload = (root / "public" / (entry["id"] + ".json")).read_bytes()
        if hashlib.sha256(payload).hexdigest() != entry["sha256"]:
            raise ValueError("Changed scored forecast")
        issue = json.loads(payload)
        if issue.get("recipe") != key or issue["issue"] != entry["issue"]:
            raise ValueError("Different forecast recipe")
        seen.add(entry["issue"])
        issues.append(issue)
        if len(issues) == WINDOW:
            break
    issues.reverse()
    table = _table(issues)
    current = table.get(active)
    action = "hold"
    if active != BASE and (
        not current or current["regressed"] or current["supported"] < MIN_ISSUES
    ):
        action = "rollback"
        active = BASE
    elif len(issues) >= MIN_ISSUES and (
        not state.get("reviewed") or (today - date.fromisoformat(state["reviewed"])).days >= 7
    ):
        state["reviewed"] = str(today)
        candidates = [
            (entry["groups"]["all"]["mae"], name)
            for name, entry in table.items()
            if entry["qualified"]
        ]
        if candidates:
            error, leader = min(candidates)
            if leader != active and (not current or error < 0.98 * current["groups"]["all"]["mae"]):
                action = "promote"
                active = leader
    if action != "hold" or state.get("active", BASE) != active:
        state.setdefault("changes", []).append(
            {
                "date": str(today),
                "from": state.get("active", BASE),
                "to": active,
                "reason": action if action != "hold" else "recipe changed",
                "recipe": key,
                "issues": len(issues),
            }
        )
        state["reviewed"] = str(today)
    state.update(recipe=key, active=active)
    report = {
        "recipe": key,
        "active": active,
        "mature": len(issues),
        "minimum": MIN_ISSUES,
        "models": table,
        "changes": state.get("changes", []),
    }
    _write(root / "public/league.json", report)
    _write(path, state)
    return report
