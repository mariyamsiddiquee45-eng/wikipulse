"""Find contemporaneous reporting and connected rises, not causes or referrals."""

import hashlib
import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from itertools import combinations
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, cast
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import requests
from sklearn.feature_extraction.text import TfidfVectorizer

from wikipulse import __version__
from wikipulse.client import NotFoundError, WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.pulse_languages import first_rise

logger = logging.getLogger(__name__)
type Record = dict[str, Any]
_FEEDS = {
    "bbc": "https://feeds.bbci.co.uk/news/rss.xml",
    "bbc-sport": "https://feeds.bbci.co.uk/sport/rss.xml",
    "guardian": "https://www.theguardian.com/sitemaps/news.xml",
    "guardian-us": "https://www.theguardian.com/us/rss",
    "nyt": "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml",
    "nyt-obits": "https://rss.nytimes.com/services/xml/rss/nyt/Obituaries.xml",
    "espn": "https://www.espn.com/espn/rss/news",
    "espn-mma": "https://www.espn.com/espn/rss/mma/news",
    "variety": "https://variety.com/feed/",
}
# Search archives also contain social posts, staging hosts and scraped aggregators.
_PUBLISHERS = frozenset(
    {
        "abc.net.au",
        "abcnews.com",
        "abcnews.go.com",
        "apnews.com",
        "bbc.com",
        "bbc.co.uk",
        "billboard.com",
        "cbsnews.com",
        "cnn.com",
        "deadline.com",
        "elpasotimes.com",
        "espn.com",
        "ew.com",
        "globalnews.ca",
        "hollywoodreporter.com",
        "independent.co.uk",
        "indianexpress.com",
        "indiatoday.in",
        "itv.com",
        "kctv5.com",
        "latimes.com",
        "meduza.io",
        "nba.com",
        "ndtv.com",
        "ndtvprofit.com",
        "netflix.com",
        "nfl.com",
        "nhl.com",
        "npr.org",
        "nytimes.com",
        "people.com",
        "reuters.com",
        "rollingstone.com",
        "skysports.com",
        "sports.yahoo.com",
        "techcrunch.com",
        "theguardian.com",
        "the-independent.com",
        "theweek.in",
        "time.com",
        "timesofindia.indiatimes.com",
        "tvinsider.com",
        "uefa.com",
        "ufc.com",
        "usatoday.com",
        "usopen.org",
        "variety.com",
        "washingtonpost.com",
        "wcvb.com",
    }
)
_MAX_FEED_BYTES = 2_000_000
_MAX_REVIEWS = 18


def _source(title: str, url: str, published: str) -> Record | None:
    if not title or not url or re.search(r"[\s\\\x00-\x1f]", url):
        return None
    try:
        parts = urlsplit(url)
        day = date.fromisoformat(published)
    except ValueError:
        return None
    host = parts.netloc.lower().removeprefix("www.")
    if parts.scheme != "https" or host not in _PUBLISHERS or parts.path in ("", "/"):
        return None
    title = " ".join(unescape(title).split())
    if not 10 <= len(title) <= 300 or "<" in title or ">" in title:
        return None
    # Never propagate newsletter IDs, campaign parameters or credentials to readers.
    return {
        "url": parts._replace(query="", fragment="").geturl(),
        "title": title,
        "publisher": host,
        "day": day.isoformat(),
        "trigger": None,
    }


def _feed(body: bytes | bytearray) -> Iterator[Record]:
    if len(body) > _MAX_FEED_BYTES or b"<!DOCTYPE" in body or b"\x00" in body:
        raise ValueError("Unsupported feed")
    # Bounded UTF-8 input with DTDs (and hence entity declarations) rejected above.
    root = ElementTree.fromstring(body.decode("utf-8"))  # noqa: S314
    for item in root:
        entries = item.findall("item") if item.tag == "channel" else [item]
        for entry in entries:
            news = entry.find("{*}news")
            try:
                if news is None:
                    title = entry.findtext("title") or ""
                    url = entry.findtext("link") or ""
                    stamp = parsedate_to_datetime(entry.findtext("pubDate") or "")
                else:
                    title = news.findtext("{*}title") or ""
                    url = entry.findtext("{*}loc") or ""
                    stamp = datetime.fromisoformat(news.findtext("{*}publication_date") or "")
                if stamp.tzinfo and (row := _source(title, url, str(stamp.astimezone(UTC).date()))):
                    yield row
            except (ValueError, OverflowError):
                continue


def _refresh(cache: Path, cutoff: date) -> None:
    # Snapshots include today's stories for the next run; only published dates through
    # the cutoff can enter retrieval, graph scoring or the fitted vocabulary.
    folder = cache / "news" / str(cutoff)
    folder.mkdir(parents=True, exist_ok=True)
    for name, url in _FEEDS.items():
        path = folder / f"{name}.jsonl"
        if path.exists():
            continue
        try:
            with requests.get(
                url,
                headers={"User-Agent": f"WikiPulse/{__version__} (public RSS reader)"},
                allow_redirects=False,
                stream=True,
                timeout=(4, 6),
            ) as response:
                response.raise_for_status()
                body = bytearray()
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > _MAX_FEED_BYTES:
                        raise ValueError("Oversized feed")
            rows = list(_feed(body))
            if not rows:
                raise ValueError("No dated items")
        except (requests.RequestException, ElementTree.ParseError, ValueError) as exc:
            logger.warning("Skipping %s news feed: %s", name, exc)
            continue
        with NamedTemporaryFile(mode="w", dir=folder, delete=False, encoding="utf-8") as temp:
            for row in rows:
                temp.write(json.dumps(row) + "\n")
        Path(temp.name).replace(path)


def _records(path: Path) -> Iterator[Record]:
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                yield json.loads(line)


def _headlines(settings: Settings, cache: Path, cutoff: date) -> list[Record]:
    earliest = str(cutoff - timedelta(days=29))
    latest = str(cutoff)
    found: dict[str, Record] = {}

    def add(src: Record, key: str) -> None:
        published = src.get(key)
        if isinstance(published, str) and earliest <= published <= latest:
            row = _source(src.get("title", ""), src.get("url", ""), published)
            if row:
                found[row["url"]] = row

    # Use only publication metadata. Neither a date mentioned in the story nor
    # the AI's trigger, article association or confidence is a training label.
    for item in _records(settings.reports_dir / "label-research/ai-proposals.jsonl"):
        source = item.get("source")
        if source and source.get("dateKind") == "Dated" and item["day"] <= latest:
            add(source, "date")
    for file in ("articles", "followup-articles", "sample-articles"):
        for item in _records(settings.data_dir / "research" / f"{file}.jsonl"):
            for doc in item["docs"]:
                add(doc, "pub")
    for age in range(30):
        folder = cache / "news" / str(cutoff - timedelta(days=age))
        for path in sorted(folder.glob("*.jsonl")):
            for item in _records(path):
                add(item, "day")
    return list(found.values())


def _key(article: str) -> str:
    return hashlib.sha256(article.encode()).hexdigest() + ".json"


def _summary(settings: Settings, article: str, cutoff: date) -> str:
    path = settings.cache_dir / "summaries" / _key(article)
    if not path.exists():
        return ""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("timestamp") or data["timestamp"][:10] > str(cutoff):
        return ""
    return str(data.get("extract", ""))


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def _refers(article: str, headline: str) -> bool:
    name, _, suffix = article.replace("_", " ").partition(" (")
    name = _words(name)
    if not name or f" {name} " not in f" {headline} ":
        return False
    if not suffix:
        # Single words and calendar pages are common incidental mentions.
        return " " in name and not re.fullmatch(r"[a-z]+ \d{1,2}", name)
    qualifier = set(_words(suffix).split())
    tokens = set(headline.split())
    if "film" in qualifier:
        years = {word for word in qualifier if word.isdecimal()}
        return bool(tokens & {"movie", "film", "trailer", "cinema"}) and years <= tokens
    if "series" in qualifier:
        return bool(tokens & {"series", "episode", "season", "tv", "show"})
    return bool(qualifier & tokens)


def _trigger(title: str) -> str | None:
    for pattern, label in (
        (r"\btrailers?\b", "Trailer"),
        (r"\b(?:premiere|premieres|release date)\b", "Premiere or release date"),
        (r"\b(?:election|elections)\b", "Election coverage"),
        (r"\bobituary\b", "Obituary"),
    ):
        if re.search(pattern, title, re.I):
            return label
    return None


def _matches(article: str, rise: date, headlines: list[Record], scores: Any) -> list[Record]:
    ranked = []
    for index, score in zip(scores.indices, scores.data, strict=True):
        row = headlines[index]
        age = (rise - date.fromisoformat(row["day"])).days
        if 0 <= age <= 2 and score >= 0.10 and _refers(article, _words(row["title"])):
            ranked.append((score / (1 + age), row))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["url"]))
    return [dict(row, trigger=_trigger(row["title"])) for _, row in ranked[:2]]


def _links(payload: Record, cutoff: date) -> set[str]:
    pages = payload.get("query", {}).get("pages", [])
    if not pages or not pages[0].get("revisions"):
        return set()
    revision = pages[0]["revisions"][0]
    if revision.get("timestamp", "9999")[:10] > str(cutoff):
        return set()
    text = revision.get("slots", {}).get("main", {}).get("content", "")
    text = re.sub(r"<!--.*?-->|<nowiki>.*?</nowiki>|<ref\b[^>]*>.*?</ref>", "", text, flags=re.S)
    return {
        link.strip().replace(" ", "_")
        for link in re.findall(r"\[\[([^\[\]|#]+)(?:[|#][^\[\]]*)?\]\]", text)
        if not link.startswith(("File:", "Category:", "Image:"))
    }


def _graph(
    client: WikimediaClient | None, cache: Path, cutoff: date, candidates: list[str]
) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    for article in candidates[:_MAX_REVIEWS]:
        path = cache / "links" / str(cutoff) / _key(article)
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
        elif client is not None:
            # prop=links reflects today's article, even for a historical replay.
            params = urlencode(
                dict(
                    action="query",
                    prop="revisions",
                    titles=article,
                    rvprop="timestamp|content",
                    rvslots="main",
                    rvsection=0,
                    rvstart=f"{cutoff}T23:59:59Z",
                    rvlimit=1,
                    format="json",
                    formatversion=2,
                )
            )
            try:
                payload = client.get_json("https://en.wikipedia.org/w/api.php?" + params, path)
            except NotFoundError:
                continue
            except WikimediaError as exc:
                logger.warning("Stopping link refresh: %s", exc)
                client = None
                continue
            if "error" in payload:
                logger.warning("Stopping link refresh: %s", payload["error"].get("code"))
                path.unlink(missing_ok=True)
                client = None
                continue
        else:
            continue
        graph[article] = _links(payload, cutoff)
    return graph


def explain(
    settings: Settings,
    client: WikimediaClient | None,
    history: pd.DataFrame,
    titles: list[str],
    cutoff: date,
    editions: dict[str, list[Record]],
) -> dict[str, Record]:
    """Match dated headlines and co-rising pages using only through-cutoff observations."""
    results: dict[str, Record] = {a: {"sources": [], "related": []} for a in titles}
    cache = settings.data_dir / "pulse/context"
    if client is not None and 0 <= (datetime.now(UTC).date() - cutoff).days <= 3:
        _refresh(cache, cutoff)
    recent = history.loc[
        history.day.between(cutoff - timedelta(days=55), cutoff) & history.article.isin(titles)
    ]
    rises = {}
    for article, rows in recent.groupby("article"):
        rise = first_rise(dict(zip(rows.day, rows.views, strict=True)), cutoff)
        if rise:
            rises[str(article)] = date.fromisoformat(rise)
    if not rises:
        return results

    articles = list(rises)
    headlines = _headlines(settings, cache, cutoff)
    names = [_words(a.split("_(")[0]) for a in articles]
    profiles = [f"{_words(a)} {_words(_summary(settings, a, cutoff))}" for a in articles]
    corpus = profiles + [_words(h["title"]) for h in headlines]
    model = TfidfVectorizer(
        ngram_range=(1, 2), sublinear_tf=True, tokenizer=str.split, token_pattern=None
    )
    vectors = model.fit_transform(corpus)
    n = len(articles)
    pages = vectors[:n]
    # Titles carry identity; related words from summaries refine the ordering.
    scores = ((0.8 * model.transform(names) + 0.2 * pages) @ vectors[n:].T).tocsr()
    for i, article in enumerate(articles):
        results[article]["sources"] = _matches(article, rises[article], headlines, scores[i])

    counts = recent[recent.day > cutoff - timedelta(days=28)].pivot(
        index="day", columns="article", values="views"
    )[articles]
    peaks: dict[str, date] = {
        str(article): pd.Timestamp(day).date() for article, day in counts.idxmax().items()
    }
    movement = pd.DataFrame(np.log1p(counts)).corr(min_periods=14)
    similarity = (pages @ pages.T).toarray()
    edits = {
        article: next((r["edits"] or 0 for r in items if r["language"] == "en"), 0)
        for article, items in editions.items()
    }
    pairs = []
    for (i, a), (j, b) in combinations(enumerate(articles), 2):
        if abs((peaks[a] - peaks[b]).days) > 1:
            continue
        corr = cast(float, movement.at[a, b])
        if not corr >= 0.65:
            continue
        both_edited = min(edits.get(a, 0), edits.get(b, 0)) >= 10
        priority = similarity[i, j] + 0.15 * corr + 0.05 * both_edited
        pairs.append((priority, a, b))
    pairs.sort(reverse=True)
    ranked = list(dict.fromkeys(article for _, a, b in pairs for article in (a, b)))
    graph = _graph(client, cache, cutoff, ranked)
    for _, a, b in pairs:
        news = {s["url"] for s in results[a]["sources"]}
        if any(s["url"] in news for s in results[b]["sources"]):
            reason = "Named in the same report"
        elif b in graph.get(a, ()) or a in graph.get(b, ()):
            reason = "Linked on Wikipedia"
        else:
            continue
        for current, other in ((a, b), (b, a)):
            related = results[current]["related"]
            if len(related) < 4:
                related.append(
                    {
                        "article": other,
                        "reason": f"{reason}; views peaked within a day of each other.",
                        "firstRise": str(rises[other]),
                    }
                )
    return results
