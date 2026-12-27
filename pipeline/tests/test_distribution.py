import bz2
import gzip
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from tests.support import FakeResponse, FakeSession
from tests.test_releases import _make_dist
from wikipulse import distribution, mirror, releases
from wikipulse.client import WikimediaClient
from wikipulse.config import Settings


def test_split_package_only_from_validated_content(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    route = dist / "d/2026-12-01/index.html"
    route.parent.mkdir(parents=True)
    route.write_text("<title>December</title>")
    target = tmp_path / "out"
    kit = distribution.prepare(dist, target, "https://data.example.org")
    app = kit / "frontend"
    objects = kit / "objects" / kit.name
    assert (objects / route.relative_to(dist)).read_bytes() == route.read_bytes()
    assert (objects / "data/manifest.json").read_bytes() == (
        dist / "data/manifest.json"
    ).read_bytes()
    assert not (app / "data").exists()
    config = json.loads((app / "vercel.json").read_bytes())
    assert (
        config["rewrites"][0]["destination"] == f"https://data.example.org/{kit.name}/data/:path*"
    )
    assert config["headers"][0]["headers"][0]["value"] == "nosniff"
    assert distribution.tunnel("news.example.org", 4180).endswith("  - service: http_status:404\n")
    with pytest.raises(ValueError, match="Invalid hostname"):
        distribution.tunnel("user.example.org\nfoo: x", 4180)
    (dist / "data/status.json").write_text("{}")
    with pytest.raises(releases.ReleaseError):
        distribution.prepare(dist, target, "https://data.example.org")
    assert list(target.iterdir()) == [kit]


@pytest.mark.parametrize(
    "bad",
    [
        "http://data.example.org",
        "https://user:pass@site.org",
        "https://data.org/x",
        "https://site.org?x=1",
    ],
)
def test_origin_must_be_a_clean_https_origin_or_loopback(bad: str) -> None:
    with pytest.raises(ValueError, match=r"origin|HTTPS"):
        distribution._origin(bad)


def test_packaging_refuses_private_material_even_with_valid_data_manifest(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path)
    private = dist / "data/operations/notified.json"
    private.parent.mkdir()
    private.write_text("{}")
    with pytest.raises(releases.ReleaseError, match="Unexpected public file"):
        distribution.prepare(dist, tmp_path / "out", "https://data.example.org")
    assert not (tmp_path / "out").exists()


def test_daily_mirror_rejects_truncation_and_resumes(settings: Settings, tmp_path: Path) -> None:
    day = date(2015, 7, 1)
    folder = tmp_path / str(day)
    compressed = bz2.compress(b"en.wikipedia Earth 1 desktop 3 A3\n")
    session = FakeSession([FakeResponse(200, content=b) for b in (compressed[:-3], compressed)])
    client = WikimediaClient(settings, session=session)
    with pytest.raises(EOFError):
        mirror._fetch(client, tmp_path, folder, day)
    assert not (folder / "complete.json").exists()
    assert mirror._fetch(client, tmp_path, folder, day)
    assert mirror._fetch(client, tmp_path, folder, day)
    assert (folder / "pageviews-20150701-user.bz2").read_bytes() == compressed
    assert len(session.calls) == 2


def test_desktop_mirror_persists_each_hour(settings: Settings, tmp_path: Path) -> None:
    day = date(2007, 12, 9)
    folder = tmp_path / str(day)
    rows = [gzip.compress(f"en Page {hour} 0\n".encode()) for hour in [18, 19]]
    index = "".join(
        f"{hashlib.md5(raw, usedforsecurity=False).hexdigest()}  pagecounts-20071209-{i}0000.gz\n"
        for i, raw in enumerate(rows, 18)
    ).encode()
    session = FakeSession([FakeResponse(200, content=b) for b in [index, *rows]])
    client = WikimediaClient(settings, session=session)
    assert not mirror._fetch(client, tmp_path, folder, day)
    assert not (folder / "complete.json").exists()
    assert mirror._fetch(client, tmp_path, folder, day)
    assert len(session.calls) == 3
    assert sorted(p.read_bytes() for p in folder.glob("*.gz")) == sorted(rows)
