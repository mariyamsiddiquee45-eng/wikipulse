"""Issue one real UTC watchlist per day, or replay the same recipe on a frozen sample."""

import argparse
import hashlib
import json
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

import duckdb
import pandas as pd
from jsonschema import Draft202012Validator, FormatChecker

from wikipulse import (
    league,
    pulse_context,
    pulse_inputs,
    pulse_languages,
    pulse_model,
    pulse_signals,
)
from wikipulse.client import NotFoundError, WikimediaClient
from wikipulse.config import Settings
from wikipulse.export import SCHEMA_DIR
from wikipulse.storage import atomic_file

logger = logging.getLogger(__name__)
Document = dict[str, Any]
Mode = Literal["issued", "replay"]
DAY = timedelta(days=1)


def _write(path: Path, content: Document | list[Document], *, freeze: bool = False) -> str:
    payload = json.dumps(
        content, separators=(",", ":"), allow_nan=False, ensure_ascii=False
    ).encode()
    _store(path, payload, freeze=freeze)
    return hashlib.sha256(payload).hexdigest()


def _store(path: Path, payload: bytes, *, freeze: bool) -> None:
    path.parent.mkdir(exist_ok=True, parents=True)
    with atomic_file(path, freeze=freeze) as stream:
        stream.write(payload)


def _schema() -> Draft202012Validator:
    return Draft202012Validator(
        json.loads((SCHEMA_DIR / "pulse.schema.json").read_text()), format_checker=FormatChecker()
    )


def _snapshot(
    settings: Settings,
    client: WikimediaClient | None,
    db: duckdb.DuckDBPyConnection,
    titles: list[str],
    cutoff: date,
    mode: Mode,
    roster_since: date,
) -> Document:
    history = pulse_inputs.histories(db, titles, cutoff)
    available = set(history.loc[history.day == cutoff, "article"])
    if len(available) < 0.8 * len(titles):
        raise ValueError(f"Incomplete {cutoff}: only {len(available)} of {len(titles)} counts")
    extra = pulse_inputs.archive_context(settings, cutoff, titles)
    visible = titles + extra.article.unique().tolist()
    stories = history if extra.empty else pd.concat([history, extra], ignore_index=True)
    foreign, editions = pulse_languages.collect(settings, client, stories, visible, cutoff)
    signals_by_day = pulse_signals.history(
        settings.data_dir / "pulse/signals", cutoff, pulse_inputs.LOOKBACK
    )
    result = pulse_model.predict(
        history, titles, cutoff, foreign, roster_since=roster_since, signals=signals_by_day
    )
    contest = league.freeze(settings, history, cutoff, result["pages"]) if mode == "issued" else {}
    context = pulse_context.explain(settings, client, stories, visible, cutoff, editions)
    timeline = pd.date_range(cutoff - 364 * DAY, cutoff).date
    daily = stories.pivot(index="day", columns="article", values="views").reindex(timeline)
    pages: list[Document] = []
    for name in visible:
        if name not in daily.columns:
            continue
        series = daily[name]
        if not bool(series.notna().any()):
            continue
        forecast = result["pages"].get(name)
        if forecast:
            for point in forecast["outlook"]:
                point["actual"] = None
        signals = context.get(name, {})
        pages.append(
            {
                "article": name,
                "title": name.replace("_", " "),
                "slug": None,
                "history": [None if pd.isna(v) else int(cast(int, v)) for v in cast(Any, series)],
                "forecast": forecast,
                "editions": editions.get(name, []),
                "sources": signals.get("sources", []),
                "related": signals.get("related", []),
            }
        )
    issue = cutoff + DAY
    now = datetime.now(UTC)
    if mode == "issued" and now.date() != issue:
        raise ValueError("UTC day changed during collection. Retry for the new date.")
    if not any(p["forecast"] for p in pages):
        raise ValueError("No count forecasts available")
    return {
        "id": f"{mode}-{issue}",
        "mode": mode,
        "issue": issue.isoformat(),
        "issuedAt": now.isoformat(timespec="seconds") if mode == "issued" else None,
        "cutoff": cutoff.isoformat(),
        "target": (issue + DAY).isoformat(),
        **(contest or {"model": "sha256:" + league.recipe()}),
        "metrics": result["metrics"],
        "pages": pages,
    }


def _actuals(
    db: duckdb.DuckDBPyConnection, issue: date, through: date
) -> dict[tuple[str, int], int]:
    return {
        (name, days): views
        for name, days, views in db.execute(
            "SELECT article,day-?::DATE,views FROM counts WHERE day IN (?,?,?) AND day<=?",
            [issue, issue + DAY, issue + 3 * DAY, issue + 7 * DAY, through],
        ).fetchall()
    }


def _picked(forecast: Document) -> bool:
    # Old, immutable issues used a fixed top ten.
    return bool(forecast.get("picked", forecast["rank"] is not None and forecast["rank"] <= 10))


def _advance_scores(snapshot: Document) -> Document | None:
    """Pool paired errors only for forecasts frozen before the actual target day."""
    if snapshot["mode"] != "issued" or not snapshot.get("issuedAt"):
        return None
    stamp = datetime.fromisoformat(snapshot["issuedAt"])
    if stamp.tzinfo is None:
        return None
    issued = stamp.astimezone(UTC).date()
    if (
        issued.isoformat() != snapshot["issue"]
        or snapshot["cutoff"] != str(issued - DAY)
        or snapshot["target"] != str(issued + DAY)
    ):
        return None
    horizons = {
        n: {"days": n, "rows": 0, "error": 0, "copyError": 0, "covered": 0} for n in (1, 3, 7)
    }
    growers = []
    quota = 0
    for page in snapshot["pages"]:
        forecast = page["forecast"]
        if not forecast:
            continue
        last = page["history"][-1]
        for point in forecast["outlook"]:
            actual = point["actual"]
            if forecast["rank"] is not None and point["days"] == 1:
                growth = forecast["growth"]
                # Legacy issues used a fixed ten slots for both rankings.
                quota = quota + int(forecast["picked"]) if "picked" in forecast else 10
                hit = None if actual is None else actual >= forecast["threshold"]
                growers.append((-(growth if growth is not None else -1), page["article"], hit))
            if actual is None or last is None:
                continue
            totals = horizons[point["days"]]
            totals["rows"] += 1
            totals["error"] += abs(point["expected"] - actual)
            totals["copyError"] += abs(last - actual)
            totals["covered"] += point["lower"] <= actual <= point["upper"]
    # Select the comparator before dropping unknown outcomes. Never promote pick 11.
    fast = [hit for _, _, hit in sorted(growers)[:quota] if hit is not None]
    return {"horizons": list(horizons.values()), "fastHits": sum(fast), "fastChecked": len(fast)}


def score(snapshot: Document, actuals: dict[tuple[str, int], int]) -> Document:
    """Join observations to an in-memory copy; unresolved picks never count as misses."""
    keys = ("id", "mode", "issue", "cutoff", "target")
    summary = {key: snapshot[key] for key in keys}
    hits = checked = picks = pool = missed = unresolved = 0
    missing = 0
    for page in snapshot["pages"]:
        forecast = page["forecast"]
        if not forecast:
            continue
        rank = forecast["rank"]
        for point in forecast["outlook"]:
            value = actuals.get((page["article"], point["days"]))
            point["actual"] = value
            missing += value is None
            if point["days"] != 1 or rank is None:
                continue
            pool += 1
            picked = _picked(forecast)
            picks += picked
            if value is None:
                unresolved += 1
            elif picked:
                checked += 1
                hits += value >= forecast["threshold"]
            elif value >= forecast["threshold"]:
                missed += 1
    summary.update(
        picks=picks,
        checked=checked,
        pool=pool,
        hits=hits if checked else None,
        missed=missed,
        unresolved=unresolved,
        missing=missing,
        advance=_advance_scores(snapshot),
    )
    return summary


def _settled(base: Path) -> dict[str, Document]:
    """Re-use fully resolved issues rather than scanning years of historical counts."""
    index = base / "public/index.json"
    if not index.exists():
        return {}
    return {
        item["id"]: item
        for item in json.loads(index.read_text())
        if item["missing"] == 0
        and "advance" in item
        and (item["mode"] == "replay" or "originalSha256" in item)
        and (index.parent / f"{item['id']}.json").exists()
    }


def _due(db: duckdb.DuckDBPyConnection, base: Path, through: date) -> dict[str, date]:
    pending: dict[str, date] = {}
    settled = _settled(base)
    for path in (base / "ledger").glob("issued-*.json"):
        issue = date.fromisoformat(path.stem.removeprefix("issued-"))
        if issue >= through or path.stem in settled:
            continue
        actuals = _actuals(db, issue, through)
        for page in json.loads(path.read_text())["pages"]:
            if not page["forecast"]:
                continue
            name = page["article"]
            for days in (1, 3, 7):
                target = issue + days * DAY
                if target <= through and (name, days) not in actuals:
                    pending[name] = min(target, pending.get(name, target))
    return pending


def _verify_record(base: Path) -> dict[str, str]:
    """Reject removed or altered issues, even if the scored projection is already complete."""
    public = base / "public"
    archive = public / "original"
    index = public / "index.json"
    published = {
        item["id"]: item.get("originalSha256")
        for item in (json.loads(index.read_text()) if index.exists() else [])
        if item["mode"] == "issued"
    }
    paths = {p.stem: p for p in (base / "ledger").glob("issued-*.json")}
    missing = (published.keys() | {p.stem for p in archive.glob("*.json")}) - paths.keys()
    if missing:
        raise ValueError(f"Missing frozen issues: {sorted(missing)}")
    digests = {}
    for name, path in paths.items():
        original = archive / path.name
        payload = path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if published.get(name) not in (None, digest):
            raise ValueError(f"Changed frozen issue: {name}")
        if original.exists():
            if original.is_symlink() or original.read_bytes() != payload:
                raise ValueError(f"Changed original: {name}")
        elif published.get(name) is not None:
            raise ValueError(f"Missing published original: {name}")
        else:
            snapshot = json.loads(payload)
            if (
                snapshot["id"] != name
                or snapshot["mode"] != "issued"
                or any(
                    point["actual"] is not None
                    for page in snapshot["pages"]
                    if page["forecast"]
                    for point in page["forecast"]["outlook"]
                )
            ):
                raise ValueError(f"Invalid frozen issue: {name}")
            _store(original, payload, freeze=True)
        digests[name] = digest
    return digests


def publish(db: duckdb.DuckDBPyConnection, base: Path, through: date) -> list[Document]:
    """Publish scored projections alongside the original, byte-identical issued files."""
    originals = _verify_record(base)
    summaries = []
    settled = _settled(base)
    public = base / "public"
    for path in (base / "ledger").glob("*.json"):
        if path.stem in settled:
            summaries.append(settled[path.stem])
            continue
        snapshot = json.loads(path.read_text())
        if snapshot["id"] != path.stem:
            raise ValueError(f"Mismatched issue ID: {path.name}")
        issue = date.fromisoformat(snapshot["issue"])
        summary = score(snapshot, _actuals(db, issue, through))
        if path.stem in originals:
            summary.update(
                originalSha256=originals[path.stem],
                issuedAt=snapshot.get("issuedAt"),
                model=snapshot.get("model"),
                recipe=snapshot.get("recipe"),
                strategy=snapshot.get("strategy"),
            )
        # The ledger was validated before freezing. Only observed integer counts change.
        summary["sha256"] = _write(public / path.name, snapshot)
        summaries.append(summary)
    summaries.sort(key=lambda r: (r["issue"], r["mode"] == "issued"), reverse=True)
    _write(public / "index.json", summaries)
    return summaries


def run(
    settings: Settings,
    *,
    replay: date | None = None,
    score_only: bool = False,
    expected_cutoff: date | None = None,
) -> None:
    """Never take a caller-supplied date for a real issue."""
    base = settings.data_dir / "pulse"
    today = datetime.now(UTC).date()
    cutoff = replay if replay is not None else today - DAY
    if expected_cutoff is not None and cutoff != expected_cutoff:
        raise ValueError("UTC day changed before issuing. Retry for the new date.")
    if cutoff >= today:
        raise ValueError("Cannot use an incomplete UTC day")
    mode: Mode = "replay" if replay else "issued"
    path = base / "ledger" / f"{mode}-{cutoff + DAY}.json"
    if not replay and not score_only and not path.exists():
        # Fail before collection, not after placing a new issue over a lost one.
        index = base / "public/index.json"
        if (base / "public/original" / path.name).exists() or (
            index.exists() and any(r["id"] == path.stem for r in json.loads(index.read_text()))
        ):
            raise ValueError(f"Missing frozen issue: {path.name}")
    with pulse_inputs.open_counts(settings) as db:
        if not score_only and not path.exists():
            if replay:
                client = None
                titles, selected = pulse_inputs.replay_titles(settings, cutoff)
            else:
                client = WikimediaClient(settings)
                selected = cutoff
                titles = pulse_inputs.watchlist(settings, client, cutoff)
                pulse_inputs.refresh(db, client, titles, cutoff, _due(db, base, cutoff))
            snapshot = _snapshot(settings, client, db, titles, cutoff, mode, selected)
            _schema().validate(snapshot)
            _write(path, snapshot, freeze=True)
        elif not replay:
            pending = _due(db, base, today - DAY)
            if pending:
                pulse_inputs.refresh(db, WikimediaClient(settings), [], today - DAY, pending)
        summaries = publish(db, base, today - DAY)
        if not replay:
            league.evaluate(base, summaries, today)
    logger.info("Published %d watchlists; latest: %s", len(summaries), summaries[:1])


def collect(settings: Settings) -> None:
    """Keep scoring after a delayed ranking; never issue for an earlier UTC day."""
    try:
        run(settings)
    except (NotFoundError, pulse_inputs.InvalidRanking) as exc:
        logger.warning("Waiting for yesterday's ranking; scoring earlier forecasts only: %s", exc)
        run(settings, score_only=True)


def main() -> None:
    """Create a historical replay, issue before tomorrow starts, or update outstanding results."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("issue")
    commands.add_parser("collect")
    commands.add_parser("score")
    commands.add_parser("replay").add_argument("--cutoff", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    if args.command == "collect":
        collect(settings)
    else:
        run(settings, replay=getattr(args, "cutoff", None), score_only=args.command == "score")


if __name__ == "__main__":
    main()
