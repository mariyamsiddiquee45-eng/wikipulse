import gzip
import hashlib
import shutil
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from tests.support import FIXTURES, FakeResponse, FakeSession
from wikipulse import legacy
from wikipulse.client import ApiError, WikimediaClient, WikimediaError
from wikipulse.config import Settings

_FIRST = date(2007, 12, 9)
_LAST = date(2015, 6, 30)


@pytest.fixture(autouse=True)
def _archive_space(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.denylist = ""
    available = SimpleNamespace(free=(settings.archive_reserve_mb + 2048) * 1024**2)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: available)


def _gz(rows: str) -> bytes:
    return gzip.compress(rows.encode(), mtime=0)


def _index(*hours: tuple[str, bytes]) -> FakeResponse:
    lines = [
        f"{hashlib.md5(blob, usedforsecurity=False).hexdigest()}  pagecounts-{stamp}.gz\n"
        for stamp, blob in hours
    ]
    return FakeResponse(200, content="".join(lines).encode())


def _serve(
    monkeypatch: pytest.MonkeyPatch, *responses: FakeResponse, sleeps: list[float] | None = None
) -> FakeSession:
    session = FakeSession(responses)

    def connect(settings: Settings) -> WikimediaClient:
        return WikimediaClient(
            settings,
            session=session,
            sleep=sleeps.append if sleeps is not None else lambda _: None,
            monotonic=lambda: 0.0,
        )

    monkeypatch.setattr(legacy, "WikimediaClient", connect)
    return session


def test_first_hour_decodes_and_combines_real_titles_before_ranking(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample = (FIXTURES / "pagecounts-20071209-180000.txt").read_bytes()
    blob = gzip.compress(sample, mtime=0)
    settings.denylist = "New York City"
    _serve(monkeypatch, _index(("20071209-180000", blob)), FakeResponse(200, content=blob))

    assert legacy.advance(settings, _FIRST, max_hours=1) == {
        "day": "2007-12-09",
        "source": "desktop",
        "hours": 1,
        "articles": [
            {"article": "Terry_Bradshaw", "views": 1327, "rank": 3},
            {"article": "Jillian_Barberie", "views": 1243, "rank": 4},
            {"article": "Wiki", "views": 801, "rank": 5},
            {"article": "United_States", "views": 205, "rank": 6},
            {"article": "Guitar_Hero_III:_Legends_of_Rock", "views": 117, "rank": 9},
            {"article": "Albert_Einstein", "views": 51, "rank": 11},
            {"article": "Beyoncé", "views": 4, "rank": 13},
        ],
    }


def test_last_desktop_day_uses_next_month_midnight_and_exact_daily_top(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def hourly(prefix: str) -> bytes:
        rows = "".join(f"en {prefix}{i:03} 10 111\n" for i in range(1000))
        return _gz(rows + "en Steady 6 123\nen.mw en 700 0\nen.d Steady 200 0\n")

    first, last = hourly("A"), hourly("B")
    settings.pagecounts_base_url = "https://dumps.example.org/raw/"
    session = _serve(
        monkeypatch,
        _index(("20150630-000000", last), ("20150630-230000", first)),
        _index(("20150701-000000", last), ("20150701-010000", first)),
        FakeResponse(200, content=first),
    )
    assert legacy.advance(settings, _LAST, max_hours=1) is None
    assert session.calls[-1][0].endswith("/2015/2015-06/pagecounts-20150630-230000.gz")

    restarted = _serve(monkeypatch, FakeResponse(200, content=last))
    result = legacy.advance(settings, _LAST, max_hours=1)
    assert result is not None
    assert result["hours"] == 2
    assert len(result["articles"]) == 1000
    assert result["articles"][0] == {"article": "Steady", "views": 12, "rank": 1}
    assert result["articles"][-1] == {"article": "A998", "views": 10, "rank": 1000}
    assert [url for url, _ in restarted.calls] == [
        "https://dumps.example.org/raw/2015/2015-07/pagecounts-20150701-000000.gz"
    ]
    assert not (settings.data_dir / "timeline" / "public").exists()


class _Interrupted(FakeResponse):
    def iter_content(self, chunk_size: int) -> Iterator[bytes]:
        yield b"partial response"
        raise KeyboardInterrupt


def test_interruption_discards_only_the_incomplete_hour_and_preserves_empty_hours(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, empty, last = _gz("en One 3 1\n"), _gz(""), _gz("en One 5 2\n")
    _serve(
        monkeypatch,
        _index(("20071209-180000", first), ("20071209-190000", empty), ("20071209-220001", last)),
        FakeResponse(200, content=first),
        FakeResponse(200, content=empty),
        _Interrupted(200),
    )
    with pytest.raises(KeyboardInterrupt):
        legacy.advance(settings, _FIRST, max_hours=3)

    session = _serve(monkeypatch, FakeResponse(200, content=last))
    result = legacy.advance(settings, _FIRST, max_hours=1)
    assert result is not None
    assert result["hours"] == 2
    assert result["articles"] == [{"article": "One", "views": 8, "rank": 1}]
    assert session.calls[0][0].endswith("/pagecounts-20071209-220001.gz")
    assert legacy.advance(settings, _FIRST, max_hours=1) == result
    assert not list(settings.data_dir.rglob("*.parquet"))


def test_completion_survives_crash_before_cleanup_or_publication(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    blob = _gz("en One 17 23\n")
    _serve(monkeypatch, _index(("20071209-180000", blob)), FakeResponse(200, content=blob))
    work = settings.data_dir / "timeline" / "legacy" / _FIRST.isoformat()
    remove = shutil.rmtree

    def crash(path: Path) -> None:
        if path == work:
            raise KeyboardInterrupt
        remove(path)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", crash)
        with pytest.raises(KeyboardInterrupt):
            legacy.advance(settings, _FIRST, max_hours=1)

    settings.contact = ""
    result = legacy.advance(settings, _FIRST, max_hours=0)
    assert result is not None
    assert result["articles"] == [{"article": "One", "views": 17, "rank": 1}]
    assert not work.exists()


@pytest.mark.parametrize("stamp", ["20071209-180000", "20071210-010000"])
def test_verified_empty_files_and_absent_hours_are_gaps(
    stamp: str, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = _gz("")
    _serve(monkeypatch, _index((stamp, empty)), FakeResponse(200, content=empty))
    with pytest.raises(legacy.MissingDay):
        legacy.advance(settings, _FIRST, max_hours=1)


def test_broken_manifest_or_transfer_is_retryable_and_not_a_gap(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    blob = _gz("en Valid 3 12\n")
    _serve(
        monkeypatch,
        FakeResponse(200, content=b"maintenance"),
        _index(("20071209-180000", blob)),
        FakeResponse(200, content=blob[:-3]),
        FakeResponse(200, content=blob),
    )
    with pytest.raises(WikimediaError, match="Malformed pagecounts index"):
        legacy.advance(settings, _FIRST, max_hours=1)
    with pytest.raises(WikimediaError, match="Checksum mismatch"):
        legacy.advance(settings, _FIRST, max_hours=1)
    result = legacy.advance(settings, _FIRST, max_hours=1)
    assert result is not None
    assert result["articles"] == [{"article": "Valid", "views": 3, "rank": 1}]


def test_dump_requests_use_the_api_policy_and_stop_at_the_retry_cap(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.max_retries = 1
    settings.request_delay_seconds = 0.25
    waits: list[float] = []
    session = _serve(
        monkeypatch,
        _index(("20071209-180000", _gz("en One 2 3\n"))),
        FakeResponse(429, headers={"Retry-After": "3"}),
        FakeResponse(503),
        sleeps=waits,
    )
    with pytest.raises(ApiError) as exc:
        legacy.advance(settings, _FIRST, max_hours=1)
    assert exc.value.status == 503
    assert len(session.calls) == 3
    assert all("(test@example.com)" in headers["User-Agent"] for _, headers in session.calls)
    assert 3.0 in waits
    assert 0.25 in waits


def test_reserve_is_rechecked_before_each_new_hour(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    blob = _gz("en One 5 1\n")
    session = _serve(
        monkeypatch,
        _index(("20071209-180000", blob), ("20071209-190000", blob)),
        FakeResponse(200, content=blob),
        FakeResponse(200, content=blob),
    )

    def storage(path: Path) -> SimpleNamespace:
        extra = 0 if len(session.calls) >= 2 else 1024
        return SimpleNamespace(free=(settings.archive_reserve_mb + extra) * 1024**2)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "disk_usage", storage)
        with pytest.raises(WikimediaError, match="disk reserve"):
            legacy.advance(settings, _FIRST, max_hours=2)
    assert len(session.calls) == 2
    result = legacy.advance(settings, _FIRST, max_hours=1)
    assert result is not None
    assert result["articles"][0]["views"] == 10


def test_split_interval_counts_both_files_but_only_one_observed_hour(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = gzip.compress(b"ar \xd8 1 1\nen Title 23 300\n", mtime=0)
    last = _gz("en Title 2 30\n")
    _serve(
        monkeypatch,
        _index(("20141225-195959", first), ("20141225-200001", last)),
        FakeResponse(200, content=first),
        FakeResponse(200, content=last),
    )
    result = legacy.advance(settings, date(2014, 12, 25), max_hours=2)
    assert result is not None
    assert result["hours"] == 1
    assert result["articles"] == [{"article": "Title", "views": 25, "rank": 1}]


def test_checksums_do_not_turn_a_changed_dump_format_into_a_gap(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    blob = _gz("en,Title,3,12\n")
    _serve(monkeypatch, _index(("20071209-180000", blob)), FakeResponse(200, content=blob))
    with pytest.raises(WikimediaError, match="Malformed pagecounts"):
        legacy.advance(settings, _FIRST, max_hours=1)


def test_byte_budget_bounds_successful_downloads_and_resumes_without_refetching(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second, last = _gz("en One 1 1\n"), _gz("en One 2 2\n"), _gz("en One 3 3\n")
    cap = legacy._MAX_HOUR_MB * 1024 * 1024
    _serve(
        monkeypatch,
        _index(
            ("20071209-180000", first),
            ("20071209-190000", second),
            ("20071209-220001", last),
        ),
        FakeResponse(200, content=first),
        FakeResponse(200, content=second),
    )
    assert legacy.advance(settings, _FIRST, max_hours=3, max_bytes=cap + len(first)) is None
    work = settings.data_dir / "timeline" / "legacy" / _FIRST.isoformat()
    assert (work / "pagecounts-20071209-180000.gz.parquet").exists()
    assert (work / "pagecounts-20071209-190000.gz.parquet").exists()
    assert not (work / "pagecounts-20071209-220001.gz.parquet").exists()
    session = _serve(monkeypatch, FakeResponse(200, content=last))
    result = legacy.advance(settings, _FIRST, max_hours=1, max_bytes=cap)
    assert result is not None
    assert result["hours"] == 3
    assert result["articles"] == [{"article": "One", "views": 6, "rank": 1}]
    assert [url.rsplit("/", 1)[-1] for url, _ in session.calls] == ["pagecounts-20071209-220001.gz"]


@pytest.mark.parametrize("budget", [0, legacy._MAX_HOUR_MB * 1024 * 1024 - 1])
def test_budget_below_one_hour_stops_before_download(
    budget: int, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _serve(monkeypatch)
    assert legacy.advance(settings, _FIRST, max_hours=2, max_bytes=budget) is None
    assert session.calls == []
    assert not (settings.data_dir / "timeline" / "legacy" / _FIRST.isoformat()).exists()


def test_zero_budget_preserves_existing_checkpoint_for_a_later_pass(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _gz("en One 1 1\n"), _gz("en One 2 2\n")
    _serve(
        monkeypatch,
        _index(("20071209-180000", first), ("20071209-190000", second)),
        FakeResponse(200, content=first),
    )
    assert legacy.advance(settings, _FIRST, max_hours=1) is None
    checkpoint = (
        settings.data_dir
        / "timeline"
        / "legacy"
        / _FIRST.isoformat()
        / "pagecounts-20071209-180000.gz.parquet"
    )
    before = checkpoint.read_bytes()
    session = _serve(monkeypatch, FakeResponse(200, content=second))
    assert legacy.advance(settings, _FIRST, max_hours=1, max_bytes=0) is None
    assert session.calls == []
    assert checkpoint.read_bytes() == before
    result = legacy.advance(settings, _FIRST, max_hours=1)
    assert result is not None
    assert result["articles"] == [{"article": "One", "views": 3, "rank": 1}]
    assert len(session.calls) == 1


def test_damaged_checkpoint_is_refetched_without_redownloading_healthy_hours(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, damaged, last = (
        _gz("en One 1 1\n"),
        _gz("en One 2 2\n"),
        _gz("en One 3 3\n"),
    )
    _serve(
        monkeypatch,
        _index(
            ("20071209-180000", first),
            ("20071209-190000", damaged),
            ("20071209-220001", last),
        ),
        FakeResponse(200, content=first),
        FakeResponse(200, content=damaged),
    )
    assert legacy.advance(settings, _FIRST, max_hours=2) is None
    target = (
        settings.data_dir
        / "timeline"
        / "legacy"
        / _FIRST.isoformat()
        / "pagecounts-20071209-190000.gz.parquet"
    )
    target.write_bytes(b"damaged parquet")
    session = _serve(
        monkeypatch,
        FakeResponse(200, content=damaged),
        FakeResponse(200, content=last),
    )
    result = legacy.advance(settings, _FIRST, max_hours=2)
    assert result is not None
    assert result["hours"] == 3
    assert result["articles"] == [{"article": "One", "views": 6, "rank": 1}]
    assert [url.rsplit("/", 1)[-1] for url, _ in session.calls] == [
        "pagecounts-20071209-190000.gz",
        "pagecounts-20071209-220001.gz",
    ]


def test_checkpoint_io_error_is_not_masked_as_corruption(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    blob = _gz("en One 1 1\n")
    _serve(
        monkeypatch,
        _index(("20071209-180000", blob), ("20071209-190000", blob)),
        FakeResponse(200, content=blob),
    )
    assert legacy.advance(settings, _FIRST, max_hours=1) is None
    checkpoint = (
        settings.data_dir
        / "timeline"
        / "legacy"
        / _FIRST.isoformat()
        / "pagecounts-20071209-180000.gz.parquet"
    )
    session = _serve(monkeypatch)

    def unavailable() -> object:
        raise OSError("disk failure")

    monkeypatch.setattr(duckdb, "connect", unavailable)
    with pytest.raises(WikimediaError, match="Cannot import pagecounts"):
        legacy.advance(settings, _FIRST, max_hours=1)
    assert session.calls == []
    assert checkpoint.exists()
