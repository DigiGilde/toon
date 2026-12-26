"""Response building for serving: headers, ETag/304 and FileResponse.

The app streams content itself through Starlette's FileResponse (sendfile
where the server offers it, Range requests); it answers conditional requests
without touching the store.
"""

from __future__ import annotations

import base64
import hashlib
import uuid
from pathlib import Path

from starlette.responses import FileResponse, Response, StreamingResponse
from starlette.types import Receive, Scope, Send

from toon.constants import HEAD_SCOPE_KEY, AccessPolicy
from toon.ingest import precompress
from toon.serving import feedback_inject, mime

# Every content policy comes out of this one table, so the variants cannot
# drift apart: each is this base plus the additions of the site switches that
# are on, directive by directive, and nothing else.
#
# 'wasm-unsafe-eval' lets a page compile WebAssembly and nothing else; it is not
# 'unsafe-eval', which would also open eval() and new Function() to JavaScript.
_CONTENT_DIRECTIVES: dict[str, tuple[str, ...]] = {
    "default-src": ("'self'",),
    "script-src": ("'self'", "'unsafe-inline'", "'wasm-unsafe-eval'"),
    "style-src": ("'self'", "'unsafe-inline'"),
    "img-src": ("'self'", "data:", "blob:"),
    "font-src": ("'self'", "data:"),
    "connect-src": ("'self'",),
    "media-src": ("'self'",),
    "frame-ancestors": ("'none'",),
    "base-uri": ("'self'",),
    "form-action": ("'self'",),
    "object-src": ("'none'",),
}

_CDN_HOSTS = ("https://cdnjs.cloudflare.com", "https://cdn.jsdelivr.net", "https://unpkg.com")

# Tailwind's own CDN is a script that writes its styles into the page itself,
# so it needs script-src only; the inline <style> it injects is already covered
# by 'unsafe-inline' in style-src.
_TAILWIND_CDN = "https://cdn.tailwindcss.com"

# What "externe bronnen toestaan" adds, per directive. connect-src stays
# 'self': a page may load a library from these hosts, never send data to them.
EXTERNAL_SOURCES: dict[str, tuple[str, ...]] = {
    "script-src": (*_CDN_HOSTS, _TAILWIND_CDN),
    "style-src": (*_CDN_HOSTS, "https://fonts.googleapis.com"),
    "font-src": ("https://fonts.gstatic.com",),
}


# What the sandbox adds. All sites share one hostname, so without this a page
# runs on the same origin as every other site's pages. Leaving out
# allow-same-origin gives the document an opaque origin: it can read no other
# document on this host and it stores nothing.
#
# The opaque origin makes the page cross-site with its own site as well. Its
# no-cors subresources (stylesheets, classic scripts, images, media) do load,
# and reach the gate with the site's credentials, but only because those
# cookies are SameSite=None (auth/sessions.py). What the browser fetches in
# CORS mode (web fonts, module scripts, fetch/XHR) arrives with `Origin: null`
# and no cookie: that works for public content only (`cors_headers`). A
# non-public site that needs those has to have the switch off.
SANDBOX: dict[str, tuple[str, ...]] = {
    "sandbox": ("allow-scripts", "allow-forms", "allow-popups"),
}


def _serialise(directives: dict[str, tuple[str, ...]]) -> str:
    return "; ".join(f"{name} {' '.join(values)}" for name, values in directives.items())


def _with(*additions: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    directives = dict(_CONTENT_DIRECTIVES)
    for addition in additions:
        for name, values in addition.items():
            directives[name] = (*directives.get(name, ()), *values)
    return directives


CONTENT_CSP = _serialise(_CONTENT_DIRECTIVES)
CONTENT_CSP_EXTERNAL = _serialise(_with(EXTERNAL_SOURCES))
CONTENT_CSP_SANDBOX = _serialise(_with(SANDBOX))
CONTENT_CSP_EXTERNAL_SANDBOX = _serialise(_with(EXTERNAL_SOURCES, SANDBOX))

_CONTENT_POLICIES: dict[tuple[bool, bool], str] = {
    (False, False): CONTENT_CSP,
    (True, False): CONTENT_CSP_EXTERNAL,
    (False, True): CONTENT_CSP_SANDBOX,
    (True, True): CONTENT_CSP_EXTERNAL_SANDBOX,
}


def content_csp(*, external_sources: bool, sandbox: bool) -> str:
    return _CONTENT_POLICIES[(external_sources, sandbox)]


def platform_csp(*, style: str | None = None, form: bool = False) -> str:
    """The policy for the platform's own pages on the content host: no script
    at all, the one inline `<style>` by its hash, and a form only where the
    page has one. They share the origin with every published site, so they
    get nothing the content policy grants.

    A hash covers a `<style>` element, not a `style=""` attribute: these
    pages may not grow one."""
    directives: dict[str, tuple[str, ...]] = {"default-src": ("'none'",)}
    if style is not None:
        digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
        directives["style-src"] = (f"'sha256-{digest}'",)
    directives["base-uri"] = ("'none'",)
    directives["form-action"] = ("'self'",) if form else ("'none'",)
    directives["frame-ancestors"] = ("'none'",)
    return _serialise(directives)


PLATFORM_CSP = platform_csp()

NOINDEX = "noindex, nofollow"

NEUTRAL_404_BODY = b"Niet gevonden\n"


def neutral_404_response() -> Response:
    """The single construction point for every refusal and every non-existence:
    that is what keeps all neutral 404s byte-identical, headers included
    (anti-enumeration).

    It carries the platform's PLATFORM_CSP whatever a site allows: a policy
    that followed the site's own switches would say which site the refusal
    belonged to, which is what this response exists to hide."""
    return Response(
        content=NEUTRAL_404_BODY,
        status_code=404,
        media_type="text/plain; charset=utf-8",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": PLATFORM_CSP,
            "Referrer-Policy": "no-referrer",
        },
    )


def etag_for(version_id: uuid.UUID, encoding: str | None = None) -> str:
    """One tag per version, and per encoding within it: a cache that holds the
    brotli variant must not have it confirmed for a request that gets gzip."""
    if encoding is None:
        return f'"{version_id}"'
    return f'"{version_id}-{encoding}"'


def if_none_match_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    if header.strip() == "*":
        return True
    for candidate in header.split(","):
        value = candidate.strip()
        if value.startswith("W/"):
            value = value[2:]
        if value == etag:
            return True
    return False


def cache_control(content_type: str, access: AccessPolicy, *, version_view: bool) -> str:
    if version_view or not access.is_public:
        # Not stored at all, not even to revalidate: every site shares one
        # origin, and a page of a site without the sandbox reads a stored
        # response with `fetch(url, {cache: "only-if-cached"})`, which skips
        # both the revalidation and the server, and so the access gate.
        return "no-store"
    if content_type.startswith("text/html"):
        return "no-cache, must-revalidate"
    # An asset URL is not content-addressed: `/{group}/{site}/assets/x.css`
    # survives a redeploy, so a returning visitor keeps an old file under the
    # same name until it leaves the cache, even on a reload. Accepted for the
    # reach a shared cache gives public content.
    return "max-age=31536000, immutable"


def cors_headers(access: AccessPolicy | None, *, version_view: bool) -> dict[str, str]:
    """Lets a shielded page of a public site load its own fonts, modules and
    data, which it asks for as `Origin: null`.

    Public content only, and never with credentials: a page anywhere may then
    read what anyone can request without them. Non-public content never gets
    this, because `null` is the origin of every sandboxed page and says
    nothing about which site is asking."""
    if version_view or access is None or not access.is_public:
        return {}
    return {"Access-Control-Allow-Origin": "*"}


def _base_headers(
    content_type: str,
    version_id: uuid.UUID,
    access: AccessPolicy,
    *,
    version_view: bool,
    noindex: bool,
    external_sources: bool,
    sandbox: bool,
    encoding: str | None,
    varies: bool,
    fetch_dest_varies: bool,
    no_store: bool,
) -> dict[str, str]:
    vary = ["Service-Worker", "Accept-Encoding"] if varies else ["Service-Worker"]
    if fetch_dest_varies:
        # A page that only a navigation gets with the feedback widget in it
        # (serving/feedback_inject.py): a cache must never hand a navigation
        # the copy another request left.
        vary.append("Sec-Fetch-Dest")
    headers = {
        "Content-Type": content_type,
        "Cache-Control": "no-store" if no_store else cache_control(content_type, access, version_view=version_view),
        "ETag": etag_for(version_id, encoding),
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": content_csp(
            external_sources=external_sources, sandbox=sandbox
        ),
        # same-origin wherever a secret link can carry the visitor in: nothing
        # goes to another origin, and the page URL never holds the verifier
        # (a `?key=` is redeemed with a 302 that strips it). Not no-referrer,
        # because the router needs a Referer of its own to tell a site's own
        # subresources from another site's (see _foreign_subresource).
        "Referrer-Policy": "same-origin" if access.keys else "strict-origin-when-cross-origin",
        # A service worker registration may be answered from the HTTP cache
        # (updateViaCache 'all'); without this, from what a plain request for
        # the same file left there, and the router never sees the refusal's
        # Service-Worker header.
        "Vary": ", ".join(vary),
    }
    if not no_store:
        # A navigation to a feedback page is the exception: that answer can
        # hold a token of this visitor (feedback_inject.py).
        headers |= cors_headers(access, version_view=version_view)
    if encoding is not None:
        headers["Content-Encoding"] = encoding
    if noindex:
        headers["X-Robots-Tag"] = NOINDEX
    return headers


def make_304(
    rel_path: str,
    version_id: uuid.UUID,
    access: AccessPolicy,
    *,
    version_view: bool,
    noindex: bool,
    external_sources: bool,
    sandbox: bool,
    encoding: str | None,
    varies: bool,
    fetch_dest_varies: bool,
) -> Response:
    """304 on If-None-Match, by the app itself, without touching the store: the
    headers follow purely from path and decision.

    A browser keeps the headers it stored with the 200 and overwrites only
    those the 304 repeats, so the 304 repeats the CSP and the Referrer-Policy:
    turning a site switch or secret links on or off changes them without
    changing the ETag, and a cached page would otherwise keep the policy it
    was first served with. Content-Type and Content-Encoding stay out, as
    representation metadata. No default for the switches: a 304 that left one
    out would now overwrite the stored policy with a weaker one."""
    content_type = mime.determine(rel_path)
    headers = _base_headers(
        content_type,
        version_id,
        access,
        version_view=version_view,
        noindex=noindex,
        external_sources=external_sources,
        sandbox=sandbox,
        encoding=encoding,
        varies=varies,
        fetch_dest_varies=fetch_dest_varies,
        no_store=False,
    )
    del headers["Content-Type"]
    headers.pop("Content-Encoding", None)
    return Response(status_code=304, headers=headers)


class _ContentFileResponse(FileResponse):
    """Answers a HEAD that head_requests.py turned into GET with the headers
    alone, as FileResponse does for a real HEAD, instead of reading the whole
    file only to throw it away."""

    # Uvicorn offers no pathsend, so Starlette reads the file itself, one
    # worker-thread hop per chunk; its 64 KiB default makes a 4 MB file 64 hops.
    chunk_size = 512 * 1024

    def _should_use_range(self, http_if_range: str) -> bool:
        # The ETag only, never Last-Modified: the gzip and brotli copies of a
        # file are written in the same second, so a date would let a range of
        # one resume a partial copy of the other.
        return http_if_range == self.headers["etag"]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get(HEAD_SCOPE_KEY):
            scope = {**scope, "method": "HEAD"}
        await super().__call__(scope, receive, send)


class _GunzipResponse(StreamingResponse):
    """The file as published, unpacked from its gzip copy on the way out, for
    a client that takes neither gzip nor brotli. Without Content-Length, which
    is known only once it is unpacked, and without Range: a range request gets
    the whole file, as RFC 9110 allows. A HEAD gets the headers without
    unpacking anything."""

    def __init__(self, path: Path, *, status_code: int, headers: dict[str, str], media_type: str) -> None:
        super().__init__(
            precompress.gunzip(path), status_code=status_code, headers=headers, media_type=media_type
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get(HEAD_SCOPE_KEY):
            await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        await super().__call__(scope, receive, send)


def make_content_response(
    *,
    rel_path: str,
    file_path: Path,
    version_id: uuid.UUID,
    access: AccessPolicy,
    version_view: bool,
    noindex: bool,
    external_sources: bool,
    sandbox: bool,
    encoding: str | None,
    varies: bool,
    gunzip: bool = False,
    status_code: int = 200,
    fetch_dest_varies: bool = False,
    no_store: bool = False,
) -> Response:
    content_type = mime.determine(rel_path)
    headers = _base_headers(
        content_type,
        version_id,
        access,
        version_view=version_view,
        noindex=noindex,
        external_sources=external_sources,
        sandbox=sandbox,
        encoding=encoding,
        varies=varies,
        fetch_dest_varies=fetch_dest_varies,
        no_store=no_store,
    )
    if gunzip:
        return _GunzipResponse(file_path, status_code=status_code, headers=headers, media_type=content_type)
    return _ContentFileResponse(file_path, status_code=status_code, headers=headers, media_type=content_type)


def make_injected_response(
    *,
    rel_path: str,
    version_id: uuid.UUID,
    access: AccessPolicy,
    noindex: bool,
    external_sources: bool,
    sandbox: bool,
    varies: bool,
    injection: feedback_inject.Injection,
) -> Response:
    """A page with the feedback widget in it (serving/feedback_inject.py). The
    headers of the file as published, but for what the token in it changes:
    never stored, no ETag and so no Range, since these bytes are this answer's
    alone, no Content-Encoding, since it goes out decoded, and the exact
    length."""
    content_type = mime.determine(rel_path)
    headers = _base_headers(
        content_type,
        version_id,
        access,
        version_view=False,
        noindex=noindex,
        external_sources=external_sources,
        sandbox=sandbox,
        encoding=None,
        varies=varies,
        fetch_dest_varies=True,
        no_store=True,
    )
    del headers["ETag"]
    headers["Content-Length"] = str(injection.size + len(injection.tag))
    return feedback_inject.InjectedResponse(injection, headers=headers, media_type=content_type)
