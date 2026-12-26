"""What the shielding from other sites refuses of a version's own files.

A shielded page of a non-public site cannot load its own module scripts and
web fonts (serving/response.py, `cors_headers`): the page is then blank, or
looks right and does nothing, and only the browser console says why. This
finds those two in the HTML and CSS of a version, so Toon can say it.

It reads the markup and not the scripts. A script that mentions localStorage
may well cope without it, and a warning that is wrong talks an admin into
turning the shielding off for nothing.
"""

from __future__ import annotations

import asyncio
import enum
import re
import uuid
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from toon.constants import AccessPolicy
from toon.ingest.precompress import gunzip
from toon.ingest.store import ContentStore, version_ref
from toon.models.publication import Site

# What is read of one file and of one version at most. A page names its
# scripts and a stylesheet its fonts well within the first; the second bounds
# a version with thousands of pages.
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_VERSION_BYTES = 64 * 1024 * 1024

_HTML = (".html", ".htm")
_CSS = (".css",)

# Bounded repetitions that stop at the next opening bracket: a file of opening
# brackets alone must not make every one of them scan far ahead.
_TAG = re.compile(rb"<(script|link|astro-island)\b([^<>]{0,4000})>", re.IGNORECASE)
_ATTRIBUTE = re.compile(
    rb"""(?<![\w-])(type|rel|src|href|component-url)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", re.IGNORECASE
)
_INLINE_IMPORT = re.compile(rb"""\b(?:import\s{0,10}\(?|from)\s{0,10}["']\.{0,2}/(?!/)""")
_SCRIPT_END = re.compile(rb"</script", re.IGNORECASE)
_FONT_FACE = re.compile(rb"@font-face\s{0,100}\{([^{}]{0,4000})\}", re.IGNORECASE)
_URL = re.compile(rb"""url\(\s{0,100}["']?([^"'()]{1,2000})""", re.IGNORECASE)
_ELSEWHERE = re.compile(rb"\s*(?:[a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)


class Refused(enum.StrEnum):
    MODULES = "modules"
    FONTS = "fonts"


def _own(url: bytes) -> bool:
    """A file of the site itself, as opposed to a CDN or a data: URL."""
    return _ELSEWHERE.match(url) is None


def _loads_own_module(html: bytes) -> bool:
    position = 0
    while tag := _TAG.search(html, position):
        position = tag.end()
        attributes = {
            name.lower(): double or single or bare
            for name, double, single, bare in _ATTRIBUTE.findall(tag[2])
        }
        name = tag[1].lower()
        url = None
        if name == b"astro-island":
            url = attributes.get(b"component-url")
        elif name == b"link":
            if attributes.get(b"rel", b"").lower() == b"modulepreload":
                url = attributes.get(b"href")
        elif attributes.get(b"type", b"").lower() == b"module":
            if b"src" in attributes:
                url = attributes[b"src"]
            else:
                # On from the end of the script, not from the next tag inside
                # it: every byte is then searched once, whatever the file.
                closing = _SCRIPT_END.search(html, position)
                end = closing.start() if closing else len(html)
                if _INLINE_IMPORT.search(html, position, end):
                    return True
                position = end
        if url is not None and _own(url):
            return True
    return False


def _loads_own_font(text: bytes) -> bool:
    return any(_own(url) for face in _FONT_FACE.finditer(text) for url in _URL.findall(face[1]))


def _read(path: Path, *, packed: bool) -> bytes:
    if not packed:
        with path.open("rb") as source:
            return source.read(MAX_FILE_BYTES)
    data = bytearray()
    for chunk in gunzip(path):
        data += chunk
        if len(data) >= MAX_FILE_BYTES:
            break
    return bytes(data[:MAX_FILE_BYTES])


def _markup(store: ContentStore, storage_ref: str) -> Iterator[tuple[str, bytes]]:
    left = MAX_VERSION_BYTES
    for rel_path, path, packed in store.version_files(storage_ref):
        name = rel_path.lower()
        if left <= 0 or not name.endswith(_HTML + _CSS):
            continue
        text = _read(path, packed=packed)
        left -= len(text)
        yield name, text


@lru_cache(maxsize=256)
def _scan(store: ContentStore, storage_ref: str) -> tuple[Refused, ...]:
    # Cached, because a version never changes once it is stored.
    found: set[Refused] = set()
    for name, text in _markup(store, storage_ref):
        if Refused.MODULES not in found and name.endswith(_HTML) and _loads_own_module(text):
            found.add(Refused.MODULES)
        if Refused.FONTS not in found and _loads_own_font(text):
            found.add(Refused.FONTS)
        if len(found) == len(Refused):
            break
    return tuple(refused for refused in Refused if refused in found)


async def refused(store: ContentStore, site: Site, access: AccessPolicy, version_id: uuid.UUID) -> list[Refused]:
    """What of this version the shielding refuses for the visitors `access`
    lets in. Empty for a version whose files are gone or cannot be read: this
    is advice, and never a reason for the request around it to fail."""
    if not site.sandbox or access.is_public:
        return []
    try:
        return list(await asyncio.to_thread(_scan, store, version_ref(site.id, version_id)))
    except OSError:
        return []
