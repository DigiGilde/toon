"""Server-side sessions with a signed __Host cookie (BFF).

The browser receives only a signed reference to a server-side session record;
claims never stand on their own in the cookie. Signing is HMAC-SHA256 with
TOON_SESSION_SECRET (itsdangerous style, without the extra dependency). The
store is in memory, because Toon runs with replicas:1, with a sealed copy in
the database that a restart reads back (auth/session_archive.py).

Two session kinds: the management session
(`__Host-toon-session`, SameSite=Strict, with a CSRF cookie)
on the management origin and the content session (without management
authority) on the content origin. One store holds both; the field
`kind` plus the separate cookie name keep them apart, also on a single shared
host (dev). `session_from_request` returns management sessions only,
`content_session_from_request` content sessions only.

The content session rides in two cookies, because every site of every group
is served from one hostname under a path prefix and uploaded content may run
its own JavaScript:

- `__Secure-toon-content`, `Path=/{group}/{site}/`: the session id for content
  requests, the same scoping the secret-link cookie already has. It narrows
  what one session reaches: a site this browser has not opened carries no
  cookie, so a request aimed at it is anonymous. It is not the site boundary
  itself, because a cookie path is matched against the requested URL and not
  against the page that asks (serving/router.py, `_foreign_subresource`, and
  the origin per site in serving/response.py). `__Secure-` and no longer
  `__Host-`, because that prefix requires `Path=/`. SameSite=None, see below.
- `__Secure-toon-content-anchor`, `Path=/-/`: the same session id where the
  login, the callback and the logout can see it. Never sent to a content path,
  so it grants nothing there. SameSite=Lax: the login, the callback and the
  logout are top-level navigations, which Lax covers, and this is the cookie
  that can mint a site cookie for the next site.

Both carry one server-side session: one lifetime, one `kind`, one
revocation.

SameSite=None on the site cookie (and on the secret-link cookie in
serving/) is what keeps a sandboxed site able to load its own stylesheets,
scripts and images. Published content is served with a CSP sandbox without
`allow-same-origin` (serving/response.py), so the document has an opaque
origin and is cross-site with everything, its own site included: it sends no
Referer, no Origin and `Sec-Fetch-Site: cross-site`, which leaves no request
signal that tells its subresource loads apart from a third party's. Under Lax
the browser withholds the cookie there and every non-public site loses its
assets. What None costs is written out in docs/security.md; the short version
is that a third-party page can then have private assets loaded with the
visitor's credentials, while the pages themselves stay unreadable to it
(content answers carry CORS headers only when the content is public, and then
without credentials, `frame-ancestors 'none'`, and the feedback widget API
allows no credentials and reads no cookie). The durable fix is an origin per site, which makes both
the sandbox and this exception unnecessary.
"""

from __future__ import annotations

import asyncio
import base64
import enum
import hashlib
import hmac
import itertools
import logging
import secrets
import weakref
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from toon.constants import PLATFORM_PREFIX, RESERVED_SLUGS, SLUG_RE

if TYPE_CHECKING:
    from fastapi import Request, Response

    from toon.auth.session_archive import SessionArchive

_logger = logging.getLogger(__name__)

SESSION_COOKIE = "__Host-toon-session"
CSRF_COOKIE = "__Host-toon-csrf"
LOGIN_COOKIE = "__Host-toon-login"
CONTENT_SESSION_COOKIE = "__Secure-toon-content"
CONTENT_ANCHOR_COOKIE = "__Secure-toon-content-anchor"
CONTENT_LOGIN_COOKIE = "__Host-toon-content-login"
KEY_COOKIE = "__Secure-toon-key"
CSRF_HEADER = "X-CSRF-Token"

# Where the anchor cookie lives: the platform namespace, which per SLUG_RE can
# never be a group, so this path never overlaps a site.
CONTENT_ANCHOR_PATH = f"{PLATFORM_PREFIX}/"

MAX_SESSION_AGE = timedelta(hours=12)
MAX_LOGIN_ATTEMPT_AGE = timedelta(minutes=10)

# The root of the admin host, where the SPA lives (platform/spa.py).
DEFAULT_RETURN_TO = "/"
# The root of the content host, which redirects to the admin landing page
# (platform/pages.py); a content login without a valid returnTo (which the
# serving router always supplies) lands there.
DEFAULT_CONTENT_RETURN_TO = "/"


class SessionKind(enum.StrEnum):
    ADMIN = "admin"
    CONTENT = "content"

# Same pattern as InMemoryCounter in ratelimit.py: expired sessions/attempts
# that are never looked up again (e.g. abandoned logins) would otherwise linger
# forever, because get_session()/take_attempt() only clean up what is actually
# looked up.
_CLEANUP_INTERVAL = 128

# Ceiling on the site prefixes one content session remembers. Past it the
# cookie stays in the browser until it closes, and is useless from the moment
# the session is gone: the gate finds no session behind the id.
_MAX_CONTENT_SITES = 32

# Ceiling on the sites one content session holds feedback consent for. Past
# it, consent for a further site is refused.
_MAX_FEEDBACK_SITES = 32


@dataclass(frozen=True)
class Visitor:
    """Derived from session + request, without a member lookup up front."""

    sub: str | None = None
    email: str | None = None
    email_verified: bool = False
    key_cookie: str | None = None
    key_query: str | None = None


@dataclass(frozen=True)
class Session:
    id: str
    sub: str
    email: str | None
    email_verified: bool
    acr: str
    csrf_token: str
    created_at: datetime
    kind: SessionKind = SessionKind.ADMIN
    # The `name` claim, the IdP's own display name. Unlike the email it has no
    # `_verified` counterpart in OIDC, so there is nothing to check it against;
    # it is shown, never matched on.
    name: str | None = None
    # For the id_token_hint of an RP-initiated logout; it never leaves the
    # server except back to the issuer that made it.
    id_token: str | None = None
    # For the periodic re-validation against the IdP (auth/revalidation.py).
    # Never logged, never in an audit ref, never sent to the browser; repr=False
    # keeps it out of a dataclass dump in a log line or a traceback.
    refresh_token: str | None = field(default=None, repr=False)
    # The `sid` claim of the id token: what a back-channel logout matches on.
    sid: str | None = None
    # When the IdP last confirmed this session; the recheck interval counts
    # from here. None means: not since it was created.
    checked_at: datetime | None = None
    # Backoff after a soft failure: no new check before this moment.
    recheck_not_before: datetime | None = None
    # The `/{group}/{site}/` prefixes this content session has handed out a
    # cookie for, so the logout can clear every one of them: a browser only
    # deletes a cookie when the path matches.
    content_sites: frozenset[str] = frozenset()
    # The ids of the sites whose feedback this content session's visitor
    # agreed, on Toon's own consent page, to give with their account. Only
    # there does a page token carry the session for feedback with an account
    # (serving/feedback_token.py).
    # The consent ends with the session: rotation, logout, expiry and a
    # back-channel logout all remove the record.
    feedback_sites: frozenset[str] = frozenset()
    # Whether the login that made this session was started from the admin
    # origin itself. A login a third-party page navigated the browser into is
    # still a valid session, but does not count as fresh where freshness is
    # meant to prove deliberate intent (CLI device approval).
    self_initiated: bool = True

    @property
    def last_confirmed_at(self) -> datetime:
        return self.checked_at or self.created_at


@dataclass(frozen=True)
class LoginAttempt:
    id: str
    state: str
    nonce: str
    code_verifier: str
    return_to: str
    created_at: datetime
    kind: SessionKind = SessionKind.ADMIN
    self_initiated: bool = True


# `checked_at` of a session read back at startup: long enough ago for a check at
# the IdP on its first request. A back-channel logout that arrived while Toon
# was down reached nobody.
_BEFORE_THE_RESTART = datetime.min.replace(tzinfo=UTC)

# What a request waits at most for one write to the archive.
_WRITE_TIMEOUT_S = 5.0


@dataclass
class SessionStore:
    """The sessions and login attempts, in memory.

    With an `archive`, every change to a session marks it, and `persist` writes
    the marked ones: the row then says what memory says, or is gone when the
    session is. `reconcile` does the same for whatever is still marked. A
    login attempt is never stored.
    """

    archive: SessionArchive | None = None
    # Whether sessions are checked at the IdP at all (TOON_IDP_RECHECK_SECONDS).
    rechecks: bool = True
    _marks: dict[str, int] = field(default_factory=dict, repr=False)
    _next_mark: itertools.count[int] = field(default_factory=itertools.count, repr=False)
    _locks: weakref.WeakValueDictionary[str, asyncio.Lock] = field(
        default_factory=weakref.WeakValueDictionary, repr=False
    )
    _sessions: dict[str, Session] = field(default_factory=dict)
    _attempts: dict[str, LoginAttempt] = field(default_factory=dict)
    _calls: int = field(default=0, repr=False)

    def _put(self, session: Session) -> None:
        self._sessions[session.id] = session
        self._mark(session.id)

    def _mark(self, session_id: str) -> None:
        if self.archive is not None:
            self._marks[session_id] = next(self._next_mark)

    async def persist(self, *session_ids: str) -> None:
        """Writes these sessions to the archive, before the answer that relies
        on it. A database that fails does not fail the request: `reconcile`
        tries again."""
        for session_id in session_ids:
            await self._write(session_id)

    async def _write(self, session_id: str) -> bool:
        if self.archive is None:
            return True
        lock = self._locks.setdefault(session_id, asyncio.Lock())
        # One write at a time per session, each of what memory holds by then,
        # so an older state never lands on top of a newer one.
        async with lock:
            mark = self._marks.get(session_id)
            if mark is None:
                return True
            session = self._sessions.get(session_id)
            try:
                async with asyncio.timeout(_WRITE_TIMEOUT_S):
                    if session is None:
                        await self.archive.delete(session_id)
                    else:
                        await self.archive.save(session)
            except Exception:
                _logger.exception("Storing a session failed, the next round tries again")
                return False
            if self._marks.get(session_id) == mark:
                del self._marks[session_id]
            return True

    async def reconcile(self) -> None:
        """Writes what is still marked and deletes the rows of sessions that
        memory does not hold: expired, or not opened at startup."""
        if self.archive is None:
            return
        self.cleanup()
        for session_id in list(self._marks):
            if not await self._write(session_id):
                return
        await self.archive.delete_others(list(self._sessions), before=datetime.now(UTC))

    async def restore(self) -> None:
        """Reads the archive into memory, at startup. A session the IdP cannot
        be asked about ends here: nothing would notice that it was ended there
        while Toon was down."""
        if self.archive is None:
            return
        for session in await self.archive.load():
            if self.rechecks and session.refresh_token:
                self._sessions[session.id] = replace(session, checked_at=_BEFORE_THE_RESTART, recheck_not_before=None)
        self.cleanup()

    def create_session(
        self,
        *,
        sub: str,
        email: str | None,
        email_verified: bool,
        acr: str,
        name: str | None = None,
        kind: SessionKind = SessionKind.ADMIN,
        id_token: str | None = None,
        refresh_token: str | None = None,
        sid: str | None = None,
        self_initiated: bool = True,
    ) -> Session:
        self._tick()
        session = Session(
            id=secrets.token_urlsafe(32),
            sub=sub,
            email=email,
            email_verified=email_verified,
            acr=acr,
            name=name,
            csrf_token=secrets.token_urlsafe(32),
            created_at=datetime.now(UTC),
            kind=kind,
            id_token=id_token,
            refresh_token=refresh_token,
            sid=sid,
            self_initiated=self_initiated,
        )
        self._put(session)
        return session

    def note_content_site(self, session_id: str, prefix: str) -> None:
        """Records a site prefix this content session got a cookie for."""
        session = self._sessions.get(session_id)
        if session is None or prefix in session.content_sites or len(session.content_sites) >= _MAX_CONTENT_SITES:
            return
        self._put(replace(session, content_sites=session.content_sites | {prefix}))

    def consent_feedback(self, session_id: str, site_id: str) -> Session | None:
        """Records that the visitor of this content session agreed to give
        feedback on the site with their account. The session with the consent
        in it, or None when there is no such content session or it already
        holds consent for as many sites as it may."""
        session = self.get_session(session_id)
        if session is None or session.kind is not SessionKind.CONTENT:
            return None
        if site_id not in session.feedback_sites and len(session.feedback_sites) >= _MAX_FEEDBACK_SITES:
            return None
        updated = replace(session, feedback_sites=session.feedback_sites | {site_id})
        self._put(updated)
        return updated

    def withdraw_feedback(self, session_id: str, site_id: str) -> Session | None:
        """Ends the consent for one site. The session without it, or None when
        there is no such content session."""
        session = self.get_session(session_id)
        if session is None or session.kind is not SessionKind.CONTENT:
            return None
        updated = replace(session, feedback_sites=session.feedback_sites - {site_id})
        self._put(updated)
        return updated

    def mark_checked(self, session_id: str, *, refresh_token: str | None, at: datetime) -> Session | None:
        """Records that the IdP confirmed this session, with the rotated
        refresh token when the IdP handed one out. A session that disappeared
        in the meantime stays gone."""
        session = self._sessions.get(session_id)
        if session is None:
            return None
        updated = replace(
            session,
            refresh_token=refresh_token or session.refresh_token,
            checked_at=at,
            recheck_not_before=None,
        )
        self._put(updated)
        return updated

    def defer_check(self, session_id: str, *, until: datetime) -> None:
        """Backoff after a check that could not be completed; the session itself
        stays as it is. Not marked: a restart starts over with the check."""
        session = self._sessions.get(session_id)
        if session is not None:
            self._sessions[session_id] = replace(session, recheck_not_before=until)

    def sessions_for_logout(self, *, sid: str | None, sub: str | None) -> list[Session]:
        """The sessions a back-channel logout token points at: on `sid` when it
        carries one (one login at the OP), otherwise on `sub` (everything of
        this person). Both session kinds count."""
        if sid:
            return [session for session in self._sessions.values() if session.sid == sid]
        if sub:
            return [session for session in self._sessions.values() if session.sub == sub]
        return []

    def get_session(self, session_id: str) -> Session | None:
        session = self._sessions.get(session_id)
        if session is None:
            return None
        if datetime.now(UTC) - session.created_at > MAX_SESSION_AGE:
            self._sessions.pop(session_id, None)
            return None
        return session

    def delete_session(self, session_id: str) -> None:
        if self._sessions.pop(session_id, None) is not None:
            self._mark(session_id)

    def create_attempt(
        self,
        *,
        state: str,
        nonce: str,
        code_verifier: str,
        return_to: str,
        kind: SessionKind = SessionKind.ADMIN,
        self_initiated: bool = True,
    ) -> LoginAttempt:
        self._tick()
        attempt = LoginAttempt(
            id=secrets.token_urlsafe(32),
            state=state,
            nonce=nonce,
            code_verifier=code_verifier,
            return_to=return_to,
            created_at=datetime.now(UTC),
            kind=kind,
            self_initiated=self_initiated,
        )
        self._attempts[attempt.id] = attempt
        return attempt

    def take_attempt(self, attempt_id: str) -> LoginAttempt | None:
        """Fetches a login attempt and removes it straight away (single-use)."""
        attempt = self._attempts.pop(attempt_id, None)
        if attempt is None:
            return None
        if datetime.now(UTC) - attempt.created_at > MAX_LOGIN_ATTEMPT_AGE:
            return None
        return attempt

    def _tick(self) -> None:
        self._calls += 1
        if self._calls % _CLEANUP_INTERVAL == 0:
            self.cleanup()

    def cleanup(self) -> int:
        """Removes expired sessions and login attempts that were never looked up
        again. Returns the number of items removed."""
        now_ = datetime.now(UTC)
        expired_sessions = [
            session_id for session_id, session in self._sessions.items() if now_ - session.created_at > MAX_SESSION_AGE
        ]
        for session_id in expired_sessions:
            del self._sessions[session_id]

        expired_attempts = [
            attempt_id
            for attempt_id, attempt in self._attempts.items()
            if now_ - attempt.created_at > MAX_LOGIN_ATTEMPT_AGE
        ]
        for attempt_id in expired_attempts:
            del self._attempts[attempt_id]

        return len(expired_sessions) + len(expired_attempts)


def sign(secret: str, value: str) -> str:
    signature = hmac.new(secret.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).digest()
    short = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return f"{value}.{short}"


# Session cookies and the key cookie share TOON_SESSION_SECRET; a bare id
# would let a signature valid for one cookie be replayed as another (both are
# UUID strings). The prefix ties a signature to this one purpose.
_KEY_COOKIE_PURPOSE = "key:"


def sign_key_cookie(secret: str, key_id: str) -> str:
    """Signs a key id for the __Secure-toon-key cookie, purpose-tagged so its
    signature cannot be replayed as a session or CSRF cookie value."""
    return sign(secret, f"{_KEY_COOKIE_PURPOSE}{key_id}")


def check_signature(secret: str, token: str) -> str | None:
    """Returns the signed value, or None for an invalid token."""
    value, separation, _ = token.rpartition(".")
    if not separation or not value:
        return None
    # Compare as bytes: compare_digest on str raises TypeError for non-ASCII,
    # and a cookie value arrives latin-1 decoded.
    if not hmac.compare_digest(sign(secret, value).encode("utf-8"), token.encode("utf-8")):
        return None
    return value


def valid_return_to(value: str | None, default: str = DEFAULT_RETURN_TO) -> str:
    """Paths within our own origin only; everything else falls back to `default`.

    The result has to hold up wherever it lands, not only in a `Location`
    header that the response layer happens to percent-encode. Hence the whole
    ASCII control range (C0 plus DEL) and not just CR/LF/NUL: a query
    parameter arrives percent-decoded, and a URL parser drops TAB, CR and LF
    before it works out the origin, so `/<TAB>/evil.example` would otherwise
    read as `//evil.example`. Nothing above DEL is refused: a path may carry
    non-ASCII.
    """
    if not value:
        return default
    if "\\" in value or any(char <= "\x1f" or char == "\x7f" for char in value):
        return default
    if not value.startswith("/") or value.startswith("//"):
        return default
    return value


def _session_from_cookie(request: Request, cookie: str, kind: SessionKind) -> Session | None:
    return _session_from_token(request, request.cookies.get(cookie), kind)


def _session_from_token(request: Request, token: str | None, kind: SessionKind) -> Session | None:
    if not token:
        return None
    secret = request.app.state.settings.session_secret
    session_id = check_signature(secret, token)
    if session_id is None:
        return None
    store: SessionStore = request.app.state.session_store
    session = store.get_session(session_id)
    if session is None or session.kind is not kind:
        return None
    return session


def session_from_request(request: Request) -> Session | None:
    """Management session from `__Host-toon-session`; a content session never counts here."""
    return _session_from_cookie(request, SESSION_COOKIE, SessionKind.ADMIN)


def content_session_from_request(request: Request) -> Session | None:
    """Content session from the site-scoped cookie; a management session never
    counts here. A request aimed at a site this browser has not opened yet
    carries no such cookie, which is an anonymous visitor as far as the gate
    is concerned."""
    return _session_from_cookie(request, CONTENT_SESSION_COOKIE, SessionKind.CONTENT)


def content_anchor_session_from_request(request: Request) -> Session | None:
    """Content session from the anchor cookie, which only the paths under
    `/-/` receive. This is what lets the login hand out a cookie for the next
    site without a round trip to the IdP."""
    return _session_from_cookie(request, CONTENT_ANCHOR_COOKIE, SessionKind.CONTENT)


def raw_cookie_values(request: Request, name: str) -> list[str]:
    """Every value the request carries under the cookie `name`, in the order
    it carries them.

    A cookie set for the same name from a sibling host, or by a page's own
    script, sits beside the visitor's own for another path, and
    `request.cookies` keeps just one of them without a sign that there were
    more. So this reads the raw Cookie headers, split and trimmed the way
    Starlette splits them."""
    values: list[str] = []
    for header in request.headers.getlist("cookie"):
        for chunk in header.split(";"):
            found, separator, value = chunk.partition("=")
            if separator and found.strip() == name:
                values.append(value.strip())
    return values


def content_anchor_is_duplicated(request: Request) -> bool:
    """Whether the request carries the anchor cookie more than once. One set
    at another path by a page's own script, or from a sibling host, can
    shadow the visitor's own (`raw_cookie_values`), and a site cookie minted
    from it would replace the visitor's own, which no script could."""
    return len(raw_cookie_values(request, CONTENT_ANCHOR_COOKIE)) > 1


def content_anchor_sessions_from_request(request: Request) -> list[Session]:
    """Every content session a correctly signed anchor on the request names,
    each once, in the order the request carries them. With the anchor more
    than once, nothing tells which value is the visitor's own, so what ends a
    session (the logout, the rotation at a login) ends all of them."""
    if not content_anchor_is_duplicated(request):
        session = content_anchor_session_from_request(request)
        return [session] if session is not None else []
    found: dict[str, Session] = {}
    for token in raw_cookie_values(request, CONTENT_ANCHOR_COOKIE):
        session = _session_from_token(request, token, SessionKind.CONTENT)
        if session is not None:
            found.setdefault(session.id, session)
    return list(found.values())


def sole_content_anchor_session_from_request(request: Request) -> Session | None:
    """The anchor's content session, or None when the anchor arrives more
    than once: then nothing tells which value is the visitor's own."""
    if content_anchor_is_duplicated(request):
        return None
    return content_anchor_session_from_request(request)


def top_level_navigation(request: Request) -> bool:
    """Whether the browser calls this request a top-level navigation.

    `Sec-Fetch-Dest` is a forbidden header name: page script cannot set or
    change it, so unlike `Referer` this is nothing an attacking page can
    shape. A request without the header does not count as a navigation, which
    costs a browser that sends no fetch metadata a round trip to the IdP per
    site and nothing else.
    """
    return request.headers.get("Sec-Fetch-Dest", "").strip().lower() == "document"


def parse_site_path(path: str) -> tuple[str, str] | None:
    """The (group, site) a content path addresses, or None when the path is
    not a content path of a site: fewer than two segments, a group or site
    that is not a slug, or a group reserved for the platform namespace.

    Percent-encoding is left exactly as it came in: a browser matches a cookie
    path against the encoded request path, so decoding here would hand out a
    cookie the browser never sends back, and the login redirect would loop.

    The slug check is what keeps the result safe as a cookie `Path`: the
    response layer writes it unquoted, so a `;` in a segment would add
    attributes of its own to the Set-Cookie line.
    """
    segments = path.split("?", 1)[0].split("/")
    if len(segments) < 3:
        return None
    group, site = segments[1], segments[2]
    if not SLUG_RE.fullmatch(group) or not SLUG_RE.fullmatch(site):
        return None
    if group in RESERVED_SLUGS:
        return None
    return group, site


def site_prefix(group: str, site: str) -> str:
    """The canonical `/{group}/{site}/` prefix for an already-known site."""
    return f"/{group}/{site}/"


def content_site_prefix(path: str) -> str | None:
    """The `/{group}/{site}/` a content path belongs to, or None."""
    site_path = parse_site_path(path)
    if site_path is None:
        return None
    return site_prefix(*site_path)


def _key_id_from_cookie(request: Request) -> str | None:
    """Key id from the signed key cookie. A cookie with a bad signature, or a
    validly signed value from another cookie's purpose, comes back as ""
    rather than None, so the gate refuses it as KEY_INVALID instead of
    treating the visitor as someone without a key."""
    token = request.cookies.get(KEY_COOKIE)
    if token is None:
        return None
    value = check_signature(request.app.state.settings.session_secret, token)
    if value is None or not value.startswith(_KEY_COOKIE_PURPOSE):
        return ""
    return value.removeprefix(_KEY_COOKIE_PURPOSE)


def visitor_from_request(request: Request) -> Visitor:
    """Viewer for the serving layer: based on the content session only."""
    session = content_session_from_request(request)
    return Visitor(
        sub=session.sub if session else None,
        email=session.email if session else None,
        email_verified=session.email_verified if session else False,
        key_cookie=_key_id_from_cookie(request),
        key_query=request.query_params.get("key"),
    )


def set_session_cookies(response: Response, session: Session, secret: str) -> None:
    # SameSite=Strict: the management origin has no cross-site
    # navigation need, and Strict turns away requests started from the content
    # origin.
    response.set_cookie(
        SESSION_COOKIE,
        sign(secret, session.id),
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )
    # Double submit: readable by the SPA, so deliberately not HttpOnly.
    response.set_cookie(
        CSRF_COOKIE,
        session.csrf_token,
        httponly=False,
        secure=True,
        samesite="strict",
        path="/",
    )


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=True, samesite="strict")


def clear_content_session_cookies(response: Response, paths: Iterable[str] = ()) -> None:
    """Clears the anchor and the site cookie at every path this session handed
    one out for. A site cookie past that list, or one from
    a session the store lost, survives in the browser until it closes and
    opens nothing: revocation is server-side."""
    response.delete_cookie(
        CONTENT_ANCHOR_COOKIE, path=CONTENT_ANCHOR_PATH, secure=True, httponly=True, samesite="lax"
    )
    for path in paths:
        response.delete_cookie(CONTENT_SESSION_COOKIE, path=path, secure=True, httponly=True, samesite="none")


def set_content_anchor_cookies(response: Response, session: Session, secret: str) -> None:
    # SameSite=Lax: a shared link to restricted content has to open
    # straight away on an existing content session, also from mail or chat.
    # No CSRF cookie: the content origin has no session-borne mutations.
    response.set_cookie(
        CONTENT_ANCHOR_COOKIE,
        sign(secret, session.id),
        httponly=True,
        secure=True,
        samesite="lax",
        path=CONTENT_ANCHOR_PATH,
    )


def set_content_session_cookie(response: Response, session: Session, secret: str, *, path: str) -> None:
    """The session cookie for one site. `path` is a `/{group}/{site}/` prefix;
    anything wider would put this cookie on requests another site's page
    makes.

    SameSite=None because a sandboxed site's own document has an opaque origin
    and is therefore cross-site with itself; see the module docstring."""
    response.set_cookie(
        CONTENT_SESSION_COOKIE,
        sign(secret, session.id),
        httponly=True,
        secure=True,
        samesite="none",
        path=path,
    )


def set_key_cookie(response: Response, value: str, *, path: str) -> None:
    """The signed key cookie (`sign_key_cookie`) for one site. `path` is the
    `/{group}/{site}/` prefix, or a preview's own below it.

    SameSite=None for the same reason as the content session cookie: a
    sandboxed page is cross-site with its own site, so under Lax the key would
    reach the page and none of its assets."""
    response.set_cookie(KEY_COOKIE, value, httponly=True, secure=True, samesite="none", path=path)


def csrf_valid(request: Request, session: Session) -> bool:
    """Double submit: header and cookie must both carry the session CSRF token."""
    header = request.headers.get(CSRF_HEADER)
    cookie = request.cookies.get(CSRF_COOKIE)
    if not header or not cookie:
        return False
    expected = session.csrf_token.encode("utf-8")
    return hmac.compare_digest(header.encode("utf-8"), expected) and hmac.compare_digest(
        cookie.encode("utf-8"), expected
    )


__all__ = [
    "CONTENT_ANCHOR_COOKIE",
    "CONTENT_ANCHOR_PATH",
    "CONTENT_LOGIN_COOKIE",
    "CONTENT_SESSION_COOKIE",
    "CSRF_COOKIE",
    "CSRF_HEADER",
    "DEFAULT_CONTENT_RETURN_TO",
    "DEFAULT_RETURN_TO",
    "KEY_COOKIE",
    "LOGIN_COOKIE",
    "MAX_LOGIN_ATTEMPT_AGE",
    "MAX_SESSION_AGE",
    "SESSION_COOKIE",
    "LoginAttempt",
    "Session",
    "SessionKind",
    "SessionStore",
    "Visitor",
    "check_signature",
    "clear_content_session_cookies",
    "clear_session_cookies",
    "content_anchor_is_duplicated",
    "content_anchor_session_from_request",
    "content_anchor_sessions_from_request",
    "content_session_from_request",
    "content_site_prefix",
    "csrf_valid",
    "parse_site_path",
    "raw_cookie_values",
    "session_from_request",
    "set_content_anchor_cookies",
    "set_content_session_cookie",
    "set_key_cookie",
    "set_session_cookies",
    "sign",
    "sign_key_cookie",
    "site_prefix",
    "sole_content_anchor_session_from_request",
    "top_level_navigation",
    "valid_return_to",
    "visitor_from_request",
]
