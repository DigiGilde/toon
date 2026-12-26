"""Tests for ingest/shielding.py: what a shielded page of a non-public site
cannot load of its own version."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

import pytest

from toon.constants import AccessBase, AccessPolicy
from toon.ingest import precompress, shielding
from toon.ingest.shielding import Refused
from toon.ingest.store import ContentStore, version_ref
from toon.models.publication import Site

TEAM = AccessPolicy(AccessBase.SITE_TEAM)
FONT = b"@font-face { font-family: Eigen; src: url(%s) format('woff2') }"


@pytest.fixture
def store(tmp_path: Path) -> ContentStore:
    return ContentStore(tmp_path)


def _site(*, sandbox: bool = True) -> Site:
    return Site(id=uuid.uuid4(), sandbox=sandbox)


async def _refused(
    store: ContentStore, files: dict[str, bytes], *, access: AccessPolicy = TEAM, sandbox: bool = True
) -> list[Refused]:
    site, version_id = _site(sandbox=sandbox), uuid.uuid4()
    with store.write_version(site.id, version_id) as writer:
        for rel_path, content in files.items():
            with writer.open_file(rel_path) as target:
                target.write(content)
        precompress.encode_version(writer)
    return await shielding.refused(store, site, access, version_id)


@pytest.mark.parametrize(
    "html",
    [
        b'<script type="module" crossorigin src="/team/site/assets/index-Bx81.js"></script>',
        b"<SCRIPT SRC='./app.js' TYPE='MODULE'></SCRIPT>",
        b"<script type=module src=app.js></script>",
        b'<script\n  type="module"\n  src="app.js"\n></script>',
        b'<link rel="modulepreload" href="/team/site/assets/vendor.js">',
        b'<script type="module">import"./_astro/hoisted.js";</script>',
        b'<script type="module">import{a as b,c}from"../x.js";b()</script>',
        b'<script type="module">const m = await import("/team/site/x.js")',
        b"<script type=module>1</SCRIPT><script type=module src=app.js></script>",
        b'<astro-island uid="1" component-url="/team/site/_astro/Menu.js" client="load"></astro-island>',
    ],
)
async def test_an_own_module_script_is_found(store: ContentStore, html: bytes) -> None:
    assert await _refused(store, {"index.html": b"<!doctype html>" + html}) == [Refused.MODULES]


@pytest.mark.parametrize(
    "html",
    [
        b'<script src="app.js"></script>',
        b'<script type="text/javascript" src="app.js"></script>',
        b'<script data-type="module" src="app.js"></script>',
        # Runs under the shielding: nothing is fetched for it.
        b'<script type="module">document.body.append("hoi")</script><p>import "./x.js"</p>',
        # A CDN sends a CORS header of its own.
        b'<script type="module" src="https://cdn.jsdelivr.net/npm/x/+esm"></script>',
        b'<script type="module" src="//unpkg.com/x"></script>',
        b'<script type="module">import x from "//unpkg.com/x"; import y from "https://unpkg.com/y"</script>',
        b'<link rel="modulepreload" href="https://unpkg.com/x">',
        b'<link rel="stylesheet" href="style.css">',
        b'<link href="style.css">',
        b"<astro-island uid=1></astro-island>",
        b"<script type=module src=app.js",
    ],
)
async def test_what_loads_anyway_is_not_reported(store: ContentStore, html: bytes) -> None:
    assert await _refused(store, {"index.html": html}) == []


@pytest.mark.parametrize("url", [b"fonts/eigen.woff2", b'"/team/site/eigen.woff2"', b"'../eigen.woff2'"])
async def test_an_own_web_font_is_found(store: ContentStore, url: bytes) -> None:
    assert await _refused(store, {"index.html": b"<p>", "css/style.css": FONT % url}) == [Refused.FONTS]
    assert await _refused(store, {"index.html": b"<style>" + FONT % url + b"</style>"}) == [Refused.FONTS]


@pytest.mark.parametrize("url", [b"https://fonts.gstatic.com/x.woff2", b"data:font/woff2;base64,d09GMg"])
async def test_a_font_from_elsewhere_is_not_reported(store: ContentStore, url: bytes) -> None:
    css = FONT % url + b" body { background: url(photo.png) }"
    assert await _refused(store, {"index.html": b"<p>", "style.css": css}) == []


async def test_only_markup_and_stylesheets_are_read(store: ContentStore) -> None:
    tag = b'<script type="module" src="app.js"></script>'
    files = {"index.html": b"<p>", "voorbeeld.txt": tag, "style.css": tag, "app.js": FONT % b"x.woff2"}
    assert await _refused(store, files) == []


async def test_both_are_found_across_pages_and_in_files_kept_compressed(store: ContentStore) -> None:
    filler = b"<p>lorem ipsum</p>" * 200
    files = {
        "a.css": FONT % b"x.woff2" + b"/* lorem ipsum */" * 200,
        "index.html": filler,
        "diep/pagina.HTM": filler + b'<script type="module" src="app.js"></script>',
        "z.html": filler,
    }
    assert await _refused(store, files) == [Refused.MODULES, Refused.FONTS]


async def test_reading_stops_at_the_limits(store: ContentStore, monkeypatch: pytest.MonkeyPatch) -> None:
    tag = b'<script type="module" src="app.js"></script>'
    monkeypatch.setattr(shielding, "MAX_FILE_BYTES", 2000)
    assert await _refused(store, {"index.html": b"<p>" * 1000 + tag}) == []
    assert await _refused(store, {"index.html": tag + b"<p>" * 1000}) == [Refused.MODULES]
    monkeypatch.setattr(shielding, "MAX_VERSION_BYTES", 0)
    assert await _refused(store, {"index.html": tag}) == []


@pytest.mark.parametrize(
    "piece",
    [
        b"<script type=module>",
        b"<script ",
        b"<script a='",
        b"import ",
        b"<script type=module>import ",
        b"@font-face{",
        b"url(",
        b"@font-face{src:url(",
    ],
)
def test_a_hostile_file_costs_no_more_than_its_size(piece: bytes) -> None:
    """Two megabytes of openings without an end. Milliseconds when every byte
    is read once, minutes when each opening scans the rest of the file."""
    text = b"<script type=module>" + piece * (shielding.MAX_FILE_BYTES // len(piece))
    start = time.process_time()
    assert not shielding._loads_own_module(text)
    assert not shielding._loads_own_font(text)
    assert not shielding._loads_own_font(b"@font-face{" + text)
    assert time.process_time() - start < 5


@pytest.mark.parametrize(
    ("access", "sandbox"),
    [(AccessPolicy(AccessBase.PUBLIC), True), (TEAM, False), (AccessPolicy(AccessBase.PUBLIC), False)],
)
async def test_nothing_is_refused_on_a_public_or_an_unshielded_site(
    store: ContentStore, access: AccessPolicy, sandbox: bool
) -> None:
    files = {"index.html": b'<script type="module" src="app.js"></script>'}
    assert await _refused(store, files, access=access, sandbox=sandbox) == []


async def test_a_version_that_cannot_be_read_reports_nothing(
    store: ContentStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone(*_args: object, **_kwargs: object) -> bytes:
        raise FileNotFoundError

    monkeypatch.setattr(shielding, "_read", gone)
    assert await _refused(store, {"index.html": b"<p>"}) == []


def test_every_file_of_a_version_is_listed_once(store: ContentStore) -> None:
    site_id, version_id = uuid.uuid4(), uuid.uuid4()
    with store.write_version(site_id, version_id) as writer:
        for rel_path, content in {"index.html": b"<p>x</p>" * 500, "map/klein.txt": b"x"}.items():
            with writer.open_file(rel_path) as target:
                target.write(content)
        precompress.encode_version(writer)
    ref = version_ref(site_id, version_id)
    assert sorted(store.version_files(ref)) == [
        ("index.html", store.encoded_path(ref, "index.html", "gzip"), True),
        ("map/klein.txt", store.file_path(ref, "map/klein.txt"), False),
    ]
