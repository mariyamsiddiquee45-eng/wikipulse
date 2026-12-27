"""Rebuild the local historical panel: from pipeline/ run python -m wikipulse.panel."""

import hashlib
import json
import logging
import re
import shutil
import tempfile
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import batched
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import requests

from wikipulse.config import Settings
from wikipulse.filters import is_article_title, normalize_title

START = date(2015, 7, 1)
END = date(2017, 9, 10)
DAYS = (END - START).days + 1
PREFIX_DAYS = 90
COHORT_SIZE = 5000
_SUFFIX = "_en.wikipedia.org_all-access_all-agents"
_ARCHIVE = "kaggle_web_traffic_dataset_with_missing_values.zip"
_ZENODO = f"https://zenodo.org/api/records/4656080/files/{_ARCHIVE}/content"
_MIRROR = (
    "https://huggingface.co/datasets/mitansh77/web-traffic-time-series-forecasting/"
    "resolve/2728f903a9fb30b2fbf1f1444ba031e88890d93a/default/train/0000.parquet"
)


@dataclass(frozen=True)
class _Source:
    name: str
    url: str
    sha256: str
    size: int
    offset: int = 0


_COUNTS = _Source(
    _ARCHIVE, _ZENODO, "44e10fc187475f673e2aac837f5f54cf32333fed25222d006f287355ec8699a9", 145485324
)
# Contiguous Parquet row groups 37-42 and 109-113 contain the English all-access blocks.
_INDEX = (
    _Source(
        "panel.footer",
        _MIRROR,
        "dd1d108438da6b9d156c183af815233f9a669f990d1fcb8b68cdf93db98ee932",
        9036303,
        228890619,
    ),
    _Source(
        "panel.37.chunk",
        _MIRROR,
        "20ca070fea10cfce94138b86dcc50c9f34113d5281ffcc5df207a2786c40c255",
        15677227,
        63292332,
    ),
    _Source(
        "panel.109.chunk",
        _MIRROR,
        "0cd0fb01f34a1282f8d46afbdcc13d4ba4dd48e0e6248789696c36d77d6bad69",
        4638338,
        207789137,
    ),
)


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _acquire(directory: Path, source: _Source, timeout: float) -> None:
    path = directory / source.name
    if path.exists():
        if _sha256(path) != source.sha256:
            raise ValueError(f"Invalid cached SHA-256; remove {path} and run again")
        return
    headers = {}
    if source.offset:
        end = source.offset + source.size - 1
        headers["Range"] = f"bytes={source.offset}-{end}"
    with (
        requests.get(source.url, headers=headers, stream=True, timeout=timeout) as response,
        tempfile.TemporaryDirectory(dir=directory) as staging,
    ):
        response.raise_for_status()
        if source.offset and response.status_code != 206:
            raise ValueError("Title mirror did not honor byte range")
        downloaded = Path(staging) / source.name
        digest = hashlib.sha256()
        with downloaded.open("wb") as output:
            for chunk in response.iter_content(1024 * 1024):
                if output.tell() + len(chunk) > source.size:
                    raise ValueError(f"Oversized response for {source.name}")
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != source.sha256:
            raise ValueError(f"Invalid downloaded SHA-256 for {source.name}")
        downloaded.replace(path)


def _index_frame(directory: Path) -> pd.DataFrame:
    dates = [(START + timedelta(days=i)).isoformat() for i in range(PREFIX_DAYS)]
    # A sparse temporary file retains the original column offsets without fetching other groups.
    with tempfile.TemporaryFile(dir=directory) as sparse:
        sparse.write(b"PAR1")
        for source in _INDEX:
            sparse.seek(source.offset)
            with (directory / source.name).open("rb") as chunk:
                shutil.copyfileobj(chunk, sparse)
        sparse.seek(0)
        with pq.ParquetFile(sparse) as parquet:
            table = parquet.read_row_groups(
                [*range(37, 43), *range(109, 114)], columns=["Page", *dates], use_threads=False
            )
            frame: pd.DataFrame = table.to_pandas(use_threads=False)
    return frame.set_index("Page")


def _titles(frame: pd.DataFrame) -> dict[bytes, str]:
    complete = frame.loc[frame.index.str.endswith(_SUFFIX)].dropna()
    complete.index = complete.index.str.removesuffix(_SUFFIX).map(normalize_title)
    unique = complete[~complete.index.duplicated(keep=False) & ~complete.duplicated(keep=False)]
    return {
        ",".join(map(str, row)).encode(): title
        for title, row in zip(unique.index, unique.to_numpy(dtype=np.int64), strict=True)
        if is_article_title(title)
    }


def _integer(match: re.Match[bytes]) -> bytes:
    count = Decimal(match.group().decode("ascii"))
    if count != count.to_integral_value():
        raise ValueError("Unexpected fractional pageview count")
    return str(int(count)).encode()


def _match(lines: Iterable[bytes], names: dict[bytes, str]) -> dict[str, bytes]:
    # Monash labels its rows T1, T2, ... . Match on training data, never on row position.
    matched: dict[str, bytes] = {}
    seen: set[str] = set()
    expected = f"{START} 00-00-00".encode()
    for line in lines:
        if not line.startswith(b"T"):
            continue
        _, stamp, values = line.rstrip().split(b":", 2)
        if stamp != expected:
            raise ValueError("Unexpected timestamp in Monash archive")
        # TSF also writes integer counts in scientific notation.
        if b"e" in values or b"E" in values:
            values = re.sub(rb"\d+(?:\.\d+)?[eE][+-]?\d+", _integer, values)
        prefix = b",".join(values.split(b",", PREFIX_DAYS)[:PREFIX_DAYS])
        title = names.get(prefix)
        if title is None:
            continue
        if values.count(b",") != DAYS - 1:
            raise ValueError(f"Unexpected series length for {title}")
        if title in seen:
            matched.pop(title, None)
        else:
            seen.add(title)
            matched[title] = values
    return matched


def _cohort(matched: dict[str, bytes], size: int) -> dict[str, bytes]:
    if len(matched) < size:
        raise ValueError("Too few uniquely matched pages for requested cohort")

    def rank(title: str) -> tuple[int, str]:
        prefix = matched[title].split(b",", PREFIX_DAYS)[:PREFIX_DAYS]
        return -sum(map(int, prefix)), title

    return {title: matched[title] for title in sorted(matched, key=rank)[:size]}


def _write_panel(path: Path, cohort: dict[str, bytes]) -> dict[str, object]:
    schema = pa.schema([("article", pa.string()), ("day", pa.date32()), ("views", pa.int64())])
    dates = np.datetime64(START) + np.arange(DAYS)
    coverage = np.zeros(DAYS, dtype=np.int64)
    zeros = 0
    with pq.ParquetWriter(path, schema, compression="zstd") as writer:
        for articles in batched(sorted(cohort), 128):
            cells = np.array([cohort[title].split(b",") for title in articles])
            present = cells != b"?"
            coverage += present.sum(axis=0)
            row, col = present.nonzero()
            views = cells[row, col].astype(np.int64)
            if np.any(views < 0):
                raise ValueError("Unexpected negative pageview count")
            zeros += int(np.count_nonzero(views == 0))
            writer.write_table(
                pa.Table.from_arrays(
                    [np.array(articles, dtype=object)[row], dates[col], views], schema=schema
                )
            )
    rows = int(coverage.sum())
    return {
        "articles": len(cohort),
        "days": DAYS,
        "rows": rows,
        "missing": DAYS * len(cohort) - rows,
        "zeros": zeros,
        "least_observed_day": str(dates[coverage.argmin()]),
        "minimum_daily_articles": int(coverage.min()),
        "days_without_observations": dates[coverage == 0].astype(str).tolist(),
        "sha256": _sha256(path),
    }


def acquire_panel(settings: Settings) -> dict[str, object]:
    """Download or reuse pinned inputs and publish the local panel and its provenance."""
    directory = settings.data_dir / "lab"
    directory.mkdir(parents=True, exist_ok=True)
    for source in (_COUNTS, *_INDEX):
        _acquire(directory, source, settings.request_timeout_seconds)
    frame = _index_frame(directory)
    english = frame.index.str.endswith(_SUFFIX)
    names = _titles(frame)
    with ZipFile(directory / _ARCHIVE) as archive, archive.open(Path(_ARCHIVE).stem + ".tsf") as f:
        matched = _match(f, names)
    cohort = _cohort(matched, COHORT_SIZE)
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        parquet = Path(staging) / "panel.parquet"
        metadata = Path(staging) / "panel.json"
        info = {
            **_write_panel(parquet, cohort),
            "source": "Kaggle Wikipedia Web Traffic Daily Dataset (with Missing Values), v3",
            "authors": "Godahewa, Bergmeir, Webb, Hyndman and Montero-Manso (2020)",
            "doi": "https://doi.org/10.5281/zenodo.4656080",
            "license": "CC BY 4.0 https://creativecommons.org/licenses/by/4.0/",
            "upstream": "https://www.kaggle.com/c/web-traffic-time-series-forecasting",
            "title_index": (
                "Kaggle train_1, mitansh77 HF mirror; title identifiers only. "
                "No separate license stated on mirror. Counts come from Monash."
            ),
            "inputs": [asdict(source) for source in (_COUNTS, *_INDEX)],
            "scope": "en.wikipedia.org, all-access, all-agents (not user-only)",
            "start": START.isoformat(),
            "end": END.isoformat(),
            "selection_end": (START + timedelta(days=PREFIX_DAYS - 1)).isoformat(),
            "selection": (
                f"Exclude Main Page and non-article namespaces. Exact complete first {PREFIX_DAYS} "
                "daily counts must uniquely identify a title and a Monash series. Rank by total "
                "in that prefix descending, then title ascending. No later selection or refills."
            ),
            "english_series": int(english.sum()),
            "english_prefix_missing": int(frame.isna().sum(axis=1)[english].sum()),
            "eligible_prefixes": len(names),
            "unique_matches": len(matched),
            "missingness": (
                "Raw '?' cells omitted, not imputed. Observed zeros retained. "
                "Absence cannot distinguish no traffic from unavailable data. "
                "English prefix gaps refer to all source blocks before filtering; "
                "missing and zeros refer to the fixed cohort across all dates."
            ),
            "attribution": (
                "Credit the named authors and source DOI, link CC BY 4.0 and indicate changes: "
                "English cohort selection, article-name matching and conversion to long format "
                "without missing cells. Original competition: Google (2017), Web Traffic "
                "Time Series Forecasting, using Wikimedia pageviews."
            ),
            "limitations": (
                "Competition sampling may depend on later activity; not representative of "
                "all Wikipedia pages. The measured panel favors high initial traffic. "
                "Titles identify historical series, not verified current page IDs."
            ),
            "reproduce": "cd pipeline && .venv/bin/python -m wikipulse.panel",
        }
        metadata.write_text(json.dumps(info, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        parquet.replace(directory / parquet.name)
        metadata.replace(directory / metadata.name)
    return info


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.info("Panel: %s", acquire_panel(Settings()))
