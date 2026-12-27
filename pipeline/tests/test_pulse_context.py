import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from wikipulse.config import Settings
from wikipulse.pulse_context import _feed, _key, _source, explain

_CUTOFF = date(2026, 11, 27)
_RIKERS = "https://www.theguardian.com/us-news/2026/nov/20/rikers-island-closure-plan-mamdani"
_TV = (
    "https://www.latimes.com/entertainment-arts/tv/story/2026-11-20/"
    "yellowjackets-have-been-rescued-series-creators-on-season-4s-first-episode"
)
_TENNIS = (
    "https://www.abc.net.au/news/2026-11-22/"
    "alcaraz-digs-deep-to-beat-shelton-and-reach-atp-finals-decider/107413742"
)


def _counts(series: dict[str, list[int]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            (article, _CUTOFF - timedelta(days=i), views)
            for article, counts in series.items()
            for i, views in enumerate(reversed(counts))
        ],
        columns=["article", "day", "views"],
    )


def test_retrieval_on_reviewed_headlines_with_competing_subjects(tmp_path: Path) -> None:
    # Real archived headlines. Subject relevance only, not ground truth about the cause.
    docs = [
        {
            "url": _RIKERS,
            "pub": "2026-11-20",
            "title": "Zohran Mamdani unveils plan to close Rikers Island jail complex "
            "| New York | The Guardian",
        },
        {
            "url": _TENNIS,
            "pub": "2026-11-22",
            "title": "Carlos Alcaraz beats Ben Shelton in three sets in ATP Finals semifinal "
            "in Turin - ABC News",
        },
    ]
    research = tmp_path / "research"
    research.mkdir()
    (research / "articles.jsonl").write_text(json.dumps({"docs": docs}))
    source = {
        "url": _TV + "?shem=dsdf,sharefoc,agadiscoversdl,adpse,,sh/x/discover/m1/4",
        "title": "The Yellowjackets have been rescued: The series creators on Season 4's "
        "first episode - Los Angeles Times",
        "date": "2026-11-20",
        "dateKind": "Dated",
    }
    proposals = tmp_path / "reports/label-research"
    proposals.mkdir(parents=True)
    (proposals / "ai-proposals.jsonl").write_text(
        json.dumps({"day": "2026-11-20", "source": source})
    )
    expected = {
        "Carlos_Alcaraz": _TENNIS,
        "Ben_Shelton": _TENNIS,
        "Yellowjackets_(TV_series)": _TV,
        "Rikers_Island": _RIKERS,
    }
    # Same spike shape for all controls: timing alone must not merge unrelated stories.
    titles = [*expected, "Yellowjackets_(band)", "Shelton", "Island", "ATP_Finals_(video_game)"]
    history = _counts(dict.fromkeys(titles, [100] * 50 + [500] + [100] * 5))
    results = explain(Settings(data_dir=tmp_path), None, history, titles, _CUTOFF, {})
    matches = {(a, s["url"]) for a, r in results.items() for s in r["sources"]}
    assert matches == set(expected.items())
    assert results["Yellowjackets_(TV_series)"]["sources"][0]["trigger"] is None
    assert results["Rikers_Island"]["related"] == []
    assert [r["article"] for r in results["Ben_Shelton"]["related"]] == ["Carlos_Alcaraz"]


def test_only_publication_on_or_just_before_first_rise_is_evidence(tmp_path: Path) -> None:
    article = "Rikers_Island"
    series = [100] * 48 + [500] + [100] * 7
    history = _counts({article: series})
    path = tmp_path / "reports/label-research/ai-proposals.jsonl"
    path.parent.mkdir(parents=True)
    source = {
        "url": _RIKERS,
        "title": "Zohran Mamdani unveils plan to close Rikers Island jail complex",
    }
    for day, kind in [(17, "Dated"), (20, "Mentions"), (21, "Dated"), (28, "Dated")]:
        source.update(date=f"2026-11-{day}", dateKind=kind)
        path.write_text(json.dumps({"day": "2026-11-20", "source": source}))
        result = explain(Settings(data_dir=tmp_path), None, history, [article], _CUTOFF, {})
        assert result[article]["sources"] == []


def test_historical_link_requires_matching_movement_and_revision_date(tmp_path: Path) -> None:
    # Recorded English counts through 27 November and a lead excerpt from that revision.
    houser = [
        1737, 1745, 1657, 1361, 1090, 1044, 967, 878, 957, 1024, 3092, 3830, 3328, 3095,
        2202, 2040, 2002, 1904, 1705, 1535, 1395, 1286, 1409, 1493, 1323, 1272, 1617, 1200,
        1089, 1327, 1512, 1886, 1535, 1902, 2005, 1714, 1874, 2639, 3227, 3445, 4113, 4297,
        5040, 6155, 7540, 8667, 20170, 32052, 29907, 29177, 24031, 21331, 19535, 16772,
        15398, 12095,
    ]  # fmt: skip
    rockstar = [
        3193, 3081, 3171, 3038, 3080, 3090, 3029, 2962, 3140, 3232, 3654, 5236, 6130, 6282,
        5062, 4540, 4614, 4413, 3921, 3937, 4116, 4533, 3973, 3802, 4595, 3868, 3538, 3978,
        4516, 5291, 4729, 7706, 8005, 6192, 6036, 7582, 10386, 11039, 13766, 14335, 15767,
        18590, 23946, 29538, 79323, 112864, 91847, 77791, 59889, 50705, 40585, 32878, 28951, 25016,
    ]  # fmt: skip
    series = {"Dan_Houser": houser, "Rockstar_Games": rockstar}
    path = tmp_path / "pulse/context/links" / str(_CUTOFF) / _key("Dan_Houser")
    path.parent.mkdir(parents=True)
    settings = Settings(data_dir=tmp_path)
    for day in (27, 28):
        revision = {
            "timestamp": f"2026-11-{day}T04:53:44Z",
            "slots": {"main": {"content": "He is one of the co-founders of [[Rockstar Games]]"}},
        }
        path.write_text(json.dumps({"query": {"pages": [{"revisions": [revision]}]}}))
        result = explain(settings, None, _counts(series), list(series), _CUTOFF, {})
        related = result["Dan_Houser"]["related"]
        if day == 27:
            assert related[0]["article"] == "Rockstar_Games"
            assert related[0]["firstRise"] == "2026-11-12"
            shifted = {**series, "Rockstar_Games": rockstar[7:] + rockstar[:7]}
            split = explain(settings, None, _counts(shifted), list(series), _CUTOFF, {})
            assert not split["Dan_Houser"]["related"]
        else:
            assert not related


def test_rss_utc_rollover_and_news_sitemap_publication_not_last_update() -> None:
    rss = b"""<rss><channel><item>
        <link>https://www.espn.com/mma/story/_/id/50767424/diego-lopes-wins-bmf-title-ko-charles-oliveira-ufc-335</link>
        <title>Lopes needs just 58 seconds to KO Oliveira, claim BMF title at UFC 335</title>
        <pubDate>Sun, 13 Dec 2026 23:46:43 EST</pubDate>
        </item></channel></rss>"""
    assert next(iter(_feed(rss)))["day"] == "2026-12-14"
    sitemap = b"""<urlset xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"
        xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url>
        <loc>https://www.theguardian.com/sport/2026/dec/13/anthony-joshua-tyson-fury-lennox-lewis-retirement</loc>
        <lastmod>2026-12-14T10:00:00Z</lastmod><news:news>
        <news:publication_date>2026-12-13T09:00:03Z</news:publication_date>
        <news:title>Anthony Joshua finally beat Tyson Fury</news:title>
        </news:news></url></urlset>"""
    assert next(iter(_feed(sitemap)))["day"] == "2026-12-13"
    with pytest.raises(ValueError, match="Unsupported feed"):
        list(_feed(b"<!DOCTYPE x><rss/>"))


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "https://www.theguardian.com@127.0.0.1/story",
        "https://www.theguardian.com.invalid/story",
        "https://www.theguardian.com\\@127.0.0.1/story",
        "https://user:pass@www.theguardian.com/story",
    ],
)
def test_unsafe_feed_links_are_not_published(url: str) -> None:
    assert _source("An otherwise relevant headline", url, "2026-11-27") is None
