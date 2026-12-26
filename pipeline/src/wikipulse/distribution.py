"""Build an offline hosting kit from a verified release. Never contact a cloud account."""

import argparse
import hashlib
import json
import logging
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse

from wikipulse import releases

logger = logging.getLogger(__name__)
_HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _origin(value: str) -> str:
    url = urlparse(value)
    if value != f"{url.scheme}://{url.netloc}" or url.username or url.password:
        raise ValueError("Expected a data origin without paths or credentials")
    if url.scheme == "https" and _HOST.fullmatch(url.netloc):
        return value
    if url.scheme == "http" and url.hostname == "127.0.0.1" and url.port:
        return value
    raise ValueError("Use an HTTPS data domain or a loopback preview")


def prepare(source: Path, output: Path, origin: str) -> Path:
    """Keep the app small; version data and generated route metadata as a unit in R2."""
    origin = _origin(origin)
    source = source.resolve(strict=True)
    if output.resolve().is_relative_to(source):
        raise ValueError("Build outside the release")
    releases.verify(source)
    digest = hashlib.sha256()
    digest.update(origin.encode())
    files = []
    for item in sorted(source.rglob("*")):
        if item.is_symlink():
            raise ValueError("Symlink inside public release")
        if not item.is_file():
            continue
        path = item.relative_to(source)
        with item.open("rb") as stream:
            digest.update(
                str(path).encode() + b"\0" + hashlib.file_digest(stream, "sha256").digest()
            )
        files.append(path)
    version = digest.hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    final = output / version
    if final.exists():
        raise FileExistsError(final)
    with TemporaryDirectory(dir=output) as work:
        kit = Path(work) / "kit"
        app = kit / "frontend"
        objects = kit / "objects" / version
        for path in files:
            # Private source, credentials, databases and training material are never inputs.
            base = objects if path.parts[0] in {"data", "e", "a", "d"} else app
            dest = base / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / path, dest)
        headers = []
        for line in (app / "_headers").read_text().splitlines():
            if line and not line[0].isspace():
                if line == "/*":
                    continue
                break
            if line.strip():
                name, value = line.strip().split(": ", 1)
                headers.append({"key": name, "value": value})
        (app / "_headers").unlink()
        prefix = f"{origin}/{version}"
        config = {
            "framework": None,
            "buildCommand": None,
            "cleanUrls": True,
            "headers": [{"source": "/(.*)", "headers": headers}],
            "rewrites": [
                {"source": "/data/:path*", "destination": prefix + "/data/:path*"},
                *[
                    {"source": f"/{kind}/:id", "destination": f"{prefix}/{kind}/:id/index.html"}
                    for kind in ("a", "d", "e")
                ],
                {"source": "/(.*)", "destination": "/index.html"},
            ],
        }
        (app / "vercel.json").write_text(json.dumps(config, indent=2))
        (kit / "version.json").write_text(
            json.dumps({"version": version, "origin": origin, "files": len(files)})
        )
        kit.rename(final)
    return final


def tunnel(host: str, port: int) -> str:
    """Prepare a public, loopback-only HTTP origin; no data root or private monitor."""
    if not _HOST.fullmatch(host) or not 1024 <= port <= 65535:
        raise ValueError("Invalid hostname or port")
    return (
        f"ingress:\n  - hostname: {host}\n    service: http://127.0.0.1:{port}\n"
        "  - service: http_status:404\n"
    )


def main() -> None:
    """Prepare files locally; leave all uploads and tunnel activation to the operator."""
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--tunnel-host")
    parser.add_argument("--port", type=int, default=4180)
    args = parser.parse_args()
    config = tunnel(args.tunnel_host, args.port) if args.tunnel_host else None
    kit = prepare(args.release, args.output, args.origin)
    if config:
        (kit / "ingress.yml").write_text(config)
    logger.info("Offline kit: %s", kit)


if __name__ == "__main__":
    main()
