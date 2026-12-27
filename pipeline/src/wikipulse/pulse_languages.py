"""Wikidata-linked daily traffic and complete UTC revision counts for Pulse."""

import hashlib
import logging
import os
from collections.abc import Mapping
from datetime import date, timedelta
from itertools import batched
from pathlib import Path
from statistics import median
from typing import Any
from urllib.parse import quote, urlencode

import pandas as pd
from pydantic import BaseModel, Field, ValidationError

from wikipulse.client import ApiError, WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.filters import normalize_title
from wikipulse.models import ArticleResponse
from wikipulse.signals import revision_counts

logger = logging.getLogger(__name__)
_LANGUAGES = ("hi", "ja", "fr", "es", "de")
_DAY = timedelta(days=1)
_WEEKDAYS = tuple(timedelta(weeks=n) for n in range(1, 5))
_WINDOW = tuple(timedelta(days=n) for n in range(27, -1, -1))


class _Links(BaseModel):
    titles: dict[str, dict[str, str]] = Field(default_factory=dict)


class _Daily(BaseModel):
    views: dict[date, int] = Field(default_factory=dict)
    edits: dict[date, int] = Field(default_factory=dict)


def _load[T: BaseModel](path: Path, model: type[T]) -> T:
    if path.exists():
        try:
            return model.model_validate_json(path.read_bytes())
        except ValidationError:
            logger.warning("Ignoring unreadable language cache %s", path.name)
    return model()


def _save(path: Path, data: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(data.model_dump_json(), encoding="utf-8")
    temporary.replace(path)


def _key(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest() + ".json"


def _daily_path(root: Path, language: str, title: str) -> Path:
    return root / "daily" / _key(f"{language}:{normalize_title(title)}")


def _request(client: WikimediaClient, root: Path, kind: str, url: str) -> dict[str, Any] | None:
    try:
        # Only unresolved observations reach this layer. Avoid pinning partial responses.
        return client.get_json(url, root / kind / _key(url), max_age=timedelta(hours=1))
    except ApiError as exc:
        if exc.status is None or exc.status in (403, 429) or exc.status >= 500:
            raise
        logger.warning("Missing %s response: status %s", kind, exc.status)
    except WikimediaError as exc:
        logger.warning("Missing %s response: %s", kind, exc)
    return None


def _discover(root: Path, client: WikimediaClient | None, titles: list[str]) -> _Links:
    path = root / "sitelinks.json"
    links = _load(path, _Links)
    if client is None:
        return links
    for batch in batched((t for t in titles if t not in links.titles), 32):
        params = urlencode(
            dict(
                action="wbgetentities",
                sites="enwiki",
                titles="|".join(batch),
                props="sitelinks",
                sitefilter="|".join(f"{lang}wiki" for lang in ("en", *_LANGUAGES)),
                format="json",
            )
        )
        payload = _request(client, root, "links", "https://www.wikidata.org/w/api.php?" + params)
        if not payload or "entities" not in payload:
            logger.warning("Wikidata sitelinks unavailable for %s pages", len(batch))
            continue
        for entity in payload["entities"].values():
            sites = entity.get("sitelinks", {})
            if "enwiki" in sites:
                article = normalize_title(sites["enwiki"]["title"])
                if article in batch:
                    links.titles[article] = {
                        lang: sites[f"{lang}wiki"]["title"]
                        for lang in _LANGUAGES
                        if f"{lang}wiki" in sites
                    }
            elif "missing" in entity and entity.get("site") == "enwiki":
                links.titles[normalize_title(entity["title"])] = {}
        _save(path, links)
    return links


def _update_views(
    client: WikimediaClient, root: Path, language: str, title: str, daily: _Daily, cutoff: date
) -> None:
    # Bound work for sparse pages: fill the newest missing contiguous range per pass.
    lower = cutoff - timedelta(days=405)
    end = cutoff
    while end >= lower and end in daily.views:
        end -= _DAY
    if end < lower:
        return
    start = end
    while start > lower and start - _DAY not in daily.views:
        start -= _DAY
    normalized = normalize_title(title)
    article = quote(normalized, safe="")
    url = (
        f"{client.settings.pageviews_base_url.rstrip('/')}/metrics/pageviews/per-article/"
        f"{language}.wikipedia/all-access/user/{article}/daily/{start:%Y%m%d}/{end:%Y%m%d}"
    )
    payload = _request(client, root, "views", url)
    if not payload:
        return
    try:
        items = ArticleResponse.model_validate(payload).items
    except ValidationError:
        logger.warning("Invalid %s pageviews for %s", language, title)
        return
    for item in items:
        if (
            item.project == f"{language}.wikipedia"
            and normalize_title(item.article) == normalized
            and item.agent == "user"
            and item.access == "all-access"
            and item.granularity == "daily"
            and start <= item.date <= end
        ):
            daily.views[item.date] = item.views
    _save(_daily_path(root, language, title), daily)


def _edits(
    client: WikimediaClient, root: Path, language: str, title: str, cutoff: date
) -> int | None:
    params = urlencode(
        dict(
            action="query",
            prop="revisions",
            titles=normalize_title(title),
            rvprop="timestamp",
            rvlimit=500,
            rvstart=f"{cutoff}T23:59:59Z",
            rvend=f"{cutoff}T00:00:00Z",
            format="json",
            formatversion=2,
        )
    )
    url = f"https://{language}.wikipedia.org/w/api.php?{params}"
    payload = _request(client, root, "revisions", url)
    if not payload or not payload.get("batchcomplete"):
        return None
    counts = revision_counts(payload)
    if counts is None:
        return None
    revisions = payload["query"]["pages"][0].get("revisions", [])
    if not all(r.get("timestamp", "").startswith(f"{cutoff}T") for r in revisions):
        return None
    return counts[0]


def first_rise(counts: Mapping[date, int], cutoff: date) -> str | None:
    """First visible 3x rise over prior matching weekdays, with a 50-view noise floor."""
    for offset in _WINDOW:
        day = cutoff - offset
        value = counts.get(day)
        if value is None or value < 50:
            continue
        past = [counts[day - lag] for lag in _WEEKDAYS if day - lag in counts]
        if len(past) >= 3 and value >= 3 * median(past):
            return day.isoformat()
    return None


def collect(
    settings: Settings,
    client: WikimediaClient | None,
    history: pd.DataFrame,
    titles: list[str],
    cutoff: date,
) -> tuple[pd.DataFrame, dict[str, list[dict[str, Any]]]]:
    """Return observed foreign page-days and 28-day edition timelines ending at cutoff."""
    try:
        return _collect(settings, client, history, titles, cutoff)
    except ApiError as exc:
        logger.warning("Stopping language requests after status %s; using cache", exc.status)
        return _collect(settings, None, history, titles, cutoff)


def _collect(
    settings: Settings,
    client: WikimediaClient | None,
    history: pd.DataFrame,
    titles: list[str],
    cutoff: date,
) -> tuple[pd.DataFrame, dict[str, list[dict[str, Any]]]]:
    root = settings.data_dir / "pulse" / "languages"
    links = _discover(root, client, titles)
    english: dict[str, dict[date, int]] = {title: {} for title in titles}
    recent = history.loc[
        history.day.between(cutoff - timedelta(days=55), cutoff) & history.article.isin(titles),
        ["article", "day", "views"],
    ]
    for article, day, views in recent.itertuples(index=False, name=None):
        english[article][day] = int(views)

    rows: list[tuple[str, date, str, int]] = []
    editions: dict[str, list[dict[str, Any]]] = {title: [] for title in titles}
    pending: list[tuple[dict[str, Any], _Daily]] = []
    for article in titles:
        sites = links.titles.get(article, {})
        # Prefer both focus languages, otherwise one available comparison edition.
        choices = [lang for lang in _LANGUAGES if lang in sites]
        selected = [lang for lang in choices if lang in ("hi", "ja")] or choices[:1]
        for language in ("en", *choices):
            title = article.replace("_", " ") if language == "en" else sites[language]
            path = _daily_path(root, language, title)
            daily = _load(path, _Daily)
            if language == "en":
                counts = english[article]
            else:
                if client is not None and language in selected:
                    _update_views(client, root, language, title, daily, cutoff)
                counts = daily.views
                rows.extend((article, d, language, v) for d, v in counts.items() if d <= cutoff)
            series = [counts.get(cutoff - offset) for offset in _WINDOW]
            if not any(value is not None for value in series):
                continue
            edition = {
                "language": language,
                "title": title,
                "url": f"https://{language}.wikipedia.org/wiki/{quote(normalize_title(title), '')}",
                "series": series,
                "firstRise": first_rise(counts, cutoff),
                "edits": daily.edits.get(cutoff),
            }
            editions[article].append(edition)
            if client is not None and series[-1] is not None:
                pending.append((edition, daily))

    if client is not None:
        # Check the same bounded set on reruns. Never infer inactivity from an absent count.
        pending.sort(key=lambda pair: pair[0]["firstRise"] is None)
        for edition, daily in pending[:32]:
            if cutoff in daily.edits:
                continue
            lang = str(edition["language"])
            page_title = str(edition["title"])
            edits = _edits(client, root, lang, page_title, cutoff)
            if edits is not None:
                edition["edits"] = daily.edits[cutoff] = edits
                _save(_daily_path(root, lang, page_title), daily)
    return pd.DataFrame(rows, columns=["article", "day", "language", "views"]), editions
