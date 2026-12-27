"""Separate title classification from retrospective headline tagging and review triage."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from itertools import batched, zip_longest
from pathlib import Path
from typing import Any

import duckdb
import joblib
import numpy as np
import pandas as pd
import requests
from numpy.typing import NDArray
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from wikipulse.classifier import classification_metrics, date_holdout
from wikipulse.label_lab import _splits, spike_features, with_activity
from wikipulse.labels import LABELS, load_labels
from wikipulse.research_classifier import _read_proposals
from wikipulse.topics import topic

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
FILES = {
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    "onnx/model.onnx": "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
}
SIGNALS = [
    "peak_ratio",
    "rise_days",
    "yesterday_ratio",
    "week_trend",
    "prior_burst_rate",
    "calendar_title",
    "weekly_gap",
    "spikes_28d",
    "weekday_lift",
    "edits",
    "editors",
    "desktop_share",
    "desktop_change",
    "cross_lift",
]
type Matrix = NDArray[np.float64]
type Record = dict[str, Any]


def _files(cache: Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        target = cache / Path(name).name
        temp = target.with_suffix(".part")
        source = target
        if not target.exists():
            url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}"
            with requests.get(url, stream=True, timeout=(10, 120)) as res, temp.open("wb") as f:
                res.raise_for_status()
                for chunk in res.iter_content(1024 * 1024):
                    f.write(chunk)
            source = temp
        with source.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError(f"Unexpected digest for {name}")
        if source == temp:
            temp.replace(target)


def _encode(cache: Path, texts: list[str]) -> dict[str, Matrix]:
    import onnxruntime as ort
    from tokenizers import Tokenizer

    _files(cache)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    model = ort.InferenceSession(
        str(cache / "model.onnx"), options, providers=["CPUExecutionProvider"]
    )
    tokenizer = Tokenizer.from_file(str(cache / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding()
    result: dict[str, Matrix] = {}
    for group in batched(sorted(set(texts), key=lambda s: (len(s), s)), 48):
        tokens = tokenizer.encode_batch(list(group))
        ids = np.asarray([x.ids for x in tokens], dtype=np.int64)
        mask = np.asarray([x.attention_mask for x in tokens], dtype=np.int64)
        hidden = model.run(
            None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        )[0]
        pooled = np.einsum("ijk,ij->ik", hidden, mask)
        pooled /= np.maximum(1e-10, np.linalg.norm(pooled, axis=1, keepdims=True))
        result.update(zip(group, pooled, strict=True))
    return result


def _headline_key(s: str) -> str:
    return re.sub(r"[^\w]+", " ", s.casefold()).strip()


def independent(earlier: pd.DataFrame, later: pd.DataFrame) -> pd.DataFrame:
    """Do not award credit for remembering a headline attached to another article."""
    keep = ~later["article"].isin(earlier["article"])
    for key in ("headline_key", "source_url"):
        if key in earlier:
            keep &= ~later[key].isin(earlier[key])
    return later[keep]


def _design(
    train: pd.DataFrame, test: pd.DataFrame, features: Matrix, scale: float
) -> tuple[Matrix, Matrix, StandardScaler | None]:
    x = features[train.index]
    y = features[test.index]
    if not scale:
        return x, y, None

    def signed(frame: pd.DataFrame) -> Matrix:
        raw = frame[SIGNALS].to_numpy(dtype=float, na_value=np.nan)
        return np.asarray(np.sign(raw) * np.log1p(abs(raw)), dtype=np.float64)

    scaler = StandardScaler().fit(signed(train))

    def combine(frame: pd.DataFrame, tokens: Matrix) -> Matrix:
        aux = np.nan_to_num(scaler.transform(signed(frame))).clip(-4, 4)
        return np.column_stack([tokens, scale * aux / np.sqrt(len(SIGNALS))])

    return combine(train, x), combine(test, y), scaler


def _task(
    frame: pd.DataFrame, features: Matrix, classes: list[str], bundle: Path, *, traffic: bool
) -> Record:
    frame = frame.reset_index(drop=True)
    left, right = date_holdout(frame)
    # date_holdout may reset indexes. Keep a stable key into the frozen embeddings.
    train = frame[frame.day <= left.day.max()]
    later = frame[frame.day >= right.day.min()]
    folds = _splits(train)
    trials = []
    for scale in (0.0, 0.35, 1.0) if traffic else (0.0,):
        blocks = []
        for past, validation in folds:
            distinct = independent(past, validation)
            if len(distinct):
                a, b, _ = _design(past, distinct, features, scale)
                blocks.append((a, b, past.label, distinct.label))
        true = pd.concat([v for _, _, _, v in blocks], ignore_index=True)
        for c in (1.0, 10.0, 100.0):
            for weight in (None, "balanced"):
                guesses = []
                for x, y, labels, _ in blocks:
                    model = LogisticRegression(C=c, class_weight=weight, max_iter=1500).fit(
                        x, labels
                    )
                    guesses.append(model.predict(y))
                scores = classification_metrics(true, np.concatenate(guesses), classes)
                trials.append(
                    {
                        "macro_f1": scores["macro_f1"],
                        "c": c,
                        "weight": weight,
                        "signal_scale": scale,
                        "validation_rows": len(true),
                    }
                )
    selected = max(trials, key=lambda t: t["macro_f1"])
    a, b, transform = _design(train, later, features, float(selected["signal_scale"]))
    fitted = LogisticRegression(C=selected["c"], class_weight=selected["weight"], max_iter=1500)
    fitted.fit(a, train.label)
    joblib.dump(
        {
            "estimator": fitted,
            "standardizer": transform,
            "parameters": selected,
            "revision": REVISION,
            "signals": SIGNALS if transform else [],
        },
        bundle,
    )
    predicted = pd.Series(fitted.predict(b), index=later.index)
    unique = independent(train, later)

    def metrics(rows: pd.DataFrame) -> Record:
        return classification_metrics(rows.label, predicted.loc[rows.index].to_numpy(), classes)

    return {
        "validation": trials,
        "selected": selected,
        "train_rows": len(train),
        "train_end": str(train.day.max()),
        "test_start": str(later.day.min()),
        "test_end": str(later.day.max()),
        "holdout": metrics(later),
        "unseen": metrics(unique),
        "bundle": bundle.name,
        "excluded_from_unseen": len(later) - len(unique),
    }


def review(rows: list[Record], limit: int = 100) -> list[Record]:
    """Round-robin candidates for review, never rewrite labels or count them as new truth."""
    groups: dict[str, list[Record]] = defaultdict(list)
    for item in rows:
        if item["human"] is not None:
            continue
        if item["schedule"] in {"annual", "seasonal", "weekly", "multi_year"}:
            reason = "Check schedule against a prior edition"
        elif item["rhythm"] == "continued":
            reason = "Continuation or separate event?"
        elif item["trigger"] is None and item["views"] >= 20 * max(item["baseline"] or 0, 1):
            reason = "Large unexplained change; check for non-news traffic"
        elif item["trigger"]:
            reason = "Verify the proposed source and trigger"
        else:
            reason = "Resolve missing evidence"
        groups[reason].append({**item, "question": reason})
    picks = []
    seen = set()
    for group in groups.values():
        group.sort(key=lambda item: (-item["views"], item["id"]))
    for batch in zip_longest(*groups.values()):
        for row in batch:
            if row and row["article"] not in seen:
                seen.add(row["article"])
                picks.append(row)
                if len(picks) >= limit:
                    return picks
    return picks


def run(root: Path, output: Path) -> None:
    data = root / "data"
    proposals = data / "reports/label-research/ai-proposals.jsonl"
    raw = {x["id"]: x for x in map(json.loads, proposals.read_text().splitlines())}
    weak, _, _ = _read_proposals(proposals)
    labels = load_labels(root / "labels/labels.csv")
    models = data / "models/lab"
    models.mkdir(exist_ok=True, parents=True)
    with duckdb.connect(data / "wikipulse.duckdb", read_only=True) as db:
        all_rows = spike_features(db)
    known = pd.DataFrame(
        [(r.spike_id, r.article, r.date) for r in labels.values()],
        columns=["spike_id", "article", "day"],
    )
    humans = all_rows.merge(known, on=list(known.columns), validate="one_to_one")
    matched = set(humans.spike_id)
    humans = with_activity(humans, data / "lab")
    humans["label"] = [labels[x].label for x in humans.spike_id]
    titles = [s.replace("_", " ") for s in humans.article]
    weak = all_rows.merge(weak, on=["article", "day", "spike_id"], validate="one_to_one")
    sources = [raw[x]["source"] for x in weak.spike_id]
    headlines = [s["title"] for s in sources]
    weak["headline_key"] = [_headline_key(s) for s in headlines]
    weak["source_url"] = [s["url"].split("?")[0] for s in sources]
    vectors = _encode(data / "lab/minilm", titles + headlines)
    report: Record = {
        "model": MODEL,
        "revision": REVISION,
        "files": FILES,
        "protocol": "Frozen MiniLM + logistic regression. Tune on earlier folds, excluding "
        "overlapping articles, headlines and URLs. Human: title and optional end-of-day signals. "
        "Headline: source title only, predicting the provisional tag attached to that source. "
        "Not independent cause verification. These historical dates have been examined before.",
        "human": _task(
            humans,
            np.stack([vectors[t] for t in titles]),
            sorted(LABELS),
            models / "semantic_human.joblib",
            traffic=True,
        ),
        "headlines": _task(
            weak,
            np.stack([vectors[t] for t in headlines]),
            sorted(set(weak.label)),
            models / "semantic_headline.joblib",
            traffic=False,
        ),
    }
    entities = json.loads((data / "lab/entities.json").read_text())
    rows = []
    for item in all_rows.to_dict(orient="records"):
        key = str(item["spike_id"])
        article = str(item["article"])
        proposal = raw.get(key, {})
        src = proposal.get("source") or {}
        evidence = proposal.get("confidence") == "Closer match" and bool(src.get("url"))
        gap = item["days_since_last_spike"]
        rhythm = (
            "no prior recorded" if pd.isna(gap) else "continued" if gap == 1 else "previous rise"
        )
        rows.append(
            {
                "id": key,
                "article": article,
                "day": str(item["day"]),
                "views": int(item["views"]),
                "baseline": float(item["baseline"]) if pd.notna(item["baseline"]) else None,
                "topic": topic(article, entities.get(article, {}).get("description") or ""),
                "human": labels[key].label if key in matched else None,
                "rhythm": rhythm,
                "trigger": proposal.get("trigger") if evidence else None,
                "source": src.get("url"),
                "schedule": proposal.get("pattern") if proposal.get("calendar") else None,
                "calendar": (proposal.get("calendar") or {}).get("url"),
            }
        )
    queue = review(rows)
    report["facets"] = {
        k: dict(Counter(str(row[k]) for row in rows))
        for k in ["topic", "rhythm", "schedule", "human", "trigger"]
    }
    report["queue"] = dict(Counter(r["question"] for r in queue))
    for name, records in [("facets", rows), ("review", queue)]:
        pd.DataFrame(records).to_json(
            output / f"{name}.jsonl", orient="records", lines=True, force_ascii=False
        )
    (output / "semantics.json").write_text(json.dumps(report, allow_nan=False, indent=2) + "\n")
