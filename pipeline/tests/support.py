"""Test support: recorded fixtures and a fake HTTP transport."""

import json
from collections.abc import Iterator, Mapping, Sequence
from io import BytesIO
from pathlib import Path
from typing import Any, cast

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict[str, Any]:
    loaded = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return cast(dict[str, Any], loaded)


class FakeResponse:
    """Minimal stand-in for requests.Response."""

    def __init__(
        self,
        status_code: int,
        payload: object | None = None,
        text: str = "",
        headers: Mapping[str, str] | None = None,
        *,
        content: bytes = b"",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.headers = headers or {}
        self.closed = False
        if content:
            body = content
        elif payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
        else:
            body = text.encode()
        self._stream = BytesIO(body)

    def iter_content(self, chunk_size: int) -> Iterator[bytes]:
        """Read the queued binary response as a stream."""
        while chunk := self._stream.read(chunk_size):
            yield chunk

    def close(self) -> None:
        """Release the response stream."""
        self.closed = True
        self._stream.close()

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no JSON payload")
        return self._payload


class FakeSession:
    """Return queued responses and record every request."""

    def __init__(self, responses: Sequence[FakeResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, Mapping[str, str]]] = []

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
        if not self._responses:
            raise AssertionError(f"unexpected request to {url}")
        return self._responses.pop(0)
