"""Download and verify pinned CPU benchmark weights from Hugging Face."""

import hashlib
import tempfile
from collections.abc import Mapping
from pathlib import Path

import requests

from wikipulse.config import Settings

WEIGHTS: dict[str, tuple[str, str, str, str]] = {
    "chronos": (
        "amazon/chronos-bolt-tiny",
        "b2a474ce261ca45f27a2113e01fc731cf34f9095",
        "278f0086733031635fb1c861cb01c1bad6477420c7fcb19381a2993e335785e0",
        "75068728d376d2bec670379eeef4bfb4d24c0cfe24d957451f8d19b447030a32",
    ),
    "timesfm": (
        "google/timesfm-2.5-200m-pytorch",
        "1d952420fba87f3c6dee4f240de0f1a0fbc790e3",
        "cd3315b760d5cc7e278d7afdf41b897031ced888fc6c115bd9b3ac0ea2c47408",
        "2f776efe6245e42b24bc4153ffdf61810140210e4bd3b01fb21f7aa779ab6ce8",
    ),
}

_TIMEOUT = (10.0, 120.0)
_CHUNK = 1024 * 1024


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _write_revision(path: Path, revision: str) -> None:
    if path.exists():
        if path.read_text(encoding="utf-8").strip() != revision:
            raise ValueError(f"Unexpected revision in {path}; remove it and try again")
        return
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}-") as staging:
        temp = Path(staging) / path.name
        temp.write_text(revision + "\n", encoding="utf-8")
        temp.replace(path)


def _download(url: str, target: Path, expected: str) -> None:
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=f".{target.name}-") as staging:
        temp = Path(staging) / target.name
        with (
            requests.get(url, stream=True, timeout=_TIMEOUT) as response,
            temp.open("wb") as stream,
        ):
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=_CHUNK):
                stream.write(chunk)
        if _sha256(temp) != expected:
            raise ValueError(f"Invalid downloaded SHA-256 for {target.name}")
        temp.replace(target)


def prepare(root: Path) -> None:
    """Ensure ``root`` holds the pinned, checksum-verified benchmark weights."""
    for name, (repo, revision, config_sha256, safetensors_sha256) in WEIGHTS.items():
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True)
        _write_revision(directory / "REVISION", revision)
        files: Mapping[str, str] = {
            "config.json": config_sha256,
            "model.safetensors": safetensors_sha256,
        }
        for filename, expected in files.items():
            target = directory / filename
            if target.exists():
                if _sha256(target) != expected:
                    raise ValueError(f"Invalid SHA-256 for {target}; remove it and try again")
                continue
            _download(
                f"https://huggingface.co/{repo}/resolve/{revision}/{filename}",
                target,
                expected,
            )


if __name__ == "__main__":
    prepare(Settings().data_dir / "lab" / "weights")
