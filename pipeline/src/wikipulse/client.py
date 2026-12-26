"""Sequential, cached Wikimedia API client with bounded retries."""

import hashlib
import json
import logging
import math
import random
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import quote, urljoin, urlsplit

import requests

from wikipulse import __version__
from wikipulse.config import Settings
from wikipulse.models import ArticleResponse, EditedResponse, Summary, TopResponse
from wikipulse.storage import atomic_file

logger = logging.getLogger(__name__)

_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
_REDIRECT_STATUS = frozenset({301, 302, 303, 307, 308})
_PLACEHOLDER_CONTACT = "you@example.com"
_MAX_RETRY_AFTER_SECONDS = 60.0
_MAX_REDIRECTS = 5
_MAX_JSON_BYTES = 16 * 1024 * 1024
_JSON_CHUNK_BYTES = 64 * 1024
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024


def _identity(payload: dict[str, Any]) -> dict[str, Any]:
    return payload


def _header(headers: Mapping[str, str], name: str) -> str | None:
    value = headers.get(name)
    if value is not None:
        return value
    lowered = name.lower()
    for key, candidate in headers.items():
        if key.lower() == lowered:
            return candidate
    return None


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
        raise ValueError("Invalid HTTP origin")
    default_port = 443 if parts.scheme == "https" else 80
    return parts.scheme, parts.hostname, parts.port if parts.port is not None else default_port


class HttpResponse(Protocol):
    """The response surface the client uses; requests.Response satisfies it."""

    status_code: int
    headers: Mapping[str, str]

    def iter_content(self, chunk_size: int) -> Iterator[bytes]: ...

    def close(self) -> None: ...


class HttpSession(Protocol):
    """The session surface the client uses; requests.Session satisfies it."""

    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
        stream: bool = False,
        allow_redirects: bool = False,
    ) -> HttpResponse: ...


class WikimediaError(Exception):
    """Base error for API and cache failures."""


class MissingContactError(WikimediaError):
    """Raised when no contact address is configured for the User-Agent header."""


class ApiError(WikimediaError):
    """A non-retryable API response or an exhausted retry budget."""

    def __init__(self, status: int | None, url: str, detail: str) -> None:
        self.status = status
        self.url = url
        self.detail = detail
        super().__init__(f"HTTP {status} for {url}: {detail}")


class NotFoundError(ApiError):
    """A 404 from Wikimedia, which can mean missing data or a missing page."""


class WikimediaClient:
    """Fetch Wikimedia data sequentially, cache JSON and retry transient errors."""

    def __init__(
        self,
        settings: Settings,
        session: HttpSession | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        random_source: random.Random | None = None,
    ) -> None:
        contact = settings.contact.strip()
        if not contact or contact == _PLACEHOLDER_CONTACT:
            raise MissingContactError(
                "Set WIKIPULSE_CONTACT to a real contact address before making live requests."
            )
        self.settings = settings
        self._session: HttpSession = (
            session if session is not None else cast(HttpSession, requests.Session())
        )
        self._sleep = sleep
        self._monotonic = monotonic
        self._random = random_source or random.Random()  # noqa: S311 - jitter only, not security
        self._last_request_at: float | None = None

    @property
    def user_agent(self) -> str:
        return f"WikiPulse/{__version__} ({self.settings.contact})"

    def fetch_top(self, day: date, force: bool = False) -> TopResponse:
        """Return the top 1000 articles for one completed day."""
        url = (
            f"{self.settings.pageviews_base_url.rstrip('/')}"
            f"/metrics/pageviews/top/en.wikipedia/all-access/{day:%Y/%m/%d}"
        )
        path = self.settings.cache_dir / "pageviews_top" / f"{day.isoformat()}.json"
        return self._get_json(url, path, TopResponse.model_validate, force=force)

    def fetch_article_daily(
        self, article: str, start: date, end: date, force: bool = False
    ) -> ArticleResponse:
        """Return user-agent daily views for one article and date range."""
        if start > end:
            raise ValueError("start must not be after end")
        encoded = quote(article, safe="")
        url = (
            f"{self.settings.pageviews_base_url.rstrip('/')}"
            f"/metrics/pageviews/per-article/en.wikipedia/all-access/user/{encoded}"
            f"/daily/{start:%Y%m%d}/{end:%Y%m%d}"
        )
        key = hashlib.sha256(
            f"{article}|{start.isoformat()}|{end.isoformat()}".encode()
        ).hexdigest()
        path = self.settings.cache_dir / "pageviews_article" / f"{key}.json"
        try:
            return self._get_json(url, path, ArticleResponse.model_validate, force=force)
        except NotFoundError:
            logger.info("No pageview history for %s between %s and %s", article, start, end)
            return ArticleResponse(items=[])

    def fetch_edited(self, day: date, force: bool = False) -> EditedResponse:
        """Return the top 100 edited content pages for one completed day."""
        url = (
            f"{self.settings.pageviews_base_url.rstrip('/')}"
            f"/metrics/edited-pages/top-by-edits/en.wikipedia/all-editor-types/content/{day:%Y/%m/%d}"
        )
        path = self.settings.cache_dir / "edited_pages" / f"{day.isoformat()}.json"
        try:
            return self._get_json(url, path, EditedResponse.model_validate, force=force)
        except NotFoundError:
            logger.info("No edit analytics for %s", day)
            return EditedResponse(items=[])

    def fetch_summary(self, article: str, force: bool = False) -> Summary:
        """Return the plain-text summary for an article; raises NotFoundError for a missing page."""
        encoded = quote(article, safe="")
        url = f"{self.settings.summary_base_url.rstrip('/')}/page/summary/{encoded}"
        key = hashlib.sha256(article.encode()).hexdigest()
        path = self.settings.cache_dir / "summaries" / f"{key}.json"
        return self._get_json(
            url,
            path,
            Summary.model_validate,
            max_age=timedelta(days=30) if not force else None,
            force=force,
        )

    def get_json(
        self,
        url: str,
        cache_path: Path,
        max_age: timedelta | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Return cached JSON when fresh, otherwise fetch and cache it atomically."""
        return self._get_json(url, cache_path, _identity, max_age=max_age, force=force)

    def _get_json[T](
        self,
        url: str,
        cache_path: Path,
        parse: Callable[[dict[str, Any]], T],
        max_age: timedelta | None = None,
        force: bool = False,
    ) -> T:
        if not force and cache_path.exists():
            try:
                modified = datetime.fromtimestamp(cache_path.stat().st_mtime, UTC)
            except OSError:
                modified = None
            if modified is not None and (
                max_age is None or datetime.now(UTC) - modified <= max_age
            ):
                try:
                    return parse(self._read_cache(cache_path))
                except (WikimediaError, ValueError):
                    logger.warning("Ignoring invalid cache file %s", cache_path.name)
        payload = self._request_json(url)
        parsed = parse(payload)
        self._write_cache(cache_path, payload)
        return parsed

    @staticmethod
    def _write_cache(cache_path: Path, payload: dict[str, Any]) -> None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with atomic_file(cache_path) as temporary:
            temporary.write(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode())

    def download(
        self, url: str, destination: Path, *, max_bytes: int, md5: str | None = None
    ) -> int:
        """Stream to a staging file, checking size and checksum, and return bytes written."""

        def save(response: HttpResponse) -> int:
            digest = hashlib.md5(usedforsecurity=False) if md5 is not None else None
            written = 0
            with atomic_file(destination) as output:
                for chunk in response.iter_content(_DOWNLOAD_CHUNK_BYTES):
                    if not chunk:
                        continue
                    if written + len(chunk) > max_bytes:
                        raise WikimediaError(f"Oversized response for {url}")
                    if digest is not None:
                        digest.update(chunk)
                    output.write(chunk)
                    written += len(chunk)
                if digest is not None and digest.hexdigest() != md5:
                    raise WikimediaError(f"Checksum mismatch for {url}")
            return written

        return self._request(url, save, download=True)

    @staticmethod
    def _read_cache(cache_path: Path) -> dict[str, Any]:
        try:
            with cache_path.open("rb") as stream:
                raw = stream.read(_MAX_JSON_BYTES + 1)
        except OSError as exc:
            raise WikimediaError("Unreadable cache file") from exc
        if len(raw) > _MAX_JSON_BYTES:
            raise WikimediaError("Oversized cache file")
        try:
            loaded = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise WikimediaError("Malformed cache file") from exc
        if not isinstance(loaded, dict):
            raise WikimediaError("Cache file does not contain an object")
        return cast(dict[str, Any], loaded)

    def _request_json(self, url: str) -> dict[str, Any]:
        def decode(response: HttpResponse) -> dict[str, Any]:
            body = bytearray()
            for chunk in response.iter_content(_JSON_CHUNK_BYTES):
                if not chunk:
                    continue
                if len(body) + len(chunk) > _MAX_JSON_BYTES:
                    raise WikimediaError(f"Oversized JSON response from {url}")
                body.extend(chunk)
            try:
                payload = json.loads(body)
            except (ValueError, RecursionError) as exc:
                raise WikimediaError(f"Malformed JSON from {url}") from exc
            if not isinstance(payload, dict):
                raise WikimediaError(f"Unexpected JSON shape from {url}")
            return cast(dict[str, Any], payload)

        return self._request(url, decode, download=False)

    def _request[T](self, url: str, read: Callable[[HttpResponse], T], *, download: bool) -> T:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "*/*" if download else "application/json",
        }
        if download:
            headers["Accept-Encoding"] = "identity"
        last_detail = "Request failed"
        for attempt in range(self.settings.max_retries + 1):
            wait: float | None = None
            try:
                response = self._open(url, headers)
                with closing(response):
                    status = response.status_code
                    if status == 200:
                        return read(response)
                    if status == 404:
                        raise NotFoundError(404, url, "Not found")
                    if status in _RETRY_STATUS and attempt < self.settings.max_retries:
                        retry_after = self._retry_after_seconds(
                            _header(response.headers, "Retry-After")
                        )
                        if retry_after is not None and retry_after > _MAX_RETRY_AFTER_SECONDS:
                            raise ApiError(status, url, "Retry-After exceeds maximum delay")
                        wait = self._backoff_seconds(attempt, retry_after)
                        last_detail = f"HTTP {status}"
                    else:
                        raise ApiError(status, url, f"HTTP {status}")
            except requests.RequestException as exc:
                last_detail = type(exc).__name__
                if attempt == self.settings.max_retries:
                    raise ApiError(None, url, last_detail) from exc
                wait = self._backoff_seconds(attempt, None)
            if wait is not None:
                self._sleep(wait)
                continue
        raise ApiError(None, url, last_detail)

    def _open(self, url: str, headers: Mapping[str, str]) -> HttpResponse:
        current = url
        for _ in range(_MAX_REDIRECTS + 1):
            self._throttle()
            response = self._session.get(
                current,
                headers=headers,
                timeout=self.settings.request_timeout_seconds,
                stream=True,
                allow_redirects=False,
            )
            self._last_request_at = self._monotonic()
            if response.status_code not in _REDIRECT_STATUS:
                return response
            status = response.status_code
            location = _header(response.headers, "Location")
            response.close()
            if not location:
                raise ApiError(status, current, "Redirect without a location")
            try:
                target = urljoin(current, location)
                allowed = _origin(url) == _origin(target)
            except ValueError:
                raise ApiError(status, url, "Invalid redirect origin") from None
            if not allowed:
                raise ApiError(status, url, "Redirect outside the requested origin")
            current = target
        raise ApiError(None, url, "Too many redirects")

    def _throttle(self) -> None:
        if self._last_request_at is None:
            return
        wait = self.settings.request_delay_seconds - (self._monotonic() - self._last_request_at)
        if wait > 0:
            self._sleep(wait)

    def _backoff_seconds(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return retry_after
        base: float = min(30.0, 1.0 * (2**attempt))
        return base + float(self._random.uniform(0, 1))

    @staticmethod
    def _retry_after_seconds(value: str | None) -> float | None:
        if value is None:
            return None
        try:
            seconds = float(value.strip())
        except ValueError:
            try:
                retry = parsedate_to_datetime(value)
                seconds = (retry - datetime.now(UTC)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                return None
        if not math.isfinite(seconds) or seconds < 0:
            return None
        return seconds
