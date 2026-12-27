"""Wikidata browsing metadata and contemporaneous cross-language traffic corroboration."""

import json
import logging
from datetime import date, timedelta
from itertools import batched
from typing import Any
from urllib.parse import quote, urlencode

import duckdb
import numpy as np
import pandas as pd

from wikipulse.client import WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.signals import _request


def _lookup(client: WikimediaClient, titles: tuple[str, ...]) -> dict[str, Any]:
    parameters = urlencode(
        dict(
            action="wbgetentities",
            sites="enwiki",
            titles="|".join(titles),
            props="descriptions|sitelinks",
            languages="en",
            sitefilter="enwiki|frwiki|dewiki|eswiki",
            format="json",
        )
    )
    payload = _request(client, "https://www.wikidata.org/w/api.php?" + parameters)
    if "entities" not in payload:
        raise WikimediaError(f"Wikidata lookup failed: {payload.get('error', {}).get('code')}")
    output = {}
    for entry in payload["entities"].values():
        links = entry.get("sitelinks", {})
        if "enwiki" not in links:
            continue
        title = links["enwiki"]["title"].replace(" ", "_")
        output[title] = {
            "id": entry["id"],
            "description": entry.get("descriptions", {}).get("en", {}).get("value"),
            "languages": {k[:2]: v["title"] for k, v in links.items() if k != "enwiki"},
        }
    return output


def _traffic(client: WikimediaClient, article: str, day: date, language: str) -> float | None:
    first = day - timedelta(days=28)
    title = quote(article.replace(" ", "_"), safe="")
    url = (
        f"{client.settings.pageviews_base_url}/metrics/pageviews/per-article/"
        f"{language}.wikipedia/all-access/user/{title}/daily/{first:%Y%m%d}/{day:%Y%m%d}"
    )
    result = _request(client, url)
    counts = {date.fromisoformat(r["timestamp"][:8]): r["views"] for r in result.get("items", [])}
    if day not in counts or len(counts) < 15:
        return None
    value = counts.pop(day)
    return float(np.log1p(value) - np.log1p(np.median(list(counts.values()))))


def collect(settings: Settings) -> None:
    """Collect one other edition per labelled page, without selecting on outcomes."""
    output = settings.data_dir / "lab"
    output.mkdir(exist_ok=True, parents=True)
    client = WikimediaClient(settings)
    with duckdb.connect(str(settings.db_path), read_only=True) as db:
        titles = [
            r[0] for r in db.execute("SELECT DISTINCT article FROM spikes ORDER BY 1").fetchall()
        ]
        examples = db.execute(
            """SELECT s.article,s.day FROM spikes s
            JOIN read_csv_auto(?) l USING(spike_id,article)
            ORDER BY md5(s.article || s.day::varchar)
            """,
            [str(settings.data_dir.parent / "labels" / "labels.csv")],
        ).fetchall()
    entities = {}
    for batch in batched(titles, 32):
        entities.update(_lookup(client, batch))
    (output / "entities.json").write_text(
        json.dumps(entities, ensure_ascii=False), encoding="utf-8"
    )
    logging.info("Found %s Wikidata associations", len(entities))
    records = []
    for title, day in examples:
        links = entities.get(title, {}).get("languages", {})
        for language in ("fr", "es", "de"):
            if language in links:
                lift = _traffic(client, links[language], day, language)
                records.append(
                    {"article": title, "day": day, "language": language, "cross_lift": lift}
                )
                break
    pd.DataFrame(records, columns=["article", "day", "language", "cross_lift"]).to_parquet(
        output / "cross.parquet", index=False
    )
    logging.info("Matched %s dated comparisons", len(records))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    collect(Settings())
