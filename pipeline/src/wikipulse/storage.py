"""Atomic file updates within one local filesystem."""

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import mkstemp
from typing import IO


@contextmanager
def atomic_file(path: Path, *, freeze: bool = False) -> Generator[IO[bytes]]:
    """Commit only a complete write. Frozen issues must never overwrite a winner."""
    descriptor, name = mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            yield stream
            if freeze:
                stream.flush()
                os.fchmod(stream.fileno(), 0o400)
                os.fsync(stream.fileno())
        if freeze:
            os.link(name, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        else:
            os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    if freeze:
        os.unlink(name)
