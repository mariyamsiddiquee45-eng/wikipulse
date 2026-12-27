"""Local-only human review of archived spikes; never part of the public dashboard."""

import json
import logging
import secrets
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from typing import Any, Literal, cast
from urllib.parse import urlencode

import duckdb

from wikipulse.filters import article_url
from wikipulse.labels import LABELS, LabelRow, append_label, label_counts, load_labels

_STATIC = Path(__file__).with_name("studio")
_FILES = {
    "/": ("index.html", "text/html"),
    "/studio.css": ("studio.css", "text/css"),
    "/studio.js": ("studio.js", "text/javascript"),
}


class ReviewConflict(Exception):
    """The displayed decision is no longer safe to apply."""


@dataclass(frozen=True)
class _Decision:
    spike_id: str
    action: str
    note: str
    offset: int


def _stamp(path: Path) -> tuple[int, int, int]:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return 0, 0, 0
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _evidence(db_path: Path, spike_id: str) -> dict[str, Any]:
    # Close between decisions so a long review session doesn't lock out the daily job.
    with duckdb.connect(str(db_path), read_only=True) as connection:
        row = connection.execute(
            """
            SELECT s.article, s.day, s.views, s.baseline, m.title, m.description, m.summary
            FROM spikes s LEFT JOIN article_meta m USING (article) WHERE s.spike_id = ?
            """,
            [spike_id],
        ).fetchone()
        if row is None:
            raise ReviewConflict("The archive changed. Restart the labeling site.")
        article, day, views, baseline, title, description, summary = row
        history = connection.execute(
            """
            SELECT day, views FROM article_daily WHERE article = ? AND day BETWEEN ? AND ?
            ORDER BY day
            """,
            [article, day - timedelta(days=28), day + timedelta(days=7)],
        ).fetchall()
    name = article.replace("_", " ")
    after = day - timedelta(days=3)
    before = day + timedelta(days=2)
    return {
        "id": spike_id,
        "article": name,
        "day": day.isoformat(),
        "views": views,
        "baseline": baseline,
        "title": title,
        "description": description,
        "summary": summary,
        "wiki": article_url(article),
        "source": article_url(title or article),
        "news": "https://www.google.com/search?"
        + urlencode({"q": f'"{name}" after:{after} before:{before}', "tbm": "nws"}),
        "history": {d.isoformat(): count for d, count in history},
    }


class Review:
    """One shared, versioned queue. Only decisions made here can be undone."""

    def __init__(self, db_path: Path, path: Path, labeler: str) -> None:
        self.db_path = db_path
        self.path = path
        self.labeler = labeler
        self.stamp = _stamp(path)
        labels = load_labels(path)
        self.counts = label_counts(labels.values())
        # Interleave dates and traffic levels rather than exhausting a single news day.
        with duckdb.connect(str(db_path), read_only=True) as connection:
            rows = connection.execute(
                """
                SELECT spike_id FROM spikes
                WHERE spike_id NOT IN (SELECT unnest(?::VARCHAR[]))
                ORDER BY row_number() OVER (
                    PARTITION BY day, CASE WHEN baseline < 1000 THEN 1
                        WHEN baseline < 10000 THEN 2 ELSE 3 END
                    ORDER BY md5(spike_id)
                ), md5(spike_id)
                """,
                [list(labels)],
            ).fetchall()
        self.pending = deque(row[0] for row in rows)
        self.skipped: list[str] = []
        self.history: list[_Decision] = []
        self.saved = 0
        self.revision = secrets.token_hex(12)
        self.note = ""

    def state(self) -> dict[str, Any]:
        """Return the current item without consuming it on refresh."""
        return {
            "revision": self.revision,
            "item": _evidence(self.db_path, self.pending[0]) if self.pending else None,
            "remaining": len(self.pending),
            "skipped": len(self.skipped),
            "saved": self.saved,
            "counts": self.counts,
            "undo": bool(self.history),
            "note": self.note,
        }

    def decide(self, revision: str, action: str, note: str = "") -> None:
        """Commit a single human decision, refusing stale tabs and external CSV changes."""
        if revision != self.revision:
            raise ReviewConflict("This card has changed. Reload before continuing.")
        if self.stamp != _stamp(self.path):
            raise ReviewConflict("The labels file changed elsewhere. Restart the labeling site.")
        if len(note) > 500 or "\x00" in note:
            raise ValueError("Use at most 500 characters for the note.")
        if action == "undo" and self.history:
            last = self.history[-1]
            if last.action == "skip":
                self.skipped.pop()
            else:
                # The offset predates our append, never an earlier human's row.
                with self.path.open("r+b") as handle:
                    handle.truncate(last.offset)
                self.counts[last.action] -= 1
                self.saved -= 1
            self.history.pop()
            self.pending.appendleft(last.spike_id)
            self.note = last.note
        elif action == "revisit" and not self.pending and self.skipped:
            self.pending.extend(self.skipped)
            self.skipped.clear()
            self.history.clear()
            self.note = ""
        elif self.pending and (action in LABELS or action == "skip"):
            spike_id = self.pending[0]
            if action == "skip":
                self.skipped.append(spike_id)
            else:
                with duckdb.connect(str(self.db_path), read_only=True) as connection:
                    row = connection.execute(
                        "SELECT article, day FROM spikes WHERE spike_id = ?", [spike_id]
                    ).fetchone()
                if row is None:
                    raise ReviewConflict("The archive changed. Restart the labeling site.")
                append_label(
                    self.path,
                    LabelRow(
                        spike_id=spike_id,
                        article=row[0],
                        date=row[1],
                        label=cast(Literal["event", "recurring", "noise"], action),
                        labeler=self.labeler,
                        labeled_at=datetime.now(UTC).replace(tzinfo=None),
                        note=note.strip(),
                    ),
                )
                self.counts[action] = self.counts.get(action, 0) + 1
                self.saved += 1
            self.history.append(_Decision(spike_id, action, note, self.stamp[2]))
            self.pending.popleft()
            self.note = ""
        else:
            raise ValueError("That action is not available.")
        self.stamp = _stamp(self.path)
        self.revision = secrets.token_hex(12)


def serve(review: Review, port: int) -> None:
    """Serve the labeling workflow only on the local machine."""
    host = f"127.0.0.1:{port}"
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, content: bytes, mime: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", f"{mime}; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(content)

        def _api(self, payload: bytes | None = None) -> None:
            try:
                with lock:
                    if payload is not None:
                        body = json.loads(payload)
                        if not isinstance(body, dict) or not all(
                            isinstance(body.get(key), str) for key in ("revision", "action", "note")
                        ):
                            raise ValueError("Invalid decision.")
                        review.decide(body["revision"], body["action"], body["note"])
                    result = json.dumps(review.state(), allow_nan=False)
            except ReviewConflict as exc:
                self._send(str(exc).encode(), "text/plain", 409)
            except ValueError as exc:
                self._send(str(exc).encode(), "text/plain", 400)
            except (OSError, duckdb.Error):
                logging.exception("Unable to access local review data")
                self._send(
                    b"Cannot access local data. Reload to check saved progress.", "text/plain", 503
                )
            else:
                self._send(result.encode(), "application/json")

        def do_GET(self) -> None:
            if self.headers.get("Host") != host:
                self.send_error(403)
            elif self.path == "/api/review":
                self._api()
            elif self.path in _FILES:
                name, mime = _FILES[self.path]
                self._send((_STATIC / name).read_bytes(), mime)
            elif self.path == "/favicon.ico":
                self._send(b"", "image/x-icon", 204)
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            if (
                self.path != "/api/review"
                or self.headers.get("Host") != host
                or self.headers.get("Origin") != f"http://{host}"
                or self.headers.get_content_type() != "application/json"
            ):
                self.send_error(403)
                return
            size = self.headers.get("Content-Length", "")
            if not size.isdecimal() or len(size) > 4 or not 0 < int(size) <= 4096:
                self.send_error(400)
                return
            self._api(self.rfile.read(int(size)))

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        logging.info("Label studio: http://%s/ | Saving to %s", host, review.path)
        server.serve_forever()
