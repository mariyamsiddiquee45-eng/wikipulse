import hashlib
import json
import logging
from collections.abc import Iterator, Mapping
from datetime import date
from pathlib import Path

import pytest
import requests
from pydantic import ValidationError

from tests.support import FakeResponse, FakeSession, load_fixture
from wikipulse import client as client_module
from wikipulse.client import (
    ApiError,
    MissingContactError,
    NotFoundError,
    WikimediaClient,
    WikimediaError,
)
from wikipulse.config import Settings

DAY = date(2024, 1, 15)


class _InterruptedResponse(FakeResponse):
    def iter_content(self, chunk_size: int) -> Iterator[bytes]:
        del chunk_size
        yield b'{"items": ['
        raise requests.ConnectionError("connection dropped")


class _TimeoutSession(FakeSession):
    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
        stream: bool = False,
        allow_redirects: bool = False,
    ) -> FakeResponse:
        del timeout, stream, allow_redirects
        self.calls.append((url, headers))
        raise requests.Timeout("timed out")


def test_fetch_top_sends_policy_user_agent(settings: Settings) -> None:
    session = FakeSession([FakeResponse(200, load_fixture("pageviews_top_2024-01-15.json"))])
    client = WikimediaClient(settings, session=session, sleep=lambda _: None)

    response = client.fetch_top(date(2024, 1, 15))

    assert response.items[0].day == "15"
    assert session.calls[0][1]["User-Agent"] == "WikiPulse/0.0.0 (test@example.com)"


def test_fetch_top_uses_cache_without_network(settings: Settings) -> None:
    first = WikimediaClient(
        settings,
        session=FakeSession([FakeResponse(200, load_fixture("pageviews_top_2024-01-15.json"))]),
        sleep=lambda _: None,
    )
    expected = first.fetch_top(date(2024, 1, 15))

    second = WikimediaClient(settings, session=FakeSession([]), sleep=lambda _: None)
    assert second.fetch_top(date(2024, 1, 15)) == expected


def test_retry_honors_retry_after(settings: Settings) -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse(429, headers={"Retry-After": "2"}),
            FakeResponse(200, load_fixture("pageviews_top_2024-01-15.json")),
        ]
    )
    client = WikimediaClient(settings, session=session, sleep=sleeps.append)

    client.fetch_top(date(2024, 1, 15))

    assert 2.0 in sleeps


def test_missing_summary_raises_not_found(settings: Settings) -> None:
    client = WikimediaClient(
        settings,
        session=FakeSession([FakeResponse(404, text='{"status":404}')]),
        sleep=lambda _: None,
    )
    with pytest.raises(NotFoundError):
        client.fetch_summary("No_Such_Article")


def test_non_retryable_error_raises_api_error(settings: Settings) -> None:
    client = WikimediaClient(
        settings,
        session=FakeSession([FakeResponse(403, text="forbidden")]),
        sleep=lambda _: None,
    )
    with pytest.raises(ApiError):
        client.fetch_top(date(2024, 1, 15))


def test_malformed_json_fails_loudly(settings: Settings) -> None:
    response = FakeResponse(200, text="not json")
    client = WikimediaClient(
        settings,
        session=FakeSession([response]),
        sleep=lambda _: None,
    )
    with pytest.raises(WikimediaError):
        client.fetch_top(date(2024, 1, 15))
    assert response.closed
    assert not (settings.cache_dir / "pageviews_top" / "2024-01-15.json").exists()


def test_placeholder_contact_is_rejected(tmp_path: Path) -> None:
    settings = Settings(contact="you@example.com", data_dir=tmp_path / "data")
    with pytest.raises(MissingContactError):
        WikimediaClient(settings)


def test_missing_article_history_returns_empty(settings: Settings) -> None:
    client = WikimediaClient(
        settings,
        session=FakeSession([FakeResponse(404, text='{"status":404}')]),
        sleep=lambda _: None,
    )
    response = client.fetch_article_daily("Missing", date(2024, 1, 1), date(2024, 1, 2))
    assert response.items == []


def test_download_returns_written_bytes(settings: Settings, tmp_path: Path) -> None:
    blob = b"compressed dump bytes"
    client = WikimediaClient(
        settings,
        session=FakeSession([FakeResponse(200, content=blob)]),
        sleep=lambda _: None,
    )
    destination = tmp_path / "pagecounts.gz"
    written = client.download(
        "https://dumps.example.org/pagecounts.gz",
        destination,
        max_bytes=len(blob),
        md5=hashlib.md5(blob, usedforsecurity=False).hexdigest(),
    )
    assert written == len(blob)
    assert destination.read_bytes() == blob


@pytest.mark.parametrize(
    "location", ["https://reader@wikimedia.org/private", "https://[broken", "//wikimedia.org:0/"]
)
def test_bad_redirects_close_without_a_second_request(settings: Settings, location: str) -> None:
    response = FakeResponse(302, headers={"Location": location})
    session = FakeSession([response])
    with pytest.raises(ApiError, match="origin"):
        WikimediaClient(settings, session=session).fetch_top(DAY)
    assert response.closed
    assert len(session.calls) == 1


def test_timeout_retries_are_bounded(settings: Settings) -> None:
    settings.max_retries = 1
    sleeps: list[float] = []
    session = _TimeoutSession([])
    client = WikimediaClient(settings, session=session, sleep=sleeps.append)

    with pytest.raises(ApiError) as exc:
        client.fetch_top(DAY)

    assert exc.value.status is None
    assert len(session.calls) == 2
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= 2.0


@pytest.mark.parametrize("delay", ["86400", "Fri, 01 Jan 2100 00:00:00 GMT"])
def test_too_long_retry_after_fails_without_sleeping(settings: Settings, delay: str) -> None:
    sleeps: list[float] = []
    session = FakeSession([FakeResponse(429, headers={"Retry-After": delay})])
    client = WikimediaClient(settings, session=session, sleep=sleeps.append)

    with pytest.raises(ApiError) as exc:
        client.fetch_top(DAY)

    assert exc.value.status == 429
    assert "Retry-After" in str(exc.value)
    assert sleeps == []
    assert len(session.calls) == 1


@pytest.mark.parametrize("value", ["-5", "not-a-number", "nan", "inf", "1e999"])
def test_bad_retry_after_uses_bounded_backoff(settings: Settings, value: str) -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            FakeResponse(429, headers={"Retry-After": value}),
            FakeResponse(200, load_fixture("pageviews_top_2024-01-15.json")),
        ]
    )
    client = WikimediaClient(settings, session=session, sleep=sleeps.append)

    response = client.fetch_top(DAY)

    assert response.items[0].day == "15"
    assert len(session.calls) == 2
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= 2.0


def test_non_object_json_is_rejected_before_caching(settings: Settings) -> None:
    response = FakeResponse(200, content=b"[]")
    client = WikimediaClient(settings, session=FakeSession([response]), sleep=lambda _: None)

    with pytest.raises(WikimediaError, match="shape"):
        client.fetch_top(DAY)

    assert response.closed
    assert not (settings.cache_dir / "pageviews_top" / f"{DAY.isoformat()}.json").exists()


def test_oversized_json_body_is_rejected_without_caching(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "_MAX_JSON_BYTES", 64)
    body = b'{"items": [' + b" " * 100 + b"]}"
    response = FakeResponse(200, content=body)
    client = WikimediaClient(settings, session=FakeSession([response]), sleep=lambda _: None)

    with pytest.raises(WikimediaError, match="Oversized"):
        client.fetch_top(DAY)

    assert response.closed
    assert not (settings.cache_dir / "pageviews_top" / f"{DAY.isoformat()}.json").exists()


def test_error_body_is_not_read_or_leaked_to_logs(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    class _SecretError(FakeResponse):
        def iter_content(self, chunk_size: int) -> Iterator[bytes]:
            del chunk_size
            raise AssertionError("error body must not be streamed")

    settings.contact = "private-contact@example.com"
    response = _SecretError(403, text="private-token leaked")
    client = WikimediaClient(settings, session=FakeSession([response]), sleep=lambda _: None)

    with caplog.at_level(logging.DEBUG), pytest.raises(ApiError) as exc:
        client.fetch_top(DAY)

    assert response.closed
    assert "private-token" not in str(exc.value)
    assert "private-token" not in caplog.text
    assert "private-contact@example.com" not in caplog.text
    assert not (settings.cache_dir / "pageviews_top" / f"{DAY.isoformat()}.json").exists()


def test_retryable_error_body_is_not_read(settings: Settings) -> None:
    class _SecretError(FakeResponse):
        def iter_content(self, chunk_size: int) -> Iterator[bytes]:
            del chunk_size
            raise AssertionError("error body must not be streamed")

    first = _SecretError(503, text="private-token")
    session = FakeSession([first, FakeResponse(200, load_fixture("pageviews_top_2024-01-15.json"))])
    client = WikimediaClient(settings, session=session, sleep=lambda _: None)

    assert client.fetch_top(DAY).items[0].day == "15"
    assert first.closed
    assert len(session.calls) == 2


@pytest.mark.parametrize(
    "cached",
    [
        '{"items": [',
        "[]",
        '{"items": [], "private": "do-not-log"}',
    ],
)
def test_bad_cached_content_is_refetched_and_replaced(
    settings: Settings, cached: str, caplog: pytest.LogCaptureFixture
) -> None:
    cache = settings.cache_dir / "pageviews_top" / f"{DAY.isoformat()}.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(cached, encoding="utf-8")
    payload = load_fixture("pageviews_top_2024-01-15.json")
    session = FakeSession([FakeResponse(200, payload)])
    client = WikimediaClient(settings, session=session, sleep=lambda _: None)

    with caplog.at_level(logging.WARNING, logger="wikipulse.client"):
        result = client.fetch_top(DAY)

    assert result.items[0].day == "15"
    assert len(session.calls) == 1
    assert json.loads(cache.read_text(encoding="utf-8")) == payload
    assert "do-not-log" not in caplog.text


def test_oversized_cache_is_refetched(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "_MAX_JSON_BYTES", 64)
    cache = settings.cache_dir / "custom.json"
    cache.parent.mkdir(parents=True)
    cache.write_text('{"value": "' + "x" * 100 + '"}', encoding="utf-8")
    session = FakeSession([FakeResponse(200, {"ok": True})])
    client = WikimediaClient(settings, session=session, sleep=lambda _: None)

    assert client.get_json("https://example.org/data", cache) == {"ok": True}
    assert len(session.calls) == 1
    assert json.loads(cache.read_text(encoding="utf-8")) == {"ok": True}


def test_invalid_network_payload_is_not_cached_or_written_over_valid_cache(
    settings: Settings,
) -> None:
    cache = settings.cache_dir / "pageviews_top" / f"{DAY.isoformat()}.json"
    first_client = WikimediaClient(
        settings,
        session=FakeSession([FakeResponse(200, {"items": []})]),
        sleep=lambda _: None,
    )

    with pytest.raises(ValidationError):
        first_client.fetch_top(DAY)
    assert not cache.exists()

    valid = load_fixture("pageviews_top_2024-01-15.json")
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps(valid), encoding="utf-8")
    second_client = WikimediaClient(
        settings,
        session=FakeSession([FakeResponse(200, {"items": []})]),
        sleep=lambda _: None,
    )

    with pytest.raises(ValidationError):
        second_client.fetch_top(DAY, force=True)

    assert json.loads(cache.read_text(encoding="utf-8")) == valid
    assert sorted(path.name for path in cache.parent.iterdir()) == [cache.name]


def test_interrupted_json_stream_is_retried_and_response_closed(
    settings: Settings,
) -> None:
    sleeps: list[float] = []
    interrupted = _InterruptedResponse(200)
    session = FakeSession(
        [interrupted, FakeResponse(200, load_fixture("pageviews_top_2024-01-15.json"))]
    )
    client = WikimediaClient(settings, session=session, sleep=sleeps.append)

    assert client.fetch_top(DAY).items[0].day == "15"
    assert interrupted.closed
    assert len(session.calls) == 2
    assert len(sleeps) == 1


def test_interrupted_json_stream_exhausts_retries_without_caching(
    settings: Settings,
) -> None:
    settings.max_retries = 1
    sleeps: list[float] = []
    first, second = _InterruptedResponse(200), _InterruptedResponse(200)
    client = WikimediaClient(settings, session=FakeSession([first, second]), sleep=sleeps.append)

    with pytest.raises(ApiError) as exc:
        client.fetch_top(DAY)

    assert exc.value.status is None
    assert first.closed
    assert second.closed
    assert len(sleeps) == 1
    assert not (settings.cache_dir / "pageviews_top" / f"{DAY.isoformat()}.json").exists()


def test_cross_origin_redirect_is_rejected_and_closed(settings: Settings) -> None:
    response = FakeResponse(302, headers={"Location": "https://evil.example/steal"})
    session = FakeSession([response])
    client = WikimediaClient(settings, session=session, sleep=lambda _: None)

    with pytest.raises(ApiError, match="origin") as exc:
        client.fetch_top(DAY)

    assert exc.value.status == 302
    assert response.closed
    assert len(session.calls) == 1


def test_same_origin_redirect_is_followed(settings: Settings) -> None:
    first = FakeResponse(301, headers={"location": "/api/rest_v1/moved"})
    session = FakeSession([first, FakeResponse(200, load_fixture("pageviews_top_2024-01-15.json"))])
    client = WikimediaClient(settings, session=session, sleep=lambda _: None)

    assert client.fetch_top(DAY).items[0].day == "15"
    assert first.closed
    assert len(session.calls) == 2
    assert session.calls[1][0] == "https://wikimedia.org/api/rest_v1/moved"


def test_download_checksum_mismatch_preserves_destination(
    settings: Settings, tmp_path: Path
) -> None:
    destination = tmp_path / "dump.gz"
    destination.write_bytes(b"existing")
    response = FakeResponse(200, content=b"replacement")
    client = WikimediaClient(settings, session=FakeSession([response]), sleep=lambda _: None)

    with pytest.raises(WikimediaError, match="Checksum mismatch"):
        client.download(
            "https://dumps.example.org/dump.gz",
            destination,
            max_bytes=100,
            md5="0" * 32,
        )

    assert response.closed
    assert destination.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [destination]


def test_download_oversized_body_preserves_destination(settings: Settings, tmp_path: Path) -> None:
    destination = tmp_path / "dump.gz"
    destination.write_bytes(b"existing")
    response = FakeResponse(200, content=b"x" * 20)
    client = WikimediaClient(settings, session=FakeSession([response]), sleep=lambda _: None)

    with pytest.raises(WikimediaError, match="Oversized"):
        client.download("https://dumps.example.org/dump.gz", destination, max_bytes=5)

    assert response.closed
    assert destination.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [destination]


def test_download_interrupted_transfer_preserves_destination(
    settings: Settings, tmp_path: Path
) -> None:
    settings.max_retries = 0
    destination = tmp_path / "dump.gz"
    destination.write_bytes(b"existing")
    response = _InterruptedResponse(200)
    client = WikimediaClient(settings, session=FakeSession([response]), sleep=lambda _: None)

    with pytest.raises(ApiError):
        client.download("https://dumps.example.org/dump.gz", destination, max_bytes=100)

    assert response.closed
    assert destination.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [destination]


def test_download_retries_interrupted_transfer_then_replaces_destination(
    settings: Settings, tmp_path: Path
) -> None:
    settings.max_retries = 1
    sleeps: list[float] = []
    destination = tmp_path / "dump.gz"
    destination.write_bytes(b"old")
    first = _InterruptedResponse(200)
    blob = b"new complete content"
    second = FakeResponse(200, content=blob)
    session = FakeSession([first, second])
    client = WikimediaClient(settings, session=session, sleep=sleeps.append)

    written = client.download(
        "https://dumps.example.org/dump.gz",
        destination,
        max_bytes=len(blob),
        md5=hashlib.md5(blob, usedforsecurity=False).hexdigest(),
    )

    assert written == len(blob)
    assert first.closed
    assert second.closed
    assert destination.read_bytes() == blob
    assert sorted(path.name for path in tmp_path.iterdir()) == [destination.name]
    assert len(sleeps) == 1
