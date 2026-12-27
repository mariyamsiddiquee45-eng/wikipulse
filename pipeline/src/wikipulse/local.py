"""Local training using archived data only. Never publish research labels or model files."""

import hashlib
import json
from pathlib import Path
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit

from wikipulse import db
from wikipulse.classifier import train_classifier
from wikipulse.config import Settings
from wikipulse.events import cluster_range
from wikipulse.export import export_all
from wikipulse.replay import replay
from wikipulse.research_classifier import fit_research


def _classification(info: dict[str, Any], target: str) -> dict[str, Any]:
    test = info["holdout"]
    output = test["metrics"]
    return {
        "target": target,
        "model": info["model"],
        "train": test["train_rows"],
        "test": test["test_rows"],
        "start": test["test_start"],
        "end": test["test_end"],
        "accuracy": output["accuracy"],
        "majority": test["majority"]["accuracy"],
        "macro_f1": output["macro_f1"],
        "majority_f1": test["majority"]["macro_f1"],
        "classes": [
            {"name": name, **{k: values[k] for k in ("precision", "recall", "f1", "support")}}
            for name, values in output["per_class"].items()
        ],
    }


def _context(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    result = {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["confidence"] != "Closer match" or not row["source"]:
                continue
            url = row["source"]["url"]
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username:
                continue
            result[row["article"], row["day"]] = {
                "url": url,
                "reason": row["why"],
                "trigger": row["triggerTitle"],
                "pattern": row["patternTitle"],
            }
    return result


def train_local(settings: Settings, labels: Path | None, proposals: Path) -> dict[str, Any]:
    """Train independent targets, refresh groups and atomically export a local analysis."""
    started = perf_counter()
    if not settings.db_path.exists():
        raise ValueError("No local archive. Ingest and detect spikes first.")
    with db.connect(settings) as connection:
        connection.execute("SET threads=4")
        span = connection.execute("SELECT min(day), max(day) FROM processed_days").fetchone()
        if not span or not span[0] or (span[1] - span[0]).days < 41:
            raise ValueError("Local training needs at least 42 days of processed archive.")
        start, end = span
        timeline = connection.execute("""
            SELECT d.day, count(s.spike_id) FROM processed_days d
            LEFT JOIN spikes s USING(day) GROUP BY d.day ORDER BY d.day
        """).fetchall()
        events = cluster_range(connection, start, end)
        grouped = connection.execute("""
            SELECT event_id,label,day,json_array_length(members) AS n
            FROM events WHERE day IN (SELECT day FROM processed_days)
            AND json_array_length(members)>1 ORDER BY n DESC,day DESC,event_id
        """).fetchall()
        settings.models_dir.mkdir(parents=True, exist_ok=True)
        settings.reports_dir.mkdir(parents=True, exist_ok=True)
        classifiers = []
        sources = {}
        if labels is not None:
            train_classifier(connection, settings, labels, ("logistic", "lightgbm"), 4)
            metadata = json.loads((settings.models_dir / "classifier.json").read_text())
            classifiers.append(_classification(metadata, "Human labels"))
            sources["human"] = hashlib.sha256(labels.read_bytes()).hexdigest()
        evidence = {}
        if proposals.is_file():
            weak = fit_research(connection, proposals, settings.models_dir)
            classifiers.append(_classification(weak, "AI research triggers"))
            sources["proposals"] = str(weak["source_sha256"])
            evidence = _context(proposals)
        result = replay(connection, settings, start, end, settings.models_dir)
        result.report.update(
            {
                "schema_version": 1,
                "classifiers": classifiers,
                "timeline": [{"day": d.isoformat(), "count": count} for d, count in timeline],
                "events": len(events),
                "grouped": len(grouped),
                "stories": [
                    {"id": i, "label": label, "day": d.isoformat(), "size": n}
                    for i, label, d, n in grouped[:8]
                ],
            }
        )
        trained = perf_counter()
        export = export_all(settings, connection, analysis=result, evidence=evidence)
        elapsed = perf_counter() - started
        summary = {
            "inputs": sources,
            "first_day": start.isoformat(),
            "last_day": end.isoformat(),
            "training_and_grouping_seconds": round(trained - started, 3),
            "elapsed_seconds": round(elapsed, 3),
            "export_files": export.files,
            "forecast_pages": len(result.points),
            "events": len(events),
            "grouped": len(grouped),
            "report": result.report,
        }
        (settings.reports_dir / "local.json").write_text(
            json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return summary
