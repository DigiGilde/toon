"""Tests for the serving router (spec §5 in full): the lexical 301, path
validation, access, ETag/304, headers, Range, neutral 404s, 404.html, the
login redirect, key redemption and audit; against the real PostgreSQL test
container. Viewers are content sessions (spec §4a); an admin session never
grants access to content.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import ClassVar
from urllib.parse import quote, unquote

import brotli
import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from helpers_oidc import set_content_session_cookie, set_session_cookie
from sqlalchemy import delete, event, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from toon.access import gate, keys
from toon.access.decision import allow
from toon.audit.log import AuditLog
from toon.auth.sessions import CONTENT_SESSION_COOKIE, KEY_COOKIE, SessionStore, check_signature, sign, sign_key_cookie
from toon.config import Settings
from toon.constants import ENCODED_SEGMENT, HEAD_SCOPE_KEY, AccessBase, AccessPolicy, Role
from toon.head_requests import ContentHeadMiddleware
from toon.ingest import precompress
from toon.ingest.store import ContentStore, version_ref
from toon.models.audit import AuditLogEntry
from toon.models.identity import Group, GroupMember, Member, MemberStatus
from toon.models.publication import Preview, Site, Version, VersionTarget
from toon.models.slugs import GroupSlug, SiteSlug
from toon.serving import addresses
from toon.serving.response import PLATFORM_CSP, _ContentFileResponse, _GunzipResponse
from toon.serving.router import router as serving_router
from toon.slug_window import redirect_ends_at

BASE_URL = "https://toon.example"

FULL_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "font-src 'self' data:; connect-src 'self'; media-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
    "object-src 'none'"
)

EXTERNAL_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' https://cdnjs.cloudflare.com https://cdn.jsdelivr.net "
    "https://unpkg.com https://cdn.tailwindcss.com; "
    "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://cdn.jsdelivr.net "
    "https://unpkg.com https://fonts.googleapis.com; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data: https://fonts.gstatic.com; connect-src 'self'; media-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
    "object-src 'none'"
)

SANDBOX_DIRECTIVE = "; sandbox allow-scripts allow-forms allow-popups"

SANDBOX_CSP = FULL_CSP + SANDBOX_DIRECTIVE

SITE_INDEX = b"<h1>site</h1>"
SITE_404 = b"<h1>site-404</h1>"
PREVIEW_INDEX = b"<h1>preview</h1>"
SECRET_INDEX = b"<h1>geheim</h1>"


def make_settings(content_root: Path) -> Settings:
    return Settings(
        db_url="postgresql+asyncpg://ongebruikt:ongebruikt@localhost:5432/ongebruikt",
        content_root=content_root,
        oidc_issuer="https://idp.example",
        oidc_client_id="toon-client",
        oidc_client_private_jwk="{}",
        oidc_required_acr="urn:acr:hoog",
        session_secret="sessie-geheim-van-minstens-32-bytes!",
        audit_pepper="audit-pepper-van-minstens-32-bytes!!",
        audit_ip_key="a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=",
        content_base_url=BASE_URL,
        environment="dev",
    )


@dataclass
class World:
    site_live_id: uuid.UUID
    site_storage: str
    preview_version_id: uuid.UUID
    preview_storage: str
    secret_live_id: uuid.UUID
    key_plain: str
    key_id: uuid.UUID
    external_live_id: uuid.UUID
    sandboxed_live_id: uuid.UUID


@dataclass
class Environment:
    factory: async_sessionmaker[AsyncSession]
    store: ContentStore
    world: World
    app: FastAPI


def _make_app(settings: Settings, factory, store: ContentStore) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.state.session_store = SessionStore()
    app.state.session_factory = factory
    app.state.content_store = store
    app.state.audit_log = AuditLog(factory, settings.audit_pepper, settings.audit_ip_key_bytes)
    app.include_router(serving_router)
    # As in main.py: on the content host HEAD reaches the routes as GET.
    app.add_middleware(ContentHeadMiddleware, content_host="toon.example")
    return app


async def _seed(factory, store: ContentStore) -> World:
    async with factory() as db:
        group = Group(slug="aurora", name="Aurora", default_access_base=AccessBase.PUBLIC)
        db.add(group)
        await db.flush()

        member = Member(sso_subject="lid-actief", email="lid@example.org", status=MemberStatus.ACTIVE)
        db.add(member)
        await db.flush()
        db.add(GroupMember(group_id=group.id, member_id=member.id, role=Role.ADMIN))

        # Both content switches are on by default, so the sites that must show
        # the strict CSP turn them off here; `extern` and `afgeschermd` each
        # leave one of them at its default.
        site = Site(
            group_id=group.id,
            slug="site",
            title="Site",
            access_base=AccessBase.PUBLIC,
            external_sources=False,
            sandbox=False,
        )
        secret = Site(
            group_id=group.id,
            slug="geheim",
            title="Geheim",
            access_base=AccessBase.NOBODY,
            access_keys=True,
            external_sources=False,
            sandbox=False,
        )
        internal = Site(
            group_id=group.id,
            slug="intern",
            title="Intern",
            access_base=AccessBase.SSO,
            external_sources=False,
            sandbox=False,
        )
        empty = Site(
            group_id=group.id,
            slug="leeg",
            title="Leeg",
            access_base=AccessBase.PUBLIC,
            external_sources=False,
            sandbox=False,
        )
        without_404 = Site(
            group_id=group.id,
            slug="zonder404",
            title="Zonder",
            access_base=AccessBase.PUBLIC,
            external_sources=False,
            sandbox=False,
        )
        external = Site(
            group_id=group.id,
            slug="extern",
            title="Extern",
            access_base=AccessBase.PUBLIC,
            sandbox=False,
        )
        sandboxed = Site(
            group_id=group.id,
            slug="afgeschermd",
            title="Afgeschermd",
            access_base=AccessBase.PUBLIC,
            external_sources=False,
        )
        db.add_all([site, secret, internal, empty, without_404, external, sandboxed])
        await db.flush()

        def new_version(site: Site, files: dict[str, bytes], target=VersionTarget.LIVE) -> Version:
            version_id = uuid.uuid4()
            store.store_version(site.id, version_id, files)
            return Version(
                id=version_id, site_id=site.id, target=target, member_id=member.id
            )

        site_live = new_version(
            site,
            {
                "index.html": SITE_INDEX,
                "stijl.css": b"body{}",
                "app.mjs": b"export default 1;",
                "docs/index.html": b"<h1>docs</h1>",
                "diep/map/bestand.txt": b"diep",
                "404.html": SITE_404,
            },
        )
        preview_version = new_version(site, {"index.html": PREVIEW_INDEX}, target=VersionTarget.PREVIEW)
        restricted_version = new_version(site, {"index.html": b"<h1>besloten</h1>"}, target=VersionTarget.PREVIEW)
        secret_live = new_version(
            secret,
            {
                "index.html": SECRET_INDEX,
                "map/index.html": b"<h1>map</h1>",
                "404.html": b"<h1>geheim-404</h1>",
                "stijl.css": b"body{}",
            },
        )
        internal_live = new_version(
            internal, {"index.html": b"<h1>intern</h1>", "stijl.css": b"body{}"}
        )
        without_404_live = new_version(without_404, {"index.html": b"<h1>kaal</h1>"})
        external_live = new_version(external, {"index.html": b"<h1>extern</h1>", "stijl.css": b"body{}"})
        sandboxed_live = new_version(
            sandboxed, {"index.html": b"<h1>afgeschermd</h1>", "stijl.css": b"body{}"}
        )
        sandboxed_preview = new_version(
            sandboxed, {"index.html": b"<h1>afgeschermd-preview</h1>"}, target=VersionTarget.PREVIEW
        )
        external_preview = new_version(
            external, {"index.html": b"<h1>extern-preview</h1>"}, target=VersionTarget.PREVIEW
        )
        db.add_all(
            [
                site_live,
                preview_version,
                restricted_version,
                secret_live,
                internal_live,
                without_404_live,
                external_live,
                external_preview,
                sandboxed_live,
                sandboxed_preview,
            ]
        )
        await db.flush()

        site.live_version_id = site_live.id
        secret.live_version_id = secret_live.id
        internal.live_version_id = internal_live.id
        without_404.live_version_id = without_404_live.id
        external.live_version_id = external_live.id
        sandboxed.live_version_id = sandboxed_live.id

        db.add(Preview(site_id=site.id, ref="pr-42", version_id=preview_version.id))
        db.add(Preview(site_id=external.id, ref="pr-extern", version_id=external_preview.id))
        db.add(
            Preview(
                site_id=sandboxed.id, ref="pr-afgeschermd", version_id=sandboxed_preview.id
            )
        )
        db.add(
            Preview(
                site_id=site.id,
                ref="pr-besloten",
                version_id=restricted_version.id,
                access_base_override=AccessBase.SSO,
                access_keys_override=False,
                access_invitees_override=False,
            )
        )

        key, plain = await keys.create_key(db, secret.id, "testsleutel")
        world = World(
            site_live_id=site_live.id,
            site_storage=version_ref(site_live.site_id, site_live.id),
            preview_version_id=preview_version.id,
            preview_storage=version_ref(preview_version.site_id, preview_version.id),
            secret_live_id=secret_live.id,
            key_plain=plain,
            key_id=key.id,
            external_live_id=external_live.id,
            sandboxed_live_id=sandboxed_live.id,
        )
        await db.commit()
        return world


@pytest_asyncio.fixture
async def environment(migrated_dsn: str, tmp_path: Path) -> AsyncIterator[Environment]:
    engine = create_async_engine(migrated_dsn)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            factory = async_sessionmaker(
                bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
            )
            store = ContentStore(tmp_path)
            world = await _seed(factory, store)
            app = _make_app(make_settings(tmp_path), factory, store)
            try:
                yield Environment(factory=factory, store=store, world=world, app=app)
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


def _make_client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE_URL, follow_redirects=False)


@pytest_asyncio.fixture
async def client(environment: Environment) -> AsyncIterator[httpx.AsyncClient]:
    async with _make_client(environment.app) as c:
        yield c


async def _raw_request(
    app: FastAPI, raw_path: str, method: str = "GET", extra_headers: tuple[tuple[bytes, bytes], ...] = ()
) -> tuple[int, list[tuple[str, str]], bytes]:
    """Sends a request with an exactly given raw path, the way a real ASGI
    server delivers it (path URL-decoded once). Needed because httpx can
    normalise percent-encoded dot segments away by itself."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": unquote(raw_path),
        "raw_path": raw_path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"toon.example"), *extra_headers],
        "client": ("203.0.113.5", 4711),
        "server": ("toon.example", 443),
    }
    messages: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        messages.append(message)

    await app(scope, receive, send)
    status = 0
    headers: list[tuple[str, str]] = []
    body = b""
    for message in messages:
        if message["type"] == "http.response.start":
            status = message["status"]
            headers = [(k.decode().lower(), v.decode()) for k, v in message["headers"]]
        elif message["type"] == "http.response.body":
            body += message.get("body", b"")
    return status, sorted(headers), body


def _header_list(response: httpx.Response) -> list[tuple[str, str]]:
    return sorted((k.lower(), v) for k, v in response.headers.multi_items())


def _signed_key_cookie(environment: Environment) -> str:
    return sign_key_cookie(environment.app.state.settings.session_secret, str(environment.world.key_id))


async def _audit_rows(environment: Environment) -> list[AuditLogEntry]:
    async with environment.factory() as db:
        result = await db.execute(select(AuditLogEntry).where(AuditLogEntry.action == "content_access"))
        return list(result.scalars().all())


class TestLexical301:
    async def test_site_root_without_slash(self, client):
        response = await client.get("/aurora/site")
        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/site/"

    async def test_also_for_unknown_site_and_unknown_group(self, client):
        response = await client.get("/aurora/bestaat-niet")
        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/bestaat-niet/"
        response = await client.get("/nergens/niks")
        assert response.status_code == 301
        assert response.headers["location"] == "/nergens/niks/"

    async def test_query_stays_kept(self, client, environment):
        response = await client.get(f"/aurora/geheim?key={environment.world.key_plain}")
        assert response.status_code == 301
        assert response.headers["location"] == f"/aurora/geheim/?key={environment.world.key_plain}"

    async def test_preview_and_version_root_without_slash(self, client, environment):
        response = await client.get("/aurora/site/_preview/pr-42")
        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/site/_preview/pr-42/"
        response = await client.get(f"/aurora/site/_version/{environment.world.site_live_id}")
        assert response.status_code == 301
        assert response.headers["location"] == f"/aurora/site/_version/{environment.world.site_live_id}/"

    async def test_a_301_that_passes_a_key_on_is_not_stored(self, client):
        """A browser keeps a 301 without an end, and this one repeats the query
        it came with; with a `key` in it, not even its own site's link may
        stay behind in the cache."""
        with_key = await client.get("/aurora/site?key=foo&x=1")
        assert with_key.status_code == 301
        assert with_key.headers["location"] == "/aurora/site/?key=foo&x=1"
        assert with_key.headers["cache-control"] == "no-store"
        without = await client.get("/aurora/site?x=1")
        assert without.status_code == 301
        assert "cache-control" not in without.headers

    async def test_reserved_slug_gets_no_redirect(self, client):
        # Since the SPA moved to the root of the admin host, "admin" is a slug
        # like any other. What stays reserved is what the web itself claims.
        response = await client.get("/robots.txt/onbekend")
        assert response.status_code == 404

    async def test_no_redirect_leaks_no_audit_or_db_state(self, client, environment):
        # The redirect is purely lexical: no audit row for existing or for
        # non-existent sites.
        await client.get("/aurora/site")
        await client.get("/nergens/niks")
        assert await _audit_rows(environment) == []


class TestLiveServing:
    async def test_root_index_rewrite_and_headers(self, client, environment):
        response = await client.get("/aurora/site/")
        assert response.status_code == 200
        assert response.content == SITE_INDEX
        assert response.headers["content-type"] == "text/html; charset=utf-8"
        assert response.headers["cache-control"] == "no-cache, must-revalidate"
        assert response.headers["etag"] == f'"{environment.world.site_live_id}"'
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-security-policy"] == FULL_CSP
        assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "x-robots-tag" not in response.headers

    async def test_a_public_page_view_costs_one_query(self, client, environment):
        """The site, its group and its live version in one statement; serving
        asks the database nothing after the gate has decided."""
        engine = environment.factory.kw["bind"].sync_engine
        statements: list[str] = []

        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", record)
        try:
            response = await client.get("/aurora/site/")
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert response.status_code == 200
        # The fixture's savepoints go through the same cursor; only the queries count.
        queries = [statement for statement in statements if "SAVEPOINT" not in statement]
        assert len(queries) == 1, statements

    async def test_asset_immutable_cache(self, client):
        response = await client.get("/aurora/site/stijl.css")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "max-age=31536000, immutable"
        assert response.headers["content-type"] == "text/css; charset=utf-8"

    async def test_private_asset_is_not_stored(self, client, environment):
        # Stored, it would be readable from another site's page on the shared
        # origin with `cache: "only-if-cached"`, past the access gate.
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        response = await client.get("/aurora/intern/stijl.css")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"

    async def test_mjs_gets_text_javascript(self, client):
        response = await client.get("/aurora/site/app.mjs")
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/javascript; charset=utf-8"

    async def test_directory_301_after_allow(self, client):
        response = await client.get("/aurora/site/docs")
        assert response.status_code == 301
        # A 301 is heuristically cacheable: without no-store a shared cache
        # could hand the directory of a private site to the next visitor.
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["location"] == "/aurora/site/docs/"
        followed = await client.get("/aurora/site/docs/")
        assert followed.status_code == 200
        assert followed.content == b"<h1>docs</h1>"

    async def test_directory_301_keeps_the_query_string(self, client):
        response = await client.get("/aurora/site/docs?x=1")
        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/site/docs/?x=1"

    async def test_directory_301_not_for_refused_visitor(self, client):
        # geheim/map/index.html exists, but for an anonymous visitor without a
        # key the answer is the neutral 404, not a redirect (existence does not
        # leak).
        response = await client.get("/aurora/geheim/map")
        assert response.status_code == 404

    async def test_nested_file(self, client):
        response = await client.get("/aurora/site/diep/map/bestand.txt")
        assert response.status_code == 200
        assert response.content == b"diep"


class TestPathValidation:
    @pytest.mark.parametrize(
        "raw_path",
        [
            "/aurora/site/..%2fx",
            "/aurora/site/%2e%2e/x",
            "/aurora/site/%2e%2e%2fx",
            "/aurora/site/a%5cb",
            "/aurora/site/a%00b",
            "/aurora/site/..%2f..%2fgeheim/index.html",
        ],
    )
    async def test_percent_encoded_traversal_is_neutral_404(self, environment, raw_path):
        status, _, body = await _raw_request(environment.app, raw_path)
        assert status == 404
        ref_status, _, ref_body = await _raw_request(environment.app, "/nergens/niks/")
        assert (status, body) == (ref_status, ref_body)

    async def test_traversal_does_not_touch_the_store(self, environment, monkeypatch):
        def boom(*args, **kwargs):
            raise AssertionError("store touched for an invalid path")

        monkeypatch.setattr(environment.store, "file_path", boom)
        status, _, _ = await _raw_request(environment.app, "/aurora/site/..%2fx")
        assert status == 404


class TestInconsistentDecision:
    """The gate always hands back a version_id that a live version, a preview
    or a _version lookup really found, so an ALLOW with a version or a site
    reference that resolves to nothing does not occur through the gate
    itself. These tests force it anyway (by replacing gate.decide with a
    fabricated decision) to pin the defensive behaviour: no crash, and the
    answer is the same neutral 404 as every other refusal, not a 500."""

    async def test_a_version_id_the_store_does_not_know_is_the_neutral_404(
        self, client, environment, monkeypatch
    ):
        async def fake_decide(db, group_slug, site_slug, visitor):
            return allow(uuid.uuid4(), AccessPolicy(AccessBase.PUBLIC))

        monkeypatch.setattr(gate, "decide", fake_decide)
        response = await client.get("/aurora/site/")
        assert response.status_code == 404
        assert response.content == b"Niet gevonden\n"
        rows = await _audit_rows(environment)
        assert rows[-1].reason_code == "UNKNOWN_STORAGE"


class TestEtag304:
    async def test_if_none_match_gives_304(self, client, environment):
        etag = f'"{environment.world.site_live_id}"'
        response = await client.get("/aurora/site/", headers={"If-None-Match": etag})
        assert response.status_code == 304
        assert response.content == b""
        assert response.headers["etag"] == etag
        assert response.headers["cache-control"] == "no-cache, must-revalidate"

    async def test_no_304_for_a_path_without_a_file(self, client, environment):
        # The conditional answer comes after resolution; a 304 here would let
        # an intermediary treat a non-existent resource as fresh.
        response = await client.get("/aurora/zonder404/bestaat-niet", headers={"If-None-Match": "*"})
        assert response.status_code == 404
        assert response.content == b"Niet gevonden\n"

    async def test_no_304_for_a_path_that_falls_back_to_404_html(self, client, environment):
        response = await client.get("/aurora/site/bestaat-niet", headers={"If-None-Match": "*"})
        assert response.status_code == 404
        assert response.content == SITE_404

    async def test_no_304_for_a_directory_that_still_has_to_redirect(self, client, environment):
        response = await client.get("/aurora/site/docs", headers={"If-None-Match": "*"})
        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/site/docs/"

    async def test_if_none_match_star_matches_any_existing_file(self, client, environment):
        response = await client.get("/aurora/site/", headers={"If-None-Match": "*"})
        assert response.status_code == 304
        assert response.content == b""

    async def test_weak_etag_matches_also(self, client, environment):
        response = await client.get(
            "/aurora/site/", headers={"If-None-Match": f'W/"{environment.world.site_live_id}"'}
        )
        assert response.status_code == 304

    async def test_wrong_etag_gives_200(self, client):
        response = await client.get("/aurora/site/", headers={"If-None-Match": f'"{uuid.uuid4()}"'})
        assert response.status_code == 200
        assert response.content == SITE_INDEX

    async def test_304_on_preview_keeps_noindex(self, client, environment):
        etag = f'"{environment.world.preview_version_id}"'
        response = await client.get("/aurora/site/_preview/pr-42/", headers={"If-None-Match": etag})
        assert response.status_code == 304
        assert response.headers["x-robots-tag"] == "noindex, nofollow"

    @staticmethod
    async def _assert_304_repeats_the_200(client, path: str) -> None:
        full = await client.get(path)
        assert full.status_code == 200, path
        revalidated = await client.get(path, headers={"If-None-Match": full.headers["etag"]})
        assert revalidated.status_code == 304, path
        assert {k for k in revalidated.headers if k != "content-length"} == {
            k for k in full.headers if k not in ("content-length", "content-type", "accept-ranges", "last-modified")
        }, path
        for name in revalidated.headers:
            if name != "content-length":
                assert revalidated.headers[name] == full.headers[name], (path, name)

    async def test_304_repeats_the_headers_of_the_200(self, client, environment):
        """A browser keeps the headers it stored with the 200 and overwrites
        only those a 304 repeats, so the 304 carries every one of them but
        Content-Type: each switch combination, a page and an asset, private
        content and a preview with its noindex."""
        for path in (
            "/aurora/site/",
            "/aurora/extern/",
            "/aurora/afgeschermd/",
            "/aurora/extern/stijl.css",
            "/aurora/site/_preview/pr-42/",
        ):
            await self._assert_304_repeats_the_200(client, path)
        async with environment.factory() as db:
            site = (await db.scalars(select(Site).where(Site.slug == "extern"))).one()
            site.sandbox = True
            await db.commit()
        await self._assert_304_repeats_the_200(client, "/aurora/extern/")
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        await self._assert_304_repeats_the_200(client, "/aurora/intern/")

    async def test_a_switch_turned_after_caching_reaches_the_cached_page(self, client, environment):
        """The version and so the ETag stay the same when a site admin turns
        the shielding on; without the CSP on the 304 the visitor's cached
        page would keep running unshielded."""
        cached = await client.get("/aurora/site/")
        assert "sandbox" not in cached.headers["content-security-policy"]
        async with environment.factory() as db:
            site = (await db.scalars(select(Site).where(Site.slug == "site"))).one()
            site.sandbox = True
            await db.commit()
        revalidated = await client.get("/aurora/site/", headers={"If-None-Match": cached.headers["etag"]})
        assert revalidated.status_code == 304
        assert revalidated.headers["content-security-policy"] == SANDBOX_CSP

    async def test_304_of_a_secret_link_site_keeps_its_referrer_policy(self, client, environment):
        await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        etag = (await client.get("/aurora/geheim/")).headers["etag"]
        revalidated = await client.get("/aurora/geheim/", headers={"If-None-Match": etag})
        assert revalidated.status_code == 304
        assert revalidated.headers["referrer-policy"] == "same-origin"



class TestEtag304Refused:
    """If-None-Match never gets past the access decision: whoever may not see
    a page gets the refusal they would get without it, never a 304 that
    confirms the version and carries the site's own policy."""

    async def test_anonymous_on_a_secret_link_site_gets_the_neutral_404(self, client):
        reference = await client.get("/aurora/bestaat-niet/")
        response = await client.get("/aurora/geheim/", headers={"If-None-Match": "*"})
        assert response.status_code == 404
        assert response.content == reference.content
        assert _header_list(response) == _header_list(reference)

    async def test_anonymous_on_a_group_site_goes_to_the_login(self, client):
        response = await client.get("/aurora/intern/", headers={"If-None-Match": "*"})
        assert response.status_code == 302
        assert response.headers["location"].startswith("/-/login?")

    async def test_a_foreign_subresource_gets_the_neutral_404(self, client):
        reference = await client.get("/aurora/bestaat-niet/")
        response = await client.get(
            "/aurora/intern/stijl.css",
            headers={
                "If-None-Match": "*",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
                "Referer": f"{BASE_URL}/aurora/site/",
            },
        )
        assert response.status_code == 404
        assert response.content == reference.content
        assert _header_list(response) == _header_list(reference)

    async def test_a_version_view_for_a_non_member_gets_the_neutral_404(self, client, environment):
        reference = await client.get("/aurora/bestaat-niet/")
        set_content_session_cookie(client, environment.app, sub="buitenstaander", sites=("/aurora/site/",))
        response = await client.get(
            f"/aurora/site/_version/{environment.world.site_live_id}/",
            headers={"If-None-Match": f'"{environment.world.site_live_id}"'},
        )
        assert response.status_code == 404
        assert response.content == reference.content
        assert _header_list(response) == _header_list(reference)


class TestHead:
    """HEAD is GET without the body (RFC 9110 §9.3.2): the same decision and
    the same headers, so a link checker or a monitor sees what a browser
    would, and a refusal stays the one neutral 404 (head_requests.py).

    httpx drops a HEAD body itself, so the empty body is asserted where the
    raw ASGI messages are read: here in the invalid-path test, and in
    test_head_requests.py."""

    async def test_a_page_answers_with_the_headers_of_the_get(self, client):
        for path in ("/aurora/site/", "/aurora/extern/stijl.css", "/aurora/site/_preview/pr-42/"):
            get = await client.get(path)
            head = await client.head(path)
            assert head.status_code == 200, path
            assert _header_list(head) == _header_list(get), path

    async def test_a_range_head_answers_like_the_range_get(self, client):
        get = await client.get("/aurora/site/diep/map/bestand.txt", headers={"Range": "bytes=1-2"})
        head = await client.head("/aurora/site/diep/map/bestand.txt", headers={"Range": "bytes=1-2"})
        assert head.status_code == get.status_code == 206
        assert _header_list(head) == _header_list(get)

    async def test_every_refusal_is_the_neutral_404_of_the_get(self, client):
        reference = await client.get("/aurora/bestaat-niet/")
        for path in (
            "/nergens/niks/",
            "/aurora/bestaat-niet/",
            "/aurora/geheim/",
            "/aurora/site/_preview/pr-999/",
            "/aurora/site/_version/geen-uuid/",
            "/aurora/zonder404/bestaat-niet",
            "/robots.txt/onbekend",
            "/aurora",
            "/bestaat-niet",
        ):
            head = await client.head(path)
            assert head.status_code == 404, path
            assert _header_list(head) == _header_list(reference), path

    async def test_an_invalid_path_is_the_neutral_404_too(self, client, environment):
        reference = await client.get("/aurora/bestaat-niet/")
        status, headers, body = await _raw_request(environment.app, "/aurora/site/..%2fx", method="HEAD")
        assert status == 404
        assert body == b""
        assert headers == _header_list(reference)

    async def test_a_foreign_subresource_is_refused_like_the_get(self, client):
        headers = {
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
            "Referer": f"{BASE_URL}/aurora/site/",
        }
        reference = await client.get("/aurora/bestaat-niet/")
        head = await client.head("/aurora/intern/stijl.css", headers=headers)
        assert head.status_code == 404
        assert _header_list(head) == _header_list(reference)

    async def test_an_anonymous_navigation_to_a_preview_gets_the_login_redirect(self, client):
        navigation = {"Sec-Fetch-Dest": "document"}
        get = await client.get("/aurora/site/_preview/pr-besloten/", headers=navigation)
        head = await client.head("/aurora/site/_preview/pr-besloten/", headers=navigation)
        assert head.status_code == get.status_code == 302
        assert head.headers["location"] == get.headers["location"]

    async def test_the_slash_redirect_and_the_304_answer_head_too(self, client, environment):
        redirect = await client.head("/aurora/site")
        assert redirect.status_code == 301
        assert redirect.headers["location"] == "/aurora/site/"
        etag = f'"{environment.world.site_live_id}"'
        conditional = await client.head("/aurora/site/", headers={"If-None-Match": etag})
        assert conditional.status_code == 304

    async def test_the_code_page_answers_head_without_its_form(self, client, environment):
        get = await client.get(f"/aurora/geheim/?key={environment.world.key_plain.split('.')[0]}")
        head = await client.head(f"/aurora/geheim/?key={environment.world.key_plain.split('.')[0]}")
        assert head.status_code == get.status_code == 200
        assert _header_list(head) == _header_list(get)

    async def test_a_secret_link_redeemed_by_head_sets_the_cookie_like_the_get(self, client, environment):
        """Redemption only checks the key and sets a cookie; nothing is used
        up, so a HEAD from a link previewer does what the click would."""
        head = await client.head(f"/aurora/geheim/?key={environment.world.key_plain}")
        assert head.status_code == 302
        assert head.headers["location"] == "/aurora/geheim/"
        assert head.headers["set-cookie"].startswith(f"{KEY_COOKIE}=")

    async def test_a_head_on_protected_content_counts_as_a_look(self, client, environment):
        """The gate does not tell HEAD from GET, so neither does the audit: a
        HEAD on non-public content is one row, like the page itself."""
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        assert (await client.head("/aurora/intern/")).status_code == 200
        rows = await _audit_rows(environment)
        assert [(row.result, row.refs["site"]) for row in rows] == [("allowed", "intern")]

    async def test_a_head_without_a_session_gets_the_refusal_of_the_get(self, client):
        get = await client.get("/aurora/intern/")
        head = await client.head("/aurora/intern/")
        assert head.status_code == get.status_code
        assert head.headers.get("location") == get.headers.get("location")


class TestKey:
    async def test_valid_key_becomes_redeemed_for_cookie_and_302_without_key(self, client, environment):
        response = await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        assert response.status_code == 302
        assert response.headers["location"] == "/aurora/geheim/"
        assert response.headers["cache-control"] == "no-store"
        assert response.content == b""
        set_cookie = response.headers["set-cookie"]
        cookie_value = set_cookie.split(";", 1)[0].removeprefix(f"{KEY_COOKIE}=")
        secret = environment.app.state.settings.session_secret
        assert check_signature(secret, cookie_value) == f"key:{environment.world.key_id}"
        assert "Path=/aurora/geheim/" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "Secure" in set_cookie
        # SameSite=none: a sandboxed page is cross-site with its own site.
        assert "SameSite=none" in set_cookie

        # The client took the cookie over: the follow-up request on the clean
        # URL yields the content with the private header set.
        followed = await client.get(response.headers["location"])
        assert followed.status_code == 200
        assert followed.content == SECRET_INDEX
        assert followed.headers["cache-control"] == "no-store"
        assert followed.headers["referrer-policy"] == "same-origin"
        assert "set-cookie" not in followed.headers

    async def test_a_redeem_verifies_the_key_once(self, client, environment, monkeypatch):
        """The gate proves the key; the cookie is signed from what it proved."""
        verified: list[str] = []
        verify = keys.verify

        async def counting_verify(db, site_id, value):
            verified.append(value)
            return await verify(db, site_id, value)

        monkeypatch.setattr(keys, "verify", counting_verify)
        response = await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")

        assert response.status_code == 302
        assert verified == [environment.world.key_plain]
        cookie_value = response.headers["set-cookie"].split(";", 1)[0].removeprefix(f"{KEY_COOKIE}=")
        secret = environment.app.state.settings.session_secret
        assert check_signature(secret, cookie_value) == f"key:{environment.world.key_id}"

    async def test_redeem_keeps_other_query_parameters_and_deep_path(self, client, environment):
        response = await client.get(f"/aurora/geheim/map/?utm=x&key={environment.world.key_plain}&b=1")
        assert response.status_code == 302
        assert response.headers["location"] == "/aurora/geheim/map/?utm=x&b=1"
        assert "key" not in response.headers["location"]

    async def test_redeem_on_preview_sets_cookie_on_preview_path(self, client, environment):
        async with environment.factory() as db:
            site = await db.scalar(select(Site).where(Site.slug == "geheim"))
            version = await db.get(Version, environment.world.secret_live_id)
            db.add(Preview(site_id=site.id, ref="pr-7", version_id=version.id))
            await db.commit()
        response = await client.get(f"/aurora/geheim/_preview/pr-7/?key={environment.world.key_plain}")
        assert response.status_code == 302
        assert response.headers["location"] == "/aurora/geheim/_preview/pr-7/"
        assert "Path=/aurora/geheim/_preview/pr-7/" in response.headers["set-cookie"]

    async def test_redeem_goes_for_if_none_match(self, client, environment):
        etag = f'"{environment.world.secret_live_id}"'
        response = await client.get(
            f"/aurora/geheim/?key={environment.world.key_plain}", headers={"If-None-Match": etag}
        )
        assert response.status_code == 302
        assert "set-cookie" in response.headers

    async def test_cookie_only_gives_afterwards_access(self, client, environment):
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/")
        response = await client.get("/aurora/geheim/")
        assert response.status_code == 200
        assert response.content == SECRET_INDEX
        # No fresh Set-Cookie without ?key=.
        assert "set-cookie" not in response.headers

    async def test_an_unverifiable_key_query_alongside_a_valid_cookie_sets_no_new_cookie(
        self, client, environment
    ):
        # Access already came in on the cookie; a garbage ?key= alongside it
        # must not crash and must not trigger a fresh Set-Cookie.
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/")
        response = await client.get("/aurora/geheim/?key=onbruikbaar.waarde")
        assert response.status_code == 200
        assert response.content == SECRET_INDEX
        assert "set-cookie" not in response.headers

    async def test_bare_key_id_as_cookie_is_neutral_404(self, client, environment):
        """The key id alone is no credential: only a cookie Toon signed itself counts."""
        client.cookies.set(KEY_COOKIE, str(environment.world.key_id), domain="toon.example", path="/")
        response = await client.get("/aurora/geheim/")
        assert response.status_code == 404

    async def test_tampered_key_cookie_is_neutral_404(self, client, environment):
        tampered = _signed_key_cookie(environment)[:-2] + "xx"
        client.cookies.set(KEY_COOKIE, tampered, domain="toon.example", path="/")
        response = await client.get("/aurora/geheim/")
        assert response.status_code == 404

    async def test_a_signature_without_the_key_purpose_prefix_is_neutral_404(self, client, environment):
        """A validly signed value for another purpose (e.g. what an older
        cookie, or a session cookie, would look like) must not be accepted as
        a key cookie: the purpose prefix, not just the signature, decides."""
        secret = environment.app.state.settings.session_secret
        unprefixed = sign(secret, str(environment.world.key_id))
        client.cookies.set(KEY_COOKIE, unprefixed, domain="toon.example", path="/")
        response = await client.get("/aurora/geheim/")
        assert response.status_code == 404

    @pytest.mark.parametrize("cookie", [KEY_COOKIE, CONTENT_SESSION_COOKIE])
    async def test_a_non_ascii_cookie_is_the_neutral_404_not_a_500(self, client, cookie):
        """A cookie arrives latin-1 decoded; a non-ASCII value must end in the
        same refusal as an anonymous visitor, byte for byte."""
        anonymous = await client.get("/aurora/geheim/")
        response = await client.get("/aurora/geheim/", headers={"cookie": f"{cookie}=\xe9.x".encode("latin-1")})
        assert response.status_code == 404
        assert response.content == anonymous.content

    async def test_invalid_key_is_neutral_404(self, client):
        # A value that does not start like a secret link; one that does leaves
        # the address instead (TestKeyNeverReachesAPage).
        response = await client.get("/aurora/geheim/?key=fout.sleutelwaarde")
        assert response.status_code == 404
        assert "set-cookie" not in response.headers

    async def test_revoked_key_stops_working_even_with_a_valid_cookie(self, client, environment):
        redeemed = await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        assert redeemed.status_code == 302

        async with environment.factory() as db:
            assert await keys.revoke(db, environment.world.key_id)
            await db.commit()

        response = await client.get("/aurora/geheim/")
        assert response.status_code == 404

    async def test_asset_under_key_also_private(self, client, environment):
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/")
        response = await client.get("/aurora/geheim/map/")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"


class TestPreview:
    async def test_preview_serves_preview_version_with_noindex(self, client, environment):
        response = await client.get("/aurora/site/_preview/pr-42/")
        assert response.status_code == 200
        assert response.content == PREVIEW_INDEX
        assert response.headers["etag"] == f'"{environment.world.preview_version_id}"'
        assert response.headers["x-robots-tag"] == "noindex, nofollow"
        # Public preview (inherits public): no private prefix.
        assert response.headers["cache-control"] == "no-cache, must-revalidate"

    async def test_login_gated_preview_anonymous_neutral_404(self, client):
        # Override sso: for an anonymous visitor no login redirect but a neutral 404.
        response = await client.get("/aurora/site/_preview/pr-besloten/")
        assert response.status_code == 404
        assert "location" not in response.headers

    async def test_login_gated_preview_with_session(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/site/",))
        response = await client.get("/aurora/site/_preview/pr-besloten/")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-robots-tag"] == "noindex, nofollow"

    async def test_unknown_preview_neutral_404(self, client):
        response = await client.get("/aurora/site/_preview/pr-999/")
        assert response.status_code == 404


class TestVersionView:
    async def test_active_group_member_sees_version(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        response = await client.get(f"/aurora/site/_version/{environment.world.preview_version_id}/")
        assert response.status_code == 200
        assert response.content == PREVIEW_INDEX
        # Never stored for _version views, also of a public site, plus noindex.
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-robots-tag"] == "noindex, nofollow"

    async def test_anonymous_neutral_404(self, client, environment):
        response = await client.get(f"/aurora/site/_version/{environment.world.site_live_id}/")
        assert response.status_code == 404

    async def test_invalid_uuid_neutral_404(self, client):
        response = await client.get("/aurora/site/_version/geen-uuid/")
        assert response.status_code == 404

    async def test_not_member_neutral_404(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="buitenstaander", sites=("/aurora/site/",))
        response = await client.get(f"/aurora/site/_version/{environment.world.site_live_id}/")
        assert response.status_code == 404


class TestExternalSources:
    """The per-site "externe bronnen toestaan": on by default, and switching it
    off narrows the content CSP on every response that carries it."""

    async def test_a_site_that_switched_it_off_gets_the_strict_policy(self, client):
        response = await client.get("/aurora/site/")
        assert response.headers["content-security-policy"] == FULL_CSP

    async def test_live_page_and_asset_get_the_external_policy_by_default(self, client):
        for path in ("/aurora/extern/", "/aurora/extern/stijl.css"):
            response = await client.get(path)
            assert response.status_code == 200, path
            assert response.headers["content-security-policy"] == EXTERNAL_CSP, path

    async def test_preview_gets_the_external_policy(self, client):
        response = await client.get("/aurora/extern/_preview/pr-extern/")
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == EXTERNAL_CSP

    async def test_version_view_gets_the_external_policy(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/extern/",))
        response = await client.get(f"/aurora/extern/_version/{environment.world.external_live_id}/")
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == EXTERNAL_CSP

    async def test_neutral_404_keeps_the_strict_policy(self, client):
        """The 404 stays byte-identical whatever a site allows; it may not
        become a way to tell which site a path belonged to."""
        response = await client.get("/aurora/extern/bestaat-niet/")
        assert response.status_code == 404
        assert response.headers["content-security-policy"] == PLATFORM_CSP


class TestSandbox:
    """The per-site shielding: on by default, and it adds the sandbox directive
    to every response that carries the content CSP."""

    async def test_a_site_that_switched_it_off_gets_the_policy_without_sandbox(self, client):
        response = await client.get("/aurora/site/")
        assert "sandbox" not in response.headers["content-security-policy"]

    async def test_live_page_and_asset_get_the_sandbox_by_default(self, client):
        for path in ("/aurora/afgeschermd/", "/aurora/afgeschermd/stijl.css"):
            response = await client.get(path)
            assert response.status_code == 200, path
            assert response.headers["content-security-policy"] == SANDBOX_CSP, path

    async def test_preview_gets_the_sandbox(self, client):
        response = await client.get("/aurora/afgeschermd/_preview/pr-afgeschermd/")
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == SANDBOX_CSP

    async def test_version_view_gets_the_sandbox(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/afgeschermd/",))
        response = await client.get(
            f"/aurora/afgeschermd/_version/{environment.world.sandboxed_live_id}/"
        )
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == SANDBOX_CSP

    async def test_it_rides_along_with_external_sources(self, client, environment):
        """The two switches are independent, so a site with both on has to get
        both additions rather than whichever the code looked at last."""
        async with environment.factory() as db:
            site = (await db.scalars(select(Site).where(Site.slug == "afgeschermd"))).one()
            site.external_sources = True
            await db.commit()
        response = await client.get("/aurora/afgeschermd/")
        assert response.headers["content-security-policy"] == EXTERNAL_CSP + SANDBOX_DIRECTIVE

    async def test_neutral_404_keeps_the_policy_without_sandbox(self, client):
        """The 404 stays byte-identical whatever a site sets; it may not become
        a way to tell which site a path belonged to."""
        response = await client.get("/aurora/afgeschermd/bestaat-niet/")
        assert response.status_code == 404
        assert response.headers["content-security-policy"] == PLATFORM_CSP


class TestSandboxedOwnSubresource:
    """The sandbox gives the document an opaque origin, which makes it
    cross-site with its own site: its stylesheets, scripts and images arrive
    without a Referer, without an Origin and as `Sec-Fetch-Site: cross-site`.
    A non-public site has to serve them anyway, or it loses every asset it
    has.
    """

    # What a browser sends for a subresource of a sandboxed page. Measured,
    # not assumed: no Referer, and cross-site even though the URL is the
    # page's own site.
    OWN_SUBRESOURCE: ClassVar[dict[str, str]] = {
        "Sec-Fetch-Site": "cross-site",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Dest": "style",
    }

    @staticmethod
    async def _sandbox_on(environment, slug: str) -> None:
        async with environment.factory() as db:
            site = (await db.scalars(select(Site).where(Site.slug == slug))).one()
            site.sandbox = True
            await db.commit()

    async def test_a_member_gets_the_sites_own_asset(self, client, environment):
        await self._sandbox_on(environment, "intern")
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/intern/",))
        response = await client.get("/aurora/intern/stijl.css", headers=self.OWN_SUBRESOURCE)
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == SANDBOX_CSP

    async def test_a_secret_link_site_gets_its_own_asset(self, client, environment):
        await self._sandbox_on(environment, "geheim")
        await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        response = await client.get("/aurora/geheim/stijl.css", headers=self.OWN_SUBRESOURCE)
        assert response.status_code == 200

    async def test_without_a_credential_it_is_still_refused(self, client, environment):
        """The shape is not a credential of its own: an anonymous request in
        exactly the same shape keeps the neutral 404."""
        await self._sandbox_on(environment, "geheim")
        response = await client.get("/aurora/geheim/stijl.css", headers=self.OWN_SUBRESOURCE)
        assert response.status_code == 404
        assert response.content == b"Niet gevonden\n"

    async def test_the_cookies_it_needs_are_ones_a_browser_sends_cross_site(
        self, client, environment
    ):
        """Whatever the serving layer hands a visitor of a non-public site has
        to survive the trip from an opaque origin, so SameSite=none with
        Secure. Under Lax the browser withholds it and the page loads without
        a single one of its own assets."""
        response = await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        set_cookie = response.headers["set-cookie"]
        assert "SameSite=none" in set_cookie
        assert "Secure" in set_cookie


class TestCorsOnPublicContent:
    """A shielded page fetches its fonts, modules and data as `Origin: null`
    without a cookie. Public content answers that with the CORS header, and
    nothing else on the content host does: `null` is the origin of every
    sandboxed page, so it never says which site is asking."""

    CORS_FETCH: ClassVar[dict[str, str]] = {
        "Origin": "null",
        "Sec-Fetch-Site": "cross-site",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "script",
    }
    # A visitor who opens the file, with the cookie that a fetch leaves out.
    OWN: ClassVar[dict[str, str]] = {"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document"}

    @staticmethod
    async def _set_base(environment, slug: str, base: AccessBase) -> None:
        async with environment.factory() as db:
            site = (await db.scalars(select(Site).where(Site.slug == slug))).one()
            site.access_base = base
            await db.commit()

    @staticmethod
    def _assert_without(response: httpx.Response, status: int) -> None:
        assert response.status_code == status
        assert not [name for name in response.headers if name.startswith("access-control-")]

    @pytest.mark.parametrize(
        "path",
        [
            "/aurora/afgeschermd/stijl.css",
            "/aurora/afgeschermd/",
            "/aurora/afgeschermd/_preview/pr-afgeschermd/",
            # Without the shielding as well: a file cached for a year has to
            # keep working once the shielding is turned on.
            "/aurora/site/app.mjs",
        ],
    )
    async def test_public_content_may_be_read_without_credentials(self, client, path):
        response = await client.get(path, headers=self.CORS_FETCH)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == "*"
        assert "access-control-allow-credentials" not in response.headers

    async def test_a_304_repeats_it(self, client):
        etag = (await client.get("/aurora/afgeschermd/stijl.css")).headers["etag"]
        response = await client.get(
            "/aurora/afgeschermd/stijl.css", headers={**self.CORS_FETCH, "If-None-Match": etag}
        )
        assert response.status_code == 304
        assert response.headers["access-control-allow-origin"] == "*"

    async def test_the_404_page_of_a_public_site_has_it(self, client):
        response = await client.get("/aurora/site/bestaat-niet.json", headers=self.CORS_FETCH)
        assert response.status_code == 404
        assert response.content == SITE_404
        assert response.headers["access-control-allow-origin"] == "*"

    async def test_the_redirects_on_the_way_to_a_public_file_have_it(self, client, environment):
        directory = await client.get("/aurora/site/docs", headers=self.CORS_FETCH)
        assert directory.status_code == 301
        assert directory.headers["access-control-allow-origin"] == "*"
        await _rename_site(environment, "site", "nieuw")
        moved = await client.get("/aurora/site/app.mjs", headers=self.CORS_FETCH)
        assert moved.status_code == 301
        assert moved.headers["access-control-allow-origin"] == "*"

    @pytest.mark.parametrize("base", [AccessBase.SSO, AccessBase.SITE_TEAM])
    async def test_a_member_of_a_non_public_site_gets_the_file_without_it(self, client, environment, base):
        await self._set_base(environment, "site", base)
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        self._assert_without(await client.get("/aurora/site/app.mjs", headers=self.OWN), 200)
        self._assert_without(await client.get("/aurora/site/docs", headers=self.OWN), 301)
        self._assert_without(await client.get("/aurora/site/bestaat-niet.json", headers=self.OWN), 404)
        await _rename_site(environment, "site", "nieuw")
        self._assert_without(await client.get("/aurora/site/app.mjs", headers=self.OWN), 301)

    async def test_a_secret_link_opens_the_file_without_it(self, client, environment):
        await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        self._assert_without(await client.get("/aurora/geheim/stijl.css"), 200)

    async def test_a_non_public_preview_of_a_public_site_has_none(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        self._assert_without(await client.get("/aurora/site/_preview/pr-besloten/", headers=self.OWN), 200)

    async def test_a_version_view_of_a_public_site_has_none(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        path = f"/aurora/site/_version/{environment.world.site_live_id}"
        self._assert_without(await client.get(f"{path}/app.mjs", headers=self.OWN), 200)
        self._assert_without(await client.get(f"{path}/docs", headers=self.OWN), 301)

    async def test_refusals_say_nothing_about_it(self, client):
        """A refusal with the header would tell a page which paths exist."""
        for path in ("/aurora/intern/stijl.css", "/aurora/geheim/stijl.css", "/aurora/bestaat-niet/app.mjs"):
            response = await client.get(path, headers=self.CORS_FETCH)
            assert response.status_code in (302, 404), path
            assert "access-control-allow-origin" not in response.headers, path


class TestNeutral404ByteIdentical:
    async def test_all_refusal_variants_are_byte_identical(self, client, environment):
        paths = [
            "/nergens/niks/",  # unknown group
            "/aurora/bestaat-niet/",  # unknown site
            "/aurora/leeg/",  # public site without a live version
            "/aurora/geheim/",  # refusal (key, anonymous)
            "/aurora/geheim/?key=fout.fout",  # invalid key
            "/aurora/site/_preview/pr-999/",  # unknown preview
            "/aurora/site/_preview/pr-besloten/",  # login-gated preview, anonymous
            "/aurora/site/_version/geen-uuid/",  # invalid version id
            f"/aurora/site/_version/{uuid.uuid4()}/",  # version without membership
            "/aurora/zonder404/bestaat-niet",  # allowed, file missing, no 404.html
            "/robots.txt/onbekend",  # reserved slug
        ]
        responses_ = [await client.get(path) for path in paths]
        ref = responses_[0]
        assert ref.status_code == 404
        for path, response in zip(paths, responses_, strict=True):
            assert response.status_code == 404, path
            assert response.content == ref.content, path
            assert _header_list(response) == _header_list(ref), path

    async def test_also_path_validation_404_is_identical(self, client, environment):
        via_client = await client.get("/nergens/niks/")
        status, headers, body = await _raw_request(environment.app, "/aurora/site/..%2fx")
        assert status == 404
        assert body == via_client.content
        assert headers == _header_list(via_client)


class TestServiceWorkerScript:
    """A service worker that a site registers on its own path sees every
    navigation under that path before the server does, a secret link in the
    query included. No site gets to register one: the script request is the
    neutral 404, before anything else and without an audit row, like a
    routing miss."""

    REGISTRATIONS: ClassVar[list[dict[str, str]]] = [
        {"Service-Worker": "script"},
        {"Sec-Fetch-Dest": "serviceworker"},
        {"Service-Worker": " SCRIPT "},
    ]

    @staticmethod
    def _served_paths(environment: Environment) -> list[str]:
        return [
            "/aurora/site/",
            "/aurora/site/app.mjs",
            "/aurora/site/_preview/pr-42/",
            f"/aurora/site/_version/{environment.world.site_live_id}/",
        ]

    @staticmethod
    def _site_member(client, environment: Environment) -> None:
        # So that the _version view, too, is served without the header.
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))

    async def test_a_registration_gets_the_neutral_404(self, client, environment):
        reference = await client.get("/nergens/niks/")
        self._site_member(client, environment)
        for path in self._served_paths(environment):
            for headers in self.REGISTRATIONS:
                response = await client.get(path, headers=headers)
                assert response.status_code == 404, (path, headers)
                assert response.content == reference.content, (path, headers)
                assert _header_list(response) == _header_list(reference), (path, headers)

    async def test_a_registration_with_a_link_gets_the_neutral_404_too(self, client, environment):
        """Before the key leaves: a 302 would tell a registration that a site
        answers there."""
        reference = await client.get("/nergens/niks/")
        for headers in self.REGISTRATIONS:
            response = await client.get(f"/aurora/site/sw.js?key={environment.world.key_plain}", headers=headers)
            assert response.status_code == 404, headers
            assert response.content == reference.content, headers
            assert _header_list(response) == _header_list(reference), headers

    async def test_the_same_paths_are_served_without_it(self, client, environment):
        self._site_member(client, environment)
        for path in self._served_paths(environment):
            assert (await client.get(path)).status_code == 200, path

    async def test_content_varies_on_the_header(self, client, environment):
        """A registration may be answered from the HTTP cache
        (`updateViaCache: 'all'`); without `Vary` that is whatever a plain
        request for the same script left there, and the refusal never runs."""
        etag = f'"{environment.world.site_live_id}"'
        for path, headers in (
            ("/aurora/site/", {}),
            ("/aurora/site/app.mjs", {}),
            ("/aurora/site/app.mjs", {"If-None-Match": etag}),
        ):
            response = await client.get(path, headers=headers)
            assert response.status_code in (200, 304), path
            assert response.headers["vary"] == "Service-Worker", (path, headers)

    async def test_a_refused_registration_writes_no_audit_row(self, client, environment):
        """Not for an allowed _version view, not for a login redirect and not
        for an unknown site, all of which the gate would otherwise log."""
        self._site_member(client, environment)
        for path in [*self._served_paths(environment), "/aurora/intern/", "/aurora/bestaat-niet/"]:
            for headers in self.REGISTRATIONS:
                assert (await client.get(path, headers=headers)).status_code == 404, (path, headers)
        assert await _audit_rows(environment) == []


class TestKeyNeverReachesAPage:
    """A page can read its own address, and the tab's history keeps it for
    every later page on this host. So a `key` in the shape of a secret link
    leaves the URL on every answer but two: its redemption on its own site,
    and the login redirect, which never carried it. A selector alone leaves
    an allowed page too, and stays on a refusal, where the code page needs
    it."""

    NAVIGATION: ClassVar[dict[str, str]] = {"Sec-Fetch-Dest": "document"}
    SUBRESOURCE: ClassVar[dict[str, str]] = {
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
        "Referer": f"{BASE_URL}/aurora/site/",
    }

    @staticmethod
    def _selector(environment: Environment) -> str:
        return environment.world.key_plain.split(".")[0]

    @classmethod
    def _wrong_key(cls, environment: Environment) -> str:
        """The secret-link site's own selector with a code that is not its own."""
        return f"{cls._selector(environment)}.{'A' * keys.VERIFIER_LENGTH}"

    @staticmethod
    def _assert_taken_out(response: httpx.Response, location: str) -> None:
        assert response.status_code == 302
        assert response.headers["location"] == location
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
        assert response.content == b""

    @staticmethod
    def _without_location(response: httpx.Response) -> list[tuple[str, str]]:
        return [(k, v) for k, v in _header_list(response) if k != "location"]

    async def test_a_link_for_another_site_leaves_a_public_page(self, client, environment):
        response = await client.get(f"/aurora/site/docs/?a=1&key={environment.world.key_plain}&b=2")
        self._assert_taken_out(response, "/aurora/site/docs/?a=1&b=2")
        followed = await client.get(response.headers["location"])
        assert followed.status_code == 200
        assert followed.content == b"<h1>docs</h1>"

    async def test_a_selector_alone_leaves_an_allowed_page(self, client, environment):
        response = await client.get(f"/aurora/site/?key={self._selector(environment)}&x=1")
        self._assert_taken_out(response, "/aurora/site/?x=1")

    @pytest.mark.parametrize("query", ["key={key}&key=foo", "key=foo&key={key}"])
    async def test_every_key_value_counts(self, client, environment, query):
        """The gate reads the last `key` and a page's URLSearchParams the
        first: whichever of them carries the link, it goes."""
        response = await client.get(f"/aurora/site/?{query.format(key=environment.world.key_plain)}")
        self._assert_taken_out(response, "/aurora/site/")

    @pytest.mark.parametrize("junk", [")", ".", "%20", "%3E"])
    async def test_a_link_with_what_a_mail_client_left_behind_leaves_too(self, client, environment, junk):
        response = await client.get(f"/aurora/site/?key={environment.world.key_plain}{junk}")
        self._assert_taken_out(response, "/aurora/site/")

    @pytest.mark.parametrize("cut", [1, keys.VERIFIER_LENGTH])
    async def test_a_link_cut_short_or_mangled_leaves_too(self, client, environment, cut):
        """One character short still hands the page all but one character of
        the code; the selector and the dot alone are where a link starts."""
        link = environment.world.key_plain
        for value in (link[:-cut], f"{link[:-1]}_"):
            response = await client.get(f"/aurora/site/?key={value}")
            self._assert_taken_out(response, "/aurora/site/")

    async def test_a_logged_in_visitor_loses_a_link_meant_for_another_site(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        response = await client.get(f"/aurora/intern/?key={environment.world.key_plain}", headers=self.NAVIGATION)
        self._assert_taken_out(response, "/aurora/intern/")
        followed = await client.get(response.headers["location"], headers=self.NAVIGATION)
        assert followed.status_code == 200
        assert followed.content == b"<h1>intern</h1>"

    @pytest.mark.parametrize("shape", ["link", "selector"])
    async def test_a_preview_and_a_version_view_lose_it_too(self, client, environment, shape):
        value = environment.world.key_plain if shape == "link" else self._selector(environment)
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        for path in ("/aurora/site/_preview/pr-42/", f"/aurora/site/_version/{environment.world.site_live_id}/"):
            self._assert_taken_out(await client.get(f"{path}?key={value}"), path)
            assert (await client.get(path)).status_code == 200, path

    async def test_one_look_is_one_audit_row(self, client, environment):
        """The answer that takes the key out is no view yet; the request it
        sends the visitor on to is, as after a redeemed link."""
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        path = f"/aurora/site/_version/{environment.world.site_live_id}/"
        await client.get(f"{path}?key={environment.world.key_plain}")
        assert await _audit_rows(environment) == []
        await client.get(path)
        assert [row.result for row in await _audit_rows(environment)] == ["allowed"]

    async def test_it_leaves_before_the_site_answers_for_itself(self, client, environment):
        """A directory redirect would carry the query along, a 304 would leave
        the address as it is, and the site's own 404.html is a page of the
        site like any other."""
        key = environment.world.key_plain
        self._assert_taken_out(await client.get(f"/aurora/site/docs?key={key}"), "/aurora/site/docs")
        self._assert_taken_out(await client.get(f"/aurora/site/bestaat-niet?key={key}"), "/aurora/site/bestaat-niet")
        etag = f'"{environment.world.site_live_id}"'
        conditional = await client.get(f"/aurora/site/?key={key}", headers={"If-None-Match": etag})
        self._assert_taken_out(conditional, "/aurora/site/")

    async def test_a_refused_link_leaves_once_the_refusal_is_logged(self, client, environment):
        response = await client.get(f"/aurora/geheim/?key={self._wrong_key(environment)}", headers=self.NAVIGATION)
        self._assert_taken_out(response, "/aurora/geheim/")
        rows = await _audit_rows(environment)
        assert [(row.result, row.reason_code) for row in rows] == [("refused", "KEY_INVALID")]
        followed = await client.get(response.headers["location"], headers=self.NAVIGATION)
        assert followed.status_code == 404
        assert followed.content == b"Niet gevonden\n"
        # Two rows for one refused link: the refusal, then the request without it.
        rows = await _audit_rows(environment)
        assert [(row.result, row.reason_code) for row in rows] == [
            ("refused", "KEY_INVALID"),
            ("refused", "NO_ACCESS"),
        ]

    async def test_a_link_beside_a_selector_leaves_with_the_refusal_of_the_gate(self, client, environment):
        """No code page beside a whole link: the gate's own refusal stands,
        and that is the reason the log keeps."""
        query = f"key={self._wrong_key(environment)}&key={self._selector(environment)}"
        response = await client.get(f"/aurora/geheim/?{query}")
        self._assert_taken_out(response, "/aurora/geheim/")
        rows = await _audit_rows(environment)
        assert [(row.result, row.reason_code) for row in rows] == [("refused", "KEY_INVALID")]

    async def test_a_link_beside_a_selector_keeps_the_login_redirect(self, client, environment):
        async with environment.factory() as db:
            site = await db.scalar(select(Site).where(Site.slug == "geheim"))
            site.access_base = AccessBase.SSO
            await db.commit()
        query = f"key={self._wrong_key(environment)}&key={self._selector(environment)}"
        response = await client.get(f"/aurora/geheim/?{query}", headers=self.NAVIGATION)
        assert response.status_code == 302
        assert response.headers["location"] == "/-/login?returnTo=%2Faurora%2Fgeheim%2F"
        rows = await _audit_rows(environment)
        assert [(row.result, row.reason_code) for row in rows] == [("login_redirect", "LOGIN_REQUIRED")]

    async def test_a_foreign_subresource_gets_the_answer_of_a_site_that_does_not_exist(self, client, environment):
        """Were this refusal the neutral 404 while every other answer to a
        link is the 302, the difference would say which sites exist."""
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        key = environment.world.key_plain
        response = await client.get(f"/aurora/intern/stijl.css?key={key}", headers=self.SUBRESOURCE)
        unknown = await client.get(f"/aurora/bestaat-niet/stijl.css?key={key}", headers=self.SUBRESOURCE)
        self._assert_taken_out(response, "/aurora/intern/stijl.css")
        self._assert_taken_out(unknown, "/aurora/bestaat-niet/stijl.css")
        assert self._without_location(response) == self._without_location(unknown)
        rows = await _audit_rows(environment)
        assert [row.reason_code for row in rows] == ["FOREIGN_SUBRESOURCE", "UNKNOWN_SITE"]

    async def test_an_invalid_path_loses_it_too(self, client, environment):
        response = await client.get(f"/aurora/site/a%5cb?key={environment.world.key_plain}")
        self._assert_taken_out(response, "/aurora/site/a%5Cb")
        assert [row.reason_code for row in await _audit_rows(environment)] == ["PATH_INVALID"]

    async def test_an_inconsistent_allow_loses_it_too(self, client, environment, monkeypatch):
        async def fake_decide(db, group_slug, site_slug, visitor):
            return allow(uuid.uuid4(), AccessPolicy(AccessBase.PUBLIC))

        monkeypatch.setattr(gate, "decide", fake_decide)
        response = await client.get(f"/aurora/site/?key={environment.world.key_plain}")
        self._assert_taken_out(response, "/aurora/site/")
        assert [row.reason_code for row in await _audit_rows(environment)] == ["UNKNOWN_STORAGE"]

    async def test_a_refused_preview_or_version_view_then_goes_to_the_login(self, client, environment):
        """With the key out, the anonymous navigation that follows is one the
        first-visit rule answers, as it does for every such path."""
        for path in ("/aurora/site/_preview/pr-besloten/", f"/aurora/site/_version/{environment.world.site_live_id}/"):
            response = await client.get(f"{path}?key={environment.world.key_plain}", headers=self.NAVIGATION)
            self._assert_taken_out(response, path)
            followed = await client.get(path, headers=self.NAVIGATION)
            assert followed.status_code == 302, path
            assert followed.headers["location"] == f"/-/login?returnTo={quote(path, safe='')}", path

    async def test_the_answer_does_not_depend_on_what_exists(self, client, environment):
        """The same 302 for an address with nothing behind it as for a real
        site, refused or allowed: byte for byte, apart from the Location that
        is the requested path itself."""
        key = environment.world.key_plain
        requests_ = [
            ("/nergens/niks/", key),  # unknown group
            ("/aurora/bestaat-niet/", key),  # unknown site
            ("/aurora/leeg/", key),  # site without a live version
            ("/aurora/geheim/", self._wrong_key(environment)),  # secret-link site, wrong code
            ("/aurora/geheim/", "Zz99Yy88." + "A" * keys.VERIFIER_LENGTH),  # unknown selector
            ("/aurora/site/_preview/pr-999/", key),  # unknown preview
            ("/aurora/site/_version/geen-uuid/", key),  # invalid version id
            ("/aurora/site/", key),  # public page, allowed
        ]
        responses_ = [await client.get(f"{path}?key={value}", headers=self.NAVIGATION) for path, value in requests_]
        reference = responses_[0]
        for (path, _), response in zip(requests_, responses_, strict=True):
            self._assert_taken_out(response, path)
            assert response.content == reference.content, path
            assert self._without_location(response) == self._without_location(reference), path

    @pytest.mark.parametrize(
        "path",
        [
            "/robots.txt/onbekend/",  # platform namespace: a reserved slug
            "/-/x/y/",  # platform namespace: the platform segment
            "/aurora",  # a path no route claims
            "//evil.example/x/",  # and one that starts with an empty segment
        ],
    )
    async def test_a_path_that_cannot_be_a_site_keeps_the_neutral_404(self, client, environment, path):
        """No link is meant for such a path, and a target built from one
        could leave the host: `//evil.example/x/` is protocol-relative."""
        reference = await client.get("/nergens/niks/")
        response = await client.get(f"{BASE_URL}{path}?key={environment.world.key_plain}")
        assert response.status_code == 404
        assert response.content == reference.content
        assert _header_list(response) == _header_list(reference)

    async def test_its_own_site_still_redeems_it_and_drops_every_key(self, client, environment):
        response = await client.get(f"/aurora/geheim/?key=foo&key={environment.world.key_plain}&x=1")
        assert response.status_code == 302
        assert response.headers["location"] == "/aurora/geheim/?x=1"
        assert "Path=/aurora/geheim/" in response.headers["set-cookie"]

    async def test_the_login_redirect_never_carried_it(self, client, environment):
        response = await client.get(
            f"/aurora/intern/?key={environment.world.key_plain}&x=1", headers=self.NAVIGATION
        )
        assert response.status_code == 302
        assert response.headers["location"] == "/-/login?returnTo=%2Faurora%2Fintern%2F%3Fx%3D1"

    async def test_a_selector_alone_stays_where_the_code_page_needs_it(self, client, environment):
        selector = self._selector(environment)
        response = await client.get(f"/aurora/geheim/?key={selector}")
        assert response.status_code == 200
        assert 'name="code"' in response.text
        assert f'value="{selector}"' in response.text

    async def test_a_selector_alone_on_a_refused_preview_stays_the_neutral_404(self, client, environment):
        async with environment.factory() as db:
            site = await db.scalar(select(Site).where(Site.slug == "geheim"))
            db.add(Preview(site_id=site.id, ref="pr-7", version_id=environment.world.secret_live_id))
            await db.commit()
        reference = await client.get("/nergens/niks/")
        response = await client.get(
            f"/aurora/geheim/_preview/pr-7/?key={self._selector(environment)}", headers=self.NAVIGATION
        )
        assert response.status_code == 404
        assert response.content == reference.content
        assert _header_list(response) == _header_list(reference)

    @pytest.mark.parametrize("query", ["key=foo", "key=fout.fout", "key=abcdefg.kort", "KEY={key}"])
    async def test_what_is_no_secret_link_stays(self, client, environment, query):
        """Another value under `key`, or the link under another spelling of
        the name: redeeming is case-sensitive, and so is this."""
        response = await client.get(f"/aurora/site/?{query.format(key=environment.world.key_plain)}")
        assert response.status_code == 200
        assert response.content == SITE_INDEX


class TestRedirectTargets:
    """Every target serving builds out of the request (the 302 that takes a
    key out, a login returnTo, both slash redirects) keeps the path as it
    was asked for. An encoded `?` or `#` in the path may not move part of it
    into the query or the fragment, where an encoded `?` turned `key=` into a
    parameter named `?key` that no filter recognised; nor may `%25` come
    back as a bare `%`."""

    NAVIGATION: ClassVar[dict[str, str]] = {"Sec-Fetch-Dest": "document"}

    @staticmethod
    def _directory(environment: Environment, name: str) -> None:
        directory = environment.store.root / environment.world.site_storage / name
        directory.mkdir()
        (directory / "index.html").write_bytes(b"<h1>map</h1>")

    async def test_an_encoded_question_mark_cannot_smuggle_the_link_past_the_filter(self, client, environment):
        key = environment.world.key_plain

        taken_out = await client.get(f"/aurora/site/a%3F?key={key}")
        assert taken_out.status_code == 302
        assert taken_out.headers["location"] == "/aurora/site/a%3F"
        followed = await client.get(taken_out.headers["location"])
        assert followed.status_code == 404
        assert followed.content == SITE_404
        assert "key" not in str(followed.request.url)

        login = await client.get(f"/aurora/intern/a%3F?key={key}", headers=self.NAVIGATION)
        assert login.status_code == 302
        assert login.headers["location"] == "/-/login?returnTo=%2Faurora%2Fintern%2Fa%253F"

        # The lexical 301 passes the link on under its own name, so the
        # request after it can take it out.
        slash = await client.get(f"/aurora/site%3F?key={key}")
        assert slash.status_code == 301
        assert slash.headers["location"] == f"/aurora/site%3F/?key={key}"
        assert slash.headers["cache-control"] == "no-store"
        after_slash = await client.get(slash.headers["location"])
        assert after_slash.status_code == 302
        assert after_slash.headers["location"] == "/aurora/site%3F/"

    @pytest.mark.parametrize(("encoded", "name"), [("a%23x", "a#x"), ("a%2541", "a%41")])
    async def test_an_encoded_hash_or_percent_stays_encoded(self, client, environment, encoded, name):
        key = environment.world.key_plain
        taken_out = await client.get(f"/aurora/site/{encoded}?key={key}")
        assert taken_out.headers["location"] == f"/aurora/site/{encoded}"

        login = await client.get(f"/aurora/intern/{encoded}?x=1", headers=self.NAVIGATION)
        assert login.headers["location"] == f"/-/login?returnTo={quote(f'/aurora/intern/{encoded}?x=1', safe='')}"

        lexical = await client.get(f"/aurora/{encoded}")
        assert lexical.status_code == 301
        assert lexical.headers["location"] == f"/aurora/{encoded}/"

        self._directory(environment, name)
        directory = await client.get(f"/aurora/site/{encoded}")
        assert directory.status_code == 301
        assert directory.headers["location"] == f"/aurora/site/{encoded}/"
        assert (await client.get(directory.headers["location"])).content == b"<h1>map</h1>"

    @pytest.mark.parametrize("path", ["/aurora/site/docs", "/aurora/site"])
    async def test_a_slash_redirect_passes_the_query_on_as_it_came(self, client, path):
        response = await client.get(f"{path}?x=a+b%2Bc&y&key=foo")
        assert response.status_code == 301
        assert response.headers["location"] == f"{path}/?x=a+b%2Bc&y&key=foo"


class TestSiteScopedSession:
    """The content session cookie carries `Path=/{group}/{site}/`, so a
    request aimed at a site this browser has not opened carries no session and
    the gate sees an anonymous visitor. No header is read for this, and that
    is the point: nothing here can be shaped by the page that asks. It is not
    the whole site boundary, because a cookie path is matched against the
    requested URL and not against the asking page, so a site the visitor has
    opened does have a cookie that goes along; `_foreign_subresource` and the
    origin per site are what hold there.
    """

    async def test_the_site_it_was_issued_for_keeps_working(self, client, environment):
        set_content_session_cookie(
            client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",)
        )
        assert (await client.get("/aurora/intern/")).status_code == 200
        assert (await client.get("/aurora/intern/stijl.css")).status_code == 200

    async def test_a_session_for_one_site_is_anonymous_on_another(self, client, environment):
        set_content_session_cookie(
            client, environment.app, sub="willekeurige-kijker", sites=("/aurora/site/",)
        )
        response = await client.get("/aurora/intern/")
        assert response.status_code == 302
        assert response.headers["location"].startswith("/-/login?")

    async def test_the_refusal_is_the_missing_cookie_and_not_the_referer_guard(self, client, environment):
        """The same request as the fetch this fixes, but with no fetch
        metadata, so `_foreign_subresource` returns False and cannot be what
        refuses it. What is left is a visitor without a session."""
        set_content_session_cookie(
            client, environment.app, sub="willekeurige-kijker", sites=("/aurora/site/",)
        )
        response = await client.get("/aurora/intern/", headers={"Referer": f"{BASE_URL}/aurora/site/"})
        assert response.status_code == 302
        rows = await _audit_rows(environment)
        assert [(row.result, row.reason_code) for row in rows] == [("login_redirect", "LOGIN_REQUIRED")]


class TestFirstVisitToPreviewOrVersion:
    """Neither route hands an anonymous visitor a login redirect of its own,
    and a site without a live version has no live route that could, so a
    member's first request to a preview would be the neutral 404 although
    logging in would let them in. Every anonymous top-level navigation to one
    of these routes therefore goes to the login, whether or not anything
    exists behind the path."""

    NAVIGATION: ClassVar[dict[str, str]] = {"Sec-Fetch-Dest": "document"}

    async def test_a_member_without_the_site_cookie_is_sent_to_the_login(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief")
        path = f"/aurora/site/_version/{environment.world.site_live_id}/"
        response = await client.get(path, headers=self.NAVIGATION)
        assert response.status_code == 302
        assert response.headers["location"] == f"/-/login?returnTo={quote(path, safe='')}"

    async def test_a_preview_likewise(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker")
        response = await client.get("/aurora/site/_preview/pr-besloten/", headers=self.NAVIGATION)
        assert response.status_code == 302

    async def test_an_anonymous_visitor_is_sent_to_the_login(self, client, environment):
        """No content session anywhere, as after logging in on the admin host
        only: the case this redirect exists for."""
        for path in (
            f"/aurora/site/_version/{environment.world.site_live_id}/",
            "/aurora/site/_preview/pr-besloten/",
        ):
            response = await client.get(path, headers=self.NAVIGATION)
            assert response.status_code == 302, path
            assert response.headers["location"] == f"/-/login?returnTo={quote(path, safe='')}", path

    async def test_the_redirect_does_not_depend_on_what_exists(self, client, environment):
        """Guessing paths teaches nothing: an unknown group, site, preview or
        version gets the same answer as one that exists, byte for byte apart
        from the returnTo that echoes the requested path."""
        paths = [
            "/nergens/niks/_preview/pr-1/",  # unknown group
            "/aurora/bestaat-niet/_preview/pr-1/",  # unknown site
            "/aurora/leeg/_preview/pr-1/",  # site without a live version
            "/aurora/site/_preview/pr-999/",  # unknown preview
            "/aurora/site/_preview/pr-besloten/",  # existing login-gated preview
            "/aurora/site/_version/geen-uuid/",  # invalid version id
            f"/aurora/site/_version/{uuid.uuid4()}/",  # unknown version
            f"/aurora/site/_version/{environment.world.site_live_id}/",  # existing version
        ]
        responses_ = [await client.get(path, headers=self.NAVIGATION) for path in paths]
        ref = responses_[0]

        def without_location(response: httpx.Response) -> list[tuple[str, str]]:
            return [(k, v) for k, v in _header_list(response) if k != "location"]

        for path, response in zip(paths, responses_, strict=True):
            assert response.status_code == 302, path
            assert response.headers["location"] == f"/-/login?returnTo={quote(path, safe='')}", path
            assert response.content == ref.content, path
            assert without_location(response) == without_location(ref), path

    async def test_a_public_preview_is_served_to_an_anonymous_navigation(self, client, environment):
        """Only a refusal becomes the redirect: a visitor without an SSO
        account still opens a public preview."""
        response = await client.get("/aurora/site/_preview/pr-42/", headers=self.NAVIGATION)
        assert response.status_code == 200
        assert response.content == PREVIEW_INDEX
        assert "location" not in response.headers

    async def test_the_redirect_is_audited_with_the_reason_that_refused(self, client, environment):
        """Outward every path gets the same redirect; the audit log keeps what
        lay behind it, so probing for refs or version ids stays visible."""
        for path in (
            "/aurora/site/_preview/pr-besloten/",
            "/aurora/site/_preview/pr-999/",
            "/nergens/niks/_preview/pr-1/",
            f"/aurora/site/_version/{uuid.uuid4()}/",
        ):
            await client.get(path, headers=self.NAVIGATION)
        rows = await _audit_rows(environment)
        assert [(row.result, row.reason_code) for row in rows] == [
            ("login_redirect", "NO_ACCESS"),
            ("login_redirect", "UNKNOWN_PREVIEW"),
            ("login_redirect", "UNKNOWN_GROUP"),
            ("login_redirect", "NO_ACCESS"),
        ]

    @pytest.mark.parametrize(
        "headers",
        [
            {},  # no fetch metadata: curl, a link checker
            {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty"},
            {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "image"},
            {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "iframe"},
        ],
    )
    async def test_anything_but_a_top_level_navigation_keeps_the_neutral_404(
        self, client, environment, headers
    ):
        """Another site's page cannot walk a request through the login and
        collect a session on the way back, and nobody logs in because of an
        image."""
        response = await client.get("/aurora/site/_preview/pr-besloten/", headers=headers)
        assert response.status_code == 404
        assert "location" not in response.headers

    async def test_a_subresource_gets_no_redirect_to_chain(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief")
        response = await client.get(
            f"/aurora/site/_version/{environment.world.site_live_id}/",
            headers={"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty"},
        )
        assert response.status_code == 404

    async def test_a_refused_key_in_the_query_keeps_the_neutral_404(self, client, environment):
        """Whoever came in on a secret link may have no SSO Rijk account at
        all; a login they cannot complete helps nobody."""
        response = await client.get(
            "/aurora/site/_preview/pr-besloten/?key=fout.fout", headers=self.NAVIGATION
        )
        assert response.status_code == 404
        assert "location" not in response.headers

    async def test_a_refused_key_cookie_keeps_the_neutral_404(self, client, environment):
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/")
        response = await client.get("/aurora/site/_preview/pr-besloten/", headers=self.NAVIGATION)
        assert response.status_code == 404
        assert "location" not in response.headers

    async def test_a_path_the_login_cannot_scope_a_cookie_to_keeps_the_neutral_404(self, client, environment):
        """The login hands out a site cookie only for a `/{group}/{site}/` of
        slugs. For any other path it would send the visitor back without one,
        the gate would see them as anonymous again, and the redirect would
        loop."""
        response = await client.get("/Aurora/site/_preview/pr-besloten/", headers=self.NAVIGATION)
        assert response.status_code == 404
        assert "location" not in response.headers

    async def test_a_visitor_with_a_session_and_no_access_gets_the_neutral_404(self, client, environment):
        """Once logged in the refusal is the neutral 404 and not another round
        to the login, so a visitor without access does not loop either."""
        set_content_session_cookie(
            client, environment.app, sub="willekeurige-kijker", sites=("/aurora/site/",)
        )
        response = await client.get(
            f"/aurora/site/_version/{environment.world.site_live_id}/", headers=self.NAVIGATION
        )
        assert response.status_code == 404
        assert "location" not in response.headers

    async def test_live_content_needs_none_of_this(self, client, environment):
        """Wherever a session could grant anything on live content, the gate
        already answers an anonymous visitor with the login redirect; where it
        could not, the neutral 404 stays."""
        response = await client.get("/aurora/geheim/", headers=self.NAVIGATION)
        assert response.status_code == 404


class TestForeignSubresource:
    """Defence in depth beside the site-scoped session cookie, for a request
    that does carry a credential of its own: non-public content is served to a
    subresource request only when the Referer puts it inside the same site.
    """

    SUBRESOURCE: ClassVar[dict[str, str]] = {
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
    }

    @staticmethod
    def _viewer(client, environment) -> None:
        # A cookie for every site in play, so this guard and not the scoped
        # cookie is what these tests measure.
        set_content_session_cookie(
            client,
            environment.app,
            sub="willekeurige-kijker",
            sites=("/aurora/site/", "/aurora/intern/", "/aurora/geheim/"),
        )

    async def test_a_fetch_from_another_site_is_refused(self, client, environment):
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/", headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/site/"}
        )
        assert response.status_code == 404
        assert response.content == b"Niet gevonden\n"

    async def test_the_sites_own_subresources_keep_loading(self, client, environment):
        self._viewer(client, environment)
        for dest in ("style", "script", "image", "font", "empty"):
            response = await client.get(
                "/aurora/intern/stijl.css",
                headers={
                    "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Dest": dest,
                    "Referer": f"{BASE_URL}/aurora/intern/",
                },
            )
            assert response.status_code == 200, dest

    async def test_a_deeper_page_of_the_same_site_counts_as_its_own(self, client, environment):
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/stijl.css",
            headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/intern/diep/pagina.html"},
        )
        assert response.status_code == 200

    async def test_navigation_from_another_site_keeps_working(self, client, environment):
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/",
            headers={
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
                "Referer": f"{BASE_URL}/aurora/site/",
            },
        )
        assert response.status_code == 200
        assert response.content == b"<h1>intern</h1>"

    @pytest.mark.parametrize("dest", ["iframe", "frame"])
    async def test_an_embedded_document_keeps_working(self, client, environment, dest):
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/",
            headers={"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": dest},
        )
        assert response.status_code == 200

    async def test_a_client_without_fetch_metadata_is_not_turned_away(self, client, environment):
        # curl, a link checker, a browser older than the header: no ambient
        # credentials, so nothing to abuse, and breaking them would cost more
        # than the guard wins.
        self._viewer(client, environment)
        response = await client.get("/aurora/intern/")
        assert response.status_code == 200

    async def test_a_request_the_visitor_started_themselves_is_not_turned_away(self, client, environment):
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/", headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document"}
        )
        assert response.status_code == 200

    async def test_an_anonymous_foreign_subresource_is_the_neutral_404_not_a_login_redirect(
        self, client, environment
    ):
        # Without a session the login redirect would otherwise win, and a 302
        # says that this site exists. Nobody logs in because of a stylesheet
        # fetch, so for this class the neutral 404 comes first.
        reference = await client.get("/aurora/bestaat-niet/")
        refused = await client.get(
            "/aurora/intern/", headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/site/"}
        )
        assert refused.status_code == 404
        assert "location" not in refused.headers
        assert refused.content == reference.content
        assert _header_list(refused) == _header_list(reference)

    async def test_an_anonymous_navigation_still_goes_to_the_login(self, client, environment):
        response = await client.get(
            "/aurora/intern/",
            headers={
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
                "Referer": f"{BASE_URL}/aurora/site/",
            },
        )
        assert response.status_code == 302
        assert response.headers["location"] == "/-/login?returnTo=%2Faurora%2Fintern%2F"

    async def test_an_anonymous_refusal_is_audited_as_a_foreign_subresource(self, client, environment):
        await client.get(
            "/aurora/intern/stijl.css",
            headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/site/"},
        )
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].result == "refused"
        assert rows[0].reason_code == "FOREIGN_SUBRESOURCE"
        assert rows[0].actor_pseudonym is None

    async def test_a_site_that_does_not_exist_keeps_its_own_refusal_reason(self, client, environment):
        # The neutral 404 is already the answer there, so the guard must not
        # take the reason over from the gate.
        await client.get(
            "/aurora/bestaat-niet/", headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/site/"}
        )
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].reason_code == "UNKNOWN_SITE"

    async def test_public_content_is_untouched(self, client, environment):
        response = await client.get(
            "/aurora/site/", headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/intern/"}
        )
        assert response.status_code == 200
        assert response.content == SITE_INDEX

    async def test_a_referer_on_another_host_does_not_count(self, client, environment):
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/",
            headers={**self.SUBRESOURCE, "Referer": "https://kwaad.example/aurora/intern/"},
        )
        assert response.status_code == 404

    async def test_a_malformed_referer_does_not_count_either(self, client, environment):
        # An IPv6 host with no closing bracket: urlsplit itself raises on
        # .hostname, not only on parsing, so the guard has to catch that too
        # and refuse rather than crash.
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/",
            headers={**self.SUBRESOURCE, "Referer": "http://[bad/aurora/intern/"},
        )
        assert response.status_code == 404
        assert response.content == b"Niet gevonden\n"

    async def test_a_referer_that_only_starts_the_same_does_not_count(self, client, environment):
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/", headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/internaat/"}
        )
        assert response.status_code == 404

    async def test_a_subresource_without_a_referer_is_refused(self, client, environment):
        # Our own answers carry a Referrer-Policy that sends the referrer
        # same-origin, so a site's own page always supplies one.
        self._viewer(client, environment)
        response = await client.get("/aurora/intern/stijl.css", headers=self.SUBRESOURCE)
        assert response.status_code == 404

    async def test_a_version_view_is_guarded_although_the_site_is_public(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        path = f"/aurora/site/_version/{environment.world.site_live_id}/"
        response = await client.get(
            path, headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/intern/"}
        )
        assert response.status_code == 404

    async def test_the_boundary_is_the_site_so_a_preview_counts_as_its_own(self, client, environment):
        # Live, preview and _version of one site are one publishing team, so
        # the prefix that decides is `/{group}/{site}/` and not the subroute.
        response = await client.get(
            "/aurora/site/_preview/pr-42/",
            headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/site/"},
        )
        assert response.status_code == 200

    async def test_the_refusal_is_the_same_neutral_404_as_every_other(self, client, environment):
        reference = await client.get("/nergens/niks/")
        self._viewer(client, environment)
        refused = await client.get(
            "/aurora/intern/", headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/site/"}
        )
        assert refused.status_code == 404
        assert refused.content == reference.content
        assert _header_list(refused) == _header_list(reference)

    async def test_the_refusal_is_audited_with_the_fetch_metadata(self, client, environment):
        self._viewer(client, environment)
        await client.get(
            "/aurora/intern/stijl.css",
            headers={**self.SUBRESOURCE, "Referer": f"{BASE_URL}/aurora/site/"},
        )
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].result == "refused"
        assert rows[0].reason_code == "FOREIGN_SUBRESOURCE"
        assert rows[0].refs["fetch_dest"] == "empty"
        assert rows[0].refs["fetch_site"] == "same-origin"
        # The Referer is what decided, and it is a URL of a visitor; only its
        # presence is recorded, never the value.
        assert rows[0].refs["referer_present"] is True
        assert BASE_URL not in json.dumps(rows[0].refs)
        assert "aurora/site" not in json.dumps(rows[0].refs)

    async def test_an_allow_carries_the_fetch_metadata_too(self, client, environment):
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/",
            headers={
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Dest": "document",
                "Referer": f"{BASE_URL}/aurora/site/",
            },
        )
        assert response.status_code == 200
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].result == "allowed"
        assert rows[0].refs["fetch_dest"] == "document"

    async def test_without_the_headers_the_references_say_so(self, client, environment):
        self._viewer(client, environment)
        await client.get("/aurora/intern/")
        rows = await _audit_rows(environment)
        assert rows[0].refs["fetch_dest"] is None
        assert rows[0].refs["fetch_site"] is None
        assert rows[0].refs["referer_present"] is False

    async def test_a_site_that_suppresses_its_own_referrer_is_recognisable(self, client, environment):
        # Same refusal, different cause: with a Referer it is another site
        # reaching for this one, without one it is a site whose own pages
        # suppress the referrer and therefore break their own assets.
        self._viewer(client, environment)
        await client.get(
            "/aurora/intern/stijl.css",
            headers={"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "style"},
        )
        await client.get(
            "/aurora/intern/stijl.css",
            headers={
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Dest": "style",
                "Referer": f"{BASE_URL}/aurora/site/",
            },
        )
        rows = sorted(await _audit_rows(environment), key=lambda row: row.refs["referer_present"])
        assert [row.reason_code for row in rows] == ["FOREIGN_SUBRESOURCE", "FOREIGN_SUBRESOURCE"]
        assert [row.refs["referer_present"] for row in rows] == [False, True]
        # The Referer decided, but it is a visitor's URL and stays out.
        assert "aurora/site" not in json.dumps(rows[1].refs)

    async def test_an_allow_records_the_referer_presence_too(self, client, environment):
        # Refusals and allows have to be comparable, or the field says nothing
        # to whoever goes looking.
        self._viewer(client, environment)
        response = await client.get(
            "/aurora/intern/",
            headers={
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Dest": "document",
                "Referer": f"{BASE_URL}/aurora/site/",
            },
        )
        assert response.status_code == 200
        rows = await _audit_rows(environment)
        assert rows[0].result == "allowed"
        assert rows[0].refs["referer_present"] is True

    async def test_an_empty_referer_counts_as_none(self, client, environment):
        self._viewer(client, environment)
        await client.get("/aurora/intern/", headers={**self.SUBRESOURCE, "Referer": ""})
        rows = await _audit_rows(environment)
        assert rows[0].refs["referer_present"] is False


class TestForeignSubresourceOnAShieldedSite:
    """The pages of a shielded site have an opaque origin, so what they load
    arrives as `cross-site`, measured in Chrome, Firefox and WebKit. A
    `same-origin` subresource request therefore always comes from another
    page, whatever `Referer` it carries.
    """

    REFERERS: ClassVar[dict[str, str | None]] = {
        "own page": f"{BASE_URL}/aurora/intern/",
        "another site": f"{BASE_URL}/aurora/site/",
        "none": None,
    }

    @pytest_asyncio.fixture(autouse=True)
    async def _shielded(self, environment):
        async with environment.factory() as db:
            for site in await db.scalars(select(Site).where(Site.slug.in_(["intern", "geheim", "site"]))):
                site.sandbox = True
            await db.commit()

    @staticmethod
    def _headers(referer: str | None, dest: str = "empty") -> dict[str, str]:
        headers = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": dest}
        return headers if referer is None else {**headers, "Referer": referer}

    @pytest.mark.parametrize("referer", REFERERS.values(), ids=REFERERS.keys())
    @pytest.mark.parametrize("dest", ["empty", "script", "style", "image", "worker"])
    async def test_a_same_origin_request_is_refused_whatever_the_referer(self, client, environment, referer, dest):
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        reference = await client.get("/aurora/bestaat-niet/")
        response = await client.get("/aurora/intern/stijl.css", headers=self._headers(referer, dest))
        assert response.status_code == 404
        assert response.content == reference.content
        assert _header_list(response) == _header_list(reference)
        rows = await _audit_rows(environment)
        assert "FOREIGN_SUBRESOURCE" in [row.reason_code for row in rows]

    async def test_a_secret_link_opens_nothing_for_such_a_request(self, client, environment):
        await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        response = await client.get("/aurora/geheim/", headers=self._headers(f"{BASE_URL}/aurora/geheim/"))
        assert response.status_code == 404

    async def test_a_version_view_is_guarded_although_the_site_is_public(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        path = f"/aurora/site/_version/{environment.world.site_live_id}/"
        assert (await client.get(path, headers=self._headers(f"{BASE_URL}/aurora/site/"))).status_code == 404
        assert (await client.get(path)).status_code == 200

    async def test_an_anonymous_request_gets_the_same_404_and_no_login_redirect(self, client):
        """The answer may not depend on the session, or it would say who has
        one."""
        reference = await client.get("/aurora/bestaat-niet/")
        response = await client.get("/aurora/intern/", headers=self._headers(f"{BASE_URL}/aurora/intern/"))
        assert response.status_code == 404
        assert response.content == reference.content
        assert _header_list(response) == _header_list(reference)

    async def test_public_content_is_untouched(self, client):
        response = await client.get("/aurora/site/", headers=self._headers(f"{BASE_URL}/aurora/intern/"))
        assert response.status_code == 200

    async def test_a_link_from_another_site_keeps_working(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        response = await client.get(
            "/aurora/intern/", headers=self._headers(f"{BASE_URL}/aurora/site/", dest="document")
        )
        assert response.status_code == 200

    async def test_a_client_without_fetch_metadata_is_not_turned_away(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        assert (await client.get("/aurora/intern/stijl.css")).status_code == 200


class Test404Html:
    async def test_authorized_visitor_gets_root_404_html(self, client, environment):
        response = await client.get("/aurora/site/bestaat-niet")
        assert response.status_code == 404
        assert response.content == SITE_404
        assert response.headers["content-type"] == "text/html; charset=utf-8"
        assert response.headers["etag"] == f'"{environment.world.site_live_id}"'
        assert response.headers["content-security-policy"] == FULL_CSP

    async def test_unauthorized_visitor_gets_never_404_html(self, client):
        # geheim has a 404.html of its own, but anonymously everything stays neutral.
        response = await client.get("/aurora/geheim/bestaat-niet")
        assert response.status_code == 404
        neutral = await client.get("/nergens/niks/")
        assert response.content == neutral.content
        assert _header_list(response) == _header_list(neutral)

    async def test_without_404_html_falls_back_to_neutral(self, client):
        response = await client.get("/aurora/zonder404/bestaat-niet")
        neutral = await client.get("/nergens/niks/")
        assert response.status_code == 404
        assert response.content == neutral.content


class TestLoginRedirect:
    async def test_sso_site_anonymous_redirect_to_content_login(self, client):
        # On the same (content) host, not to /-/login: that path does
        # not exist on the content host (spec §4a).
        response = await client.get("/aurora/intern/")
        assert response.status_code == 302
        assert response.headers["location"] == "/-/login?returnTo=%2Faurora%2Fintern%2F"
        assert response.headers["cache-control"] == "no-store"

    async def test_deep_path_with_query_in_return_to(self, client):
        response = await client.get("/aurora/intern/docs/pagina.html?x=1")
        assert response.status_code == 302
        assert response.headers["location"] == "/-/login?returnTo=%2Faurora%2Fintern%2Fdocs%2Fpagina.html%3Fx%3D1"

    async def test_stray_key_stays_from_return_to(self, client):
        response = await client.get("/aurora/intern/?key=sel.verifier&x=1")
        assert response.status_code == 302
        assert response.headers["location"] == "/-/login?returnTo=%2Faurora%2Fintern%2F%3Fx%3D1"

    async def test_with_content_session_does_content(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))
        response = await client.get("/aurora/intern/")
        assert response.status_code == 200
        assert response.content == b"<h1>intern</h1>"
        assert response.headers["cache-control"] == "no-store"

    async def test_admin_session_counts_not_as_viewer(self, client, environment):
        # An admin session carries no viewing right on content: the serving
        # layer knows content sessions and nothing else (spec §4a, session
        # kinds).
        set_session_cookie(client, environment.app, sub="willekeurige-kijker")
        response = await client.get("/aurora/intern/")
        assert response.status_code == 302
        assert response.headers["location"].startswith("/-/login?")
        version = await client.get(f"/aurora/site/_version/{environment.world.site_live_id}/")
        assert version.status_code == 404

    async def test_platform_namespace_is_neutral_404_without_audit(self, client, environment):
        # /-/... is the platform namespace on the content host: never a group,
        # so no DB lookup, no 301 and no audit row.
        for path in ("/-/onbekend", "/-/onbekend/", "/-/x/y/z"):
            response = await client.get(path)
            assert response.status_code == 404, path
            assert "location" not in response.headers, path
        assert await _audit_rows(environment) == []


class TestHeaderSet:
    # Added by FileResponse or by the server, not part of the contract.
    EXCLUDED: ClassVar[set[str]] = {"content-length", "last-modified", "accept-ranges", "date"}

    @pytest.mark.parametrize("path", ["/aurora/site/", "/aurora/site/stijl.css", "/aurora/site/app.mjs"])
    async def test_content_response_carries_exactly_the_fixed_header_set(self, client, path):
        response = await client.get(path)
        assert response.status_code == 200
        headers = {k.lower() for k in response.headers if k.lower() not in self.EXCLUDED}
        assert headers == {
            "content-type",
            "cache-control",
            "etag",
            "x-content-type-options",
            "content-security-policy",
            "referrer-policy",
            "vary",
            "access-control-allow-origin",
        }

    async def test_preview_noindex(self, client, environment):
        response = await client.get("/aurora/site/_preview/pr-42/")
        assert response.status_code == 200
        assert response.content == PREVIEW_INDEX
        assert response.headers["x-robots-tag"] == "noindex, nofollow"

    async def test_range_request_gives_206_with_correct_bytes(self, client, environment):
        response = await client.get("/aurora/site/diep/map/bestand.txt", headers={"Range": "bytes=1-2"})
        assert response.status_code == 206
        assert response.content == b"ie"
        assert response.headers["content-range"] == "bytes 1-2/4"
        assert response.headers["etag"] == f'"{environment.world.site_live_id}"'
        assert response.headers["content-security-policy"] == FULL_CSP


class TestContentFileResponse:
    async def test_a_large_file_goes_out_whole_in_512_kib_chunks(self, tmp_path: Path):
        content = bytes(range(256)) * (5 * 1024)  # 1.25 MiB
        path = tmp_path / "groot.bin"
        path.write_bytes(content)
        sent: list[dict] = []
        requested = False

        async def receive() -> dict:
            # As a server: the request once, then nothing until a disconnect.
            # Starlette's FileResponse listens for one while it sends.
            nonlocal requested
            if requested:
                await asyncio.Event().wait()
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict) -> None:
            sent.append(message)

        scope = {"type": "http", "method": "GET", "headers": [], "extensions": {}}
        await _ContentFileResponse(path, media_type="application/octet-stream")(scope, receive, send)
        bodies = [m["body"] for m in sent if m["type"] == "http.response.body"]
        assert b"".join(bodies) == content
        # 512 + 512 + 256 KiB, against twenty reads at Starlette's default.
        assert [len(b) for b in bodies] == [512 * 1024, 512 * 1024, 256 * 1024]


async def _storage_ref(environment: Environment, slug: str) -> str:
    async with environment.factory() as db:
        site = (await db.scalars(select(Site).where(Site.slug == slug))).one()
        return version_ref(site.id, site.live_version_id)


def _version_dir(environment: Environment, storage_ref: str) -> Path:
    return environment.app.state.settings.content_root / storage_ref


def _store_compressed(
    environment: Environment,
    storage_ref: str,
    rel_path: str,
    encodings: tuple[str, ...] = ("gzip", "br"),
    content: bytes | None = None,
) -> dict[str, bytes]:
    """Keeps one file of a version the way ingest keeps a text file that
    compresses well: only as `_encoded/{encoding}/{rel_path}` in the version,
    with the real bytes of each encoding, and no longer at its own path.
    `content` replaces what was stored there first, or adds a new file.
    Returns the copies by encoding, plus the file itself under "identity"."""
    version_dir = _version_dir(environment, storage_ref)
    plain = version_dir / rel_path
    original = plain.read_bytes() if content is None else content
    written: dict[str, bytes] = {"identity": original}
    for encoding in encodings:
        data = brotli.compress(original) if encoding == "br" else gzip.compress(original, mtime=0)
        target = version_dir / ENCODED_SEGMENT / encoding / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        assert environment.store.encoded_path(storage_ref, rel_path, encoding) == target.resolve()
        written[encoding] = data
    plain.unlink(missing_ok=True)
    assert environment.store.file_path(storage_ref, rel_path) is None
    return written


async def _on_the_wire(
    client: httpx.AsyncClient,
    path: str,
    accept_encoding: str | None,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> tuple[httpx.Response, bytes]:
    """The response and its body as the server sent it: httpx decodes gzip and
    br by itself, and adds an Accept-Encoding of its own unless told
    otherwise. `None` sends no Accept-Encoding at all."""
    request = client.build_request(method, path, headers=headers)
    if accept_encoding is None:
        del request.headers["accept-encoding"]
    else:
        request.headers["accept-encoding"] = accept_encoding
    response = await client.send(request, stream=True)
    try:
        body = b"".join([chunk async for chunk in response.aiter_raw()])
    finally:
        await response.aclose()
    return response, body


IDENTITY_CLIENTS = [None, "", "identity", "br;q=0, gzip;q=0", "deflate, zstd", "br;q=x, gzip;q=2"]


class TestContentEncoding:
    """Ingest keeps a text file that compresses well as gzip, plus brotli
    where that is smaller still, and not as itself; serving picks the copy
    the request accepts and unpacks the gzip for a client that takes neither.
    The ETag names the encoding, so a 304 and an If-Range only ever confirm
    the bytes the cache really holds, and a refusal never says how a file is
    kept."""

    CSS = "/aurora/site/stijl.css"
    VARIES = "Service-Worker, Accept-Encoding"
    # Differ between the copies of one file by nature.
    PER_REPRESENTATION: ClassVar[set[str]] = {"content-encoding", "content-length", "etag", "last-modified"}
    GUNZIP_HEADERS: ClassVar[set[str]] = {
        "content-type",
        "cache-control",
        "etag",
        "x-content-type-options",
        "content-security-policy",
        "referrer-policy",
        "vary",
        "access-control-allow-origin",
    }

    @staticmethod
    def _css_compressed(environment: Environment, encodings: tuple[str, ...] = ("gzip", "br")) -> dict[str, bytes]:
        return _store_compressed(environment, environment.world.site_storage, "stijl.css", encodings)

    @staticmethod
    def _etag(version_id: uuid.UUID, encoding: str | None = None) -> str:
        return f'"{version_id}-{encoding}"' if encoding else f'"{version_id}"'

    async def test_brotli_accepted_gets_the_brotli_copy(self, client, environment):
        copies = self._css_compressed(environment)
        response, body = await _on_the_wire(client, self.CSS, "gzip, deflate, br")
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "br"
        assert body == copies["br"]
        assert brotli.decompress(body) == b"body{}"
        assert response.headers["content-length"] == str(len(copies["br"]))
        assert response.headers["etag"] == self._etag(environment.world.site_live_id, "br")
        assert response.headers["vary"] == self.VARIES
        assert response.headers["content-type"] == "text/css; charset=utf-8"

    async def test_a_copy_keeps_every_other_header_of_the_file(self, client, environment):
        before, _ = await _on_the_wire(client, self.CSS, "br")
        assert "content-encoding" not in before.headers
        self._css_compressed(environment)
        encoded, _ = await _on_the_wire(client, self.CSS, "br")
        assert encoded.headers["content-encoding"] == "br"
        assert {k: v for k, v in encoded.headers.items() if k not in self.PER_REPRESENTATION | {"vary"}} == {
            k: v for k, v in before.headers.items() if k not in self.PER_REPRESENTATION | {"vary"}
        }
        assert encoded.headers["content-security-policy"] == FULL_CSP
        assert encoded.headers["cache-control"] == "max-age=31536000, immutable"
        assert {k for k in encoded.headers if k not in TestHeaderSet.EXCLUDED} == {
            *self.GUNZIP_HEADERS,
            "content-encoding",
        }

    async def test_gzip_only_gets_the_gzip_copy(self, client, environment):
        copies = self._css_compressed(environment)
        response, body = await _on_the_wire(client, self.CSS, "gzip")
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "gzip"
        assert body == copies["gzip"]
        assert gzip.decompress(body) == b"body{}"
        assert response.headers["content-length"] == str(len(copies["gzip"]))
        assert response.headers["etag"] == self._etag(environment.world.site_live_id, "gzip")
        assert response.headers["vary"] == self.VARIES

    async def test_a_file_kept_as_gzip_alone_is_offered_as_gzip(self, client, environment):
        """Ingest keeps no brotli copy that came out no smaller than the gzip."""
        copies = self._css_compressed(environment, ("gzip",))
        response, body = await _on_the_wire(client, self.CSS, "br, gzip")
        assert response.headers["content-encoding"] == "gzip"
        assert body == copies["gzip"]
        assert response.headers["etag"] == self._etag(environment.world.site_live_id, "gzip")
        only_br, body = await _on_the_wire(client, self.CSS, "br")
        assert "content-encoding" not in only_br.headers
        assert body == b"body{}"
        assert only_br.headers["etag"] == self._etag(environment.world.site_live_id)
        assert only_br.headers["vary"] == self.VARIES

    async def test_a_brotli_copy_without_gzip_is_no_file(self, client, environment):
        """Every compressed file has its gzip copy; without one there is
        nothing to unpack for an identity client, so it is not served at all."""
        self._css_compressed(environment, ("br",))
        missing, missing_body = await _on_the_wire(client, "/aurora/site/bestaat-niet", "br")
        response, body = await _on_the_wire(client, self.CSS, "br")
        assert response.status_code == 404
        assert body == missing_body == SITE_404
        assert _header_list(response) == _header_list(missing)

    @pytest.mark.parametrize(
        ("accept_encoding", "expected"),
        [
            ("gzip, br", "br"),
            ("br;q=0.4, gzip;q=0.5", "gzip"),
            ("*", "br"),
            ("*, br;q=0", "gzip"),
            ("x-gzip", "gzip"),
            ("BR", "br"),
            (" , gzip,, ", "gzip"),
            ("gzip;level=9, br;q=0.5", "gzip"),
        ],
    )
    async def test_the_client_weights_decide_and_a_tie_goes_to_brotli(
        self, client, environment, accept_encoding, expected
    ):
        copies = self._css_compressed(environment)
        response, body = await _on_the_wire(client, self.CSS, accept_encoding)
        assert response.headers["content-encoding"] == expected
        assert body == copies[expected]
        assert response.headers["etag"] == self._etag(environment.world.site_live_id, expected)

    @pytest.mark.parametrize("accept_encoding", IDENTITY_CLIENTS)
    async def test_an_identity_client_gets_the_file_unpacked(self, client, environment, accept_encoding):
        """Vary stays: a cache that stored this answer must not hand it to a
        request that would have got brotli, nor the other way round. Without
        Content-Length, which is only known once unpacked, and without the
        range support of a file on disk."""
        self._css_compressed(environment)
        response, body = await _on_the_wire(client, self.CSS, accept_encoding)
        assert response.status_code == 200
        assert body == b"body{}"
        assert "content-encoding" not in response.headers
        assert "content-length" not in response.headers
        assert response.headers["content-type"] == "text/css; charset=utf-8"
        assert response.headers["etag"] == self._etag(environment.world.site_live_id)
        assert response.headers["vary"] == self.VARIES
        assert set(response.headers) == self.GUNZIP_HEADERS
        assert response.headers["content-security-policy"] == FULL_CSP

    async def test_a_large_file_is_unpacked_whole(self, client, environment):
        content = b"".join(f"/* rule {n} */ .c{n} {{ margin: {n}px; }}\n".encode() for n in range(80_000))
        assert len(content) > 3 * 1024 * 1024
        _store_compressed(environment, environment.world.site_storage, "groot.css", ("gzip",), content=content)
        response, body = await _on_the_wire(client, "/aurora/site/groot.css", "identity")
        assert response.status_code == 200
        assert "content-length" not in response.headers
        assert body == content

    async def test_a_plain_file_does_not_vary(self, client, environment):
        self._css_compressed(environment)
        response, body = await _on_the_wire(client, "/aurora/site/", "br, gzip")
        assert response.status_code == 200
        assert "content-encoding" not in response.headers
        assert body == SITE_INDEX
        assert response.headers["etag"] == self._etag(environment.world.site_live_id)
        assert response.headers["vary"] == "Service-Worker"

    async def test_stray_copies_beside_a_plain_file_are_never_served(self, client, environment):
        """The file at its own path wins: copies beside a small text file or
        an image change nothing. A file kept only as a copy is served from it,
        whatever its type: the version decides, not today's type table."""
        storage_ref = environment.world.site_storage
        version_dir = _version_dir(environment, storage_ref)
        png = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
        (version_dir / "logo.png").write_bytes(png)
        for encoding, data in (("gzip", gzip.compress(png, mtime=0)), ("br", brotli.compress(png))):
            for rel_path, payload in (("logo.png", data), ("stijl.css", data), ("alleen.png", data)):
                stray = version_dir / ENCODED_SEGMENT / encoding / rel_path
                stray.parent.mkdir(parents=True, exist_ok=True)
                stray.write_bytes(payload)
        for path, expected in (("/aurora/site/logo.png", png), (self.CSS, b"body{}")):
            response, body = await _on_the_wire(client, path, "br, gzip")
            assert response.status_code == 200, path
            assert "content-encoding" not in response.headers, path
            assert body == expected, path
            assert response.headers["etag"] == self._etag(environment.world.site_live_id), path
            assert response.headers["vary"] == "Service-Worker", path
        response, body = await _on_the_wire(client, "/aurora/site/alleen.png", "br")
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "br"
        assert response.headers["content-type"] == "image/png"
        assert brotli.decompress(body) == png

    async def test_the_encoded_etag_revalidates_the_encoded_copy(self, client, environment):
        self._css_compressed(environment)
        etag = self._etag(environment.world.site_live_id, "br")
        response, body = await _on_the_wire(client, self.CSS, "br", headers={"If-None-Match": etag})
        assert response.status_code == 304
        assert body == b""
        assert response.headers["etag"] == etag
        assert response.headers["vary"] == self.VARIES
        assert "content-encoding" not in response.headers
        assert "content-type" not in response.headers
        assert response.headers["content-security-policy"] == FULL_CSP

    async def test_the_plain_etag_revalidates_the_unpacked_file(self, client, environment):
        self._css_compressed(environment)
        etag = self._etag(environment.world.site_live_id)
        response, body = await _on_the_wire(client, self.CSS, "identity", headers={"If-None-Match": etag})
        assert response.status_code == 304
        assert body == b""
        assert response.headers["etag"] == etag
        assert response.headers["vary"] == self.VARIES
        assert "content-encoding" not in response.headers

    async def test_a_cached_identity_copy_is_not_confirmed_for_brotli(self, client, environment):
        copies = self._css_compressed(environment)
        response, body = await _on_the_wire(
            client, self.CSS, "br", headers={"If-None-Match": self._etag(environment.world.site_live_id)}
        )
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "br"
        assert body == copies["br"]

    async def test_a_cached_brotli_copy_is_not_confirmed_for_gzip(self, client, environment):
        copies = self._css_compressed(environment)
        response, body = await _on_the_wire(
            client, self.CSS, "gzip", headers={"If-None-Match": self._etag(environment.world.site_live_id, "br")}
        )
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "gzip"
        assert body == copies["gzip"]
        assert response.headers["etag"] == self._etag(environment.world.site_live_id, "gzip")

    async def test_a_cached_gzip_copy_is_not_confirmed_for_an_identity_client(self, client, environment):
        self._css_compressed(environment)
        response, body = await _on_the_wire(
            client, self.CSS, "identity", headers={"If-None-Match": self._etag(environment.world.site_live_id, "gzip")}
        )
        assert response.status_code == 200
        assert "content-encoding" not in response.headers
        assert body == b"body{}"

    async def test_a_range_is_taken_from_the_copy(self, client, environment):
        copies = self._css_compressed(environment)
        response, body = await _on_the_wire(client, self.CSS, "br", headers={"Range": "bytes=1-3"})
        assert response.status_code == 206
        assert response.headers["content-encoding"] == "br"
        assert body == copies["br"][1:4]
        assert response.headers["content-range"] == f"bytes 1-3/{len(copies['br'])}"
        assert response.headers["content-length"] == "3"
        assert response.headers["etag"] == self._etag(environment.world.site_live_id, "br")
        assert response.headers["vary"] == self.VARIES

    async def test_a_range_for_an_identity_client_gets_the_whole_file(self, client, environment):
        """Unpacked on the way out, the file has no offsets to seek to; RFC
        9110 lets a server answer a range with the whole representation."""
        self._css_compressed(environment)
        for headers in (
            {"Range": "bytes=1-3"},
            {"Range": "bytes=1-3", "If-Range": self._etag(environment.world.site_live_id)},
        ):
            response, body = await _on_the_wire(client, self.CSS, "identity", headers=headers)
            assert response.status_code == 200, headers
            assert body == b"body{}", headers
            assert "content-range" not in response.headers, headers

    async def test_if_range_with_the_encoded_etag_keeps_the_range(self, client, environment):
        copies = self._css_compressed(environment)
        response, body = await _on_the_wire(
            client,
            self.CSS,
            "br",
            headers={"Range": "bytes=1-3", "If-Range": self._etag(environment.world.site_live_id, "br")},
        )
        assert response.status_code == 206
        assert body == copies["br"][1:4]

    @pytest.mark.parametrize(("accept_encoding", "if_range_encoding"), [("br", None), ("gzip", "br"), ("br", "gzip")])
    async def test_if_range_with_another_representations_etag_gets_it_whole(
        self, client, environment, accept_encoding, if_range_encoding
    ):
        """A partial copy of one representation must never be completed with
        bytes of another."""
        copies = self._css_compressed(environment)
        response, body = await _on_the_wire(
            client,
            self.CSS,
            accept_encoding,
            headers={
                "Range": "bytes=1-3",
                "If-Range": self._etag(environment.world.site_live_id, if_range_encoding),
            },
        )
        assert response.status_code == 200
        assert response.headers["content-encoding"] == accept_encoding
        assert body == copies[accept_encoding]

    async def test_if_range_with_a_date_gets_it_whole(self, client, environment):
        """The copies of one file are written in the same second, so their
        Last-Modified cannot tell a gzip copy from a brotli one."""
        copies = self._css_compressed(environment)
        encoded = _version_dir(environment, environment.world.site_storage) / ENCODED_SEGMENT
        stamp = (encoded / "gzip" / "stijl.css").stat().st_mtime
        os.utime(encoded / "br" / "stijl.css", (stamp, stamp))
        cached, _ = await _on_the_wire(client, self.CSS, "gzip")
        response, body = await _on_the_wire(
            client,
            self.CSS,
            "br",
            headers={"Range": "bytes=1-3", "If-Range": cached.headers["last-modified"]},
        )
        assert response.status_code == 200
        assert body == copies["br"]

    async def test_head_answers_with_the_headers_of_the_encoded_get(self, client, environment):
        copies = self._css_compressed(environment)
        get, _ = await _on_the_wire(client, self.CSS, "br")
        head, body = await _on_the_wire(client, self.CSS, "br", method="HEAD")
        assert head.status_code == 200
        assert body == b""
        assert head.headers["content-encoding"] == "br"
        assert head.headers["content-length"] == str(len(copies["br"]))
        assert _header_list(head) == _header_list(get)

    async def test_head_of_an_identity_client_answers_without_unpacking(self, client, environment):
        self._css_compressed(environment)
        get, _ = await _on_the_wire(client, self.CSS, "identity")
        head, body = await _on_the_wire(client, self.CSS, "identity", method="HEAD")
        assert head.status_code == 200
        assert body == b""
        assert _header_list(head) == _header_list(get)
        assert "content-length" not in head.headers

    async def test_the_sites_404_html_kept_compressed_is_negotiated_too(self, client, environment):
        copies = _store_compressed(environment, environment.world.site_storage, "404.html")
        response, body = await _on_the_wire(client, "/aurora/site/bestaat-niet", "br")
        assert response.status_code == 404
        assert response.headers["content-encoding"] == "br"
        assert body == copies["br"]
        assert response.headers["etag"] == self._etag(environment.world.site_live_id, "br")
        assert response.headers["vary"] == self.VARIES
        assert response.headers["content-type"] == "text/html; charset=utf-8"
        for accept_encoding in (None, "identity"):
            plain, body = await _on_the_wire(client, "/aurora/site/bestaat-niet", accept_encoding)
            assert plain.status_code == 404, accept_encoding
            assert "content-encoding" not in plain.headers, accept_encoding
            assert "content-length" not in plain.headers, accept_encoding
            assert body == SITE_404, accept_encoding
            assert plain.headers["etag"] == self._etag(environment.world.site_live_id), accept_encoding
            assert plain.headers["vary"] == self.VARIES, accept_encoding

    async def test_a_directory_whose_index_is_kept_compressed(self, client, environment):
        _store_compressed(environment, environment.world.site_storage, "docs/index.html")
        redirect, _ = await _on_the_wire(client, "/aurora/site/docs", "br")
        assert redirect.status_code == 301
        assert redirect.headers["location"] == "/aurora/site/docs/"
        for accept_encoding, encoding in (("identity", None), ("br", "br")):
            response, body = await _on_the_wire(client, "/aurora/site/docs/", accept_encoding)
            assert response.status_code == 200, accept_encoding
            assert response.headers.get("content-encoding") == encoding, accept_encoding
            decoded = brotli.decompress(body) if encoding else body
            assert decoded == b"<h1>docs</h1>", accept_encoding

    async def test_a_refusal_stays_the_neutral_404_however_files_are_kept(self, client, environment):
        """Copies of a site the visitor may not see, its 404.html included,
        change nothing about the refusal: same bytes, no Content-Encoding and
        no Vary that would hint at a text file behind it."""
        secret_ref = await _storage_ref(environment, "geheim")
        for rel_path in ("index.html", "stijl.css", "404.html"):
            _store_compressed(environment, secret_ref, rel_path)
        reference, reference_body = await _on_the_wire(client, "/nergens/niks/", None)
        assert reference.status_code == 404
        for path in (
            "/nergens/niks/",
            "/aurora/bestaat-niet/",
            "/aurora/geheim/",
            "/aurora/geheim/stijl.css",
            "/aurora/geheim/bestaat-niet",
            f"/aurora/geheim/{ENCODED_SEGMENT}/gzip/stijl.css",
            "/aurora/site/_preview/pr-besloten/",
            "/aurora/zonder404/bestaat-niet",
        ):
            for accept_encoding in (None, "identity", "br", "gzip", "br, gzip"):
                response, body = await _on_the_wire(client, path, accept_encoding)
                assert response.status_code == 404, (path, accept_encoding)
                assert body == reference_body, (path, accept_encoding)
                assert _header_list(response) == _header_list(reference), (path, accept_encoding)
                assert "content-encoding" not in response.headers, (path, accept_encoding)
                assert "vary" not in response.headers, (path, accept_encoding)

    async def test_the_same_files_reach_a_visitor_who_may_see_them(self, client, environment):
        """The counterpart of the refusal above: the copies are there."""
        secret_ref = await _storage_ref(environment, "geheim")
        copies = _store_compressed(environment, secret_ref, "index.html")
        await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        response, body = await _on_the_wire(client, "/aurora/geheim/", "br")
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "br"
        assert body == copies["br"]
        assert response.headers["etag"] == self._etag(environment.world.secret_live_id, "br")
        unpacked, body = await _on_the_wire(client, "/aurora/geheim/", None)
        assert unpacked.status_code == 200
        assert body == SECRET_INDEX

    async def test_an_invalid_path_stays_the_neutral_404(self, client, environment):
        self._css_compressed(environment)
        reference, reference_body = await _on_the_wire(client, "/nergens/niks/", None)
        for raw_path in ("/aurora/site/..%2fstijl.css", f"/aurora/site/{ENCODED_SEGMENT}/gzip/..%2f..%2fstijl.css"):
            status, headers, body = await _raw_request(
                environment.app, raw_path, extra_headers=((b"accept-encoding", b"br"),)
            )
            assert status == 404, raw_path
            assert body == reference_body, raw_path
            assert headers == _header_list(reference), raw_path

    @pytest.mark.parametrize("accept_encoding", [None, "identity", "br", "gzip"])
    async def test_the_compressed_copies_are_no_path_of_the_site(self, client, environment, accept_encoding):
        """`_encoded` in a content path is a file the site does not have:
        never the compressed bytes, whatever the request accepts."""
        self._css_compressed(environment)
        missing, missing_body = await _on_the_wire(client, "/aurora/site/bestaat-niet", accept_encoding)
        for path in (
            f"/aurora/site/{ENCODED_SEGMENT}/gzip/stijl.css",
            f"/aurora/site/{ENCODED_SEGMENT}/br/stijl.css",
            f"/aurora/site/{ENCODED_SEGMENT}/gzip/",
            f"/aurora/site/{ENCODED_SEGMENT}/gzip",
            f"/aurora/site/{ENCODED_SEGMENT}/",
        ):
            response, body = await _on_the_wire(client, path, accept_encoding)
            assert response.status_code == 404, path
            assert body == missing_body == SITE_404, path
            assert _header_list(response) == _header_list(missing), path

    async def test_the_compressed_copies_of_a_site_without_404_html_are_the_neutral_404(self, client, environment):
        bare_ref = await _storage_ref(environment, "zonder404")
        _store_compressed(environment, bare_ref, "index.html", content=b"<h1>kaal</h1>" * 200)
        reference, reference_body = await _on_the_wire(client, "/nergens/niks/", "br")
        for path in (
            f"/aurora/zonder404/{ENCODED_SEGMENT}/br/index.html",
            f"/aurora/zonder404/{ENCODED_SEGMENT}/gzip/",
        ):
            response, body = await _on_the_wire(client, path, "br")
            assert response.status_code == 404, path
            assert body == reference_body, path
            assert _header_list(response) == _header_list(reference), path

    async def test_a_preview_is_negotiated(self, client, environment):
        copies = _store_compressed(environment, environment.world.preview_storage, "index.html")
        response, body = await _on_the_wire(client, "/aurora/site/_preview/pr-42/", "br")
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "br"
        assert body == copies["br"]
        assert response.headers["etag"] == self._etag(environment.world.preview_version_id, "br")
        assert response.headers["vary"] == self.VARIES
        assert response.headers["x-robots-tag"] == "noindex, nofollow"
        unpacked, body = await _on_the_wire(client, "/aurora/site/_preview/pr-42/", None)
        assert body == PREVIEW_INDEX
        assert unpacked.headers["x-robots-tag"] == "noindex, nofollow"

    async def test_a_version_view_is_negotiated(self, client, environment):
        copies = self._css_compressed(environment)
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        path = f"/aurora/site/_version/{environment.world.site_live_id}/stijl.css"
        response, body = await _on_the_wire(client, path, "gzip")
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "gzip"
        assert body == copies["gzip"]
        assert response.headers["etag"] == self._etag(environment.world.site_live_id, "gzip")
        assert response.headers["vary"] == self.VARIES
        assert response.headers["cache-control"] == "no-store"
        unpacked, body = await _on_the_wire(client, path, "identity")
        assert body == b"body{}"
        assert unpacked.headers["cache-control"] == "no-store"


class TestGunzipResponse:
    """The unpacking itself, against a bare ASGI send: bounded pieces however
    well the file compresses, and a HEAD that never opens the file."""

    @staticmethod
    async def _run(response: _GunzipResponse, scope: dict) -> list[dict]:
        sent: list[dict] = []

        async def receive() -> dict:
            # A client that stays connected: an answer that came back at once
            # would keep Starlette's disconnect listener spinning forever.
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            sent.append(message)

        await response({"type": "http", "method": "GET", "headers": [], "extensions": {}, **scope}, receive, send)
        return sent

    @pytest.mark.parametrize(
        "content",
        [
            b"a" * (6 * 1024 * 1024),  # 6 MiB that packs into a few KiB
            b"".join(f"{n:08d} ".encode() for n in range(300_000)),  # 2.7 MB that packs less
            b"x",
            b"",
        ],
    )
    def test_pieces_stay_within_512_kib_and_join_to_the_file(self, tmp_path: Path, content: bytes):
        path = tmp_path / "bestand.gz"
        path.write_bytes(gzip.compress(content, mtime=0))
        pieces = list(precompress.gunzip(path))
        assert b"".join(pieces) == content
        assert all(0 < len(piece) <= 512 * 1024 for piece in pieces)
        if len(content) > 512 * 1024:
            assert len(pieces) > 1

    def test_a_truncated_copy_fails_after_what_it_holds(self, tmp_path: Path):
        """A chunked answer without Content-Length would otherwise end as if
        the file were complete."""
        content = b"".join(f"{n:08d} ".encode() for n in range(300_000))
        whole = gzip.compress(content, mtime=0)
        path = tmp_path / "afgekapt.gz"
        path.write_bytes(whole[: len(whole) // 2])
        pieces = precompress.gunzip(path)
        received = b"".join(next(pieces) for _ in range(2))
        assert content.startswith(received)
        with pytest.raises(OSError, match="ends before its stream does"):
            list(pieces)

    async def test_a_large_file_goes_out_over_several_body_messages(self, tmp_path: Path):
        content = b"a" * (3 * 1024 * 1024)
        path = tmp_path / "groot.css.gz"
        path.write_bytes(gzip.compress(content, mtime=0))
        response = _GunzipResponse(path, status_code=200, headers={}, media_type="text/css")
        sent = await self._run(response, {})
        start = sent[0]
        assert start["type"] == "http.response.start"
        assert b"content-length" not in dict(start["headers"])
        bodies = [m["body"] for m in sent if m["type"] == "http.response.body" and m["body"]]
        assert b"".join(bodies) == content
        assert len(bodies) >= 6
        assert all(len(body) <= 512 * 1024 for body in bodies)

    async def test_head_answers_without_opening_the_file(self, tmp_path: Path):
        response = _GunzipResponse(
            tmp_path / "bestaat-niet.gz", status_code=404, headers={"ETag": '"x"'}, media_type="text/html"
        )
        sent = await self._run(response, {HEAD_SCOPE_KEY: True})
        assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
        assert sent[0]["status"] == 404
        assert (b"etag", b'"x"') in sent[0]["headers"]
        assert sent[1]["body"] == b""
        assert sent[1]["more_body"] is False

    async def test_a_get_does_open_the_file(self, tmp_path: Path):
        """The counterpart of the HEAD above: the missing file is noticed."""
        response = _GunzipResponse(tmp_path / "bestaat-niet.gz", status_code=200, headers={}, media_type="text/css")
        with pytest.raises(FileNotFoundError):
            await self._run(response, {})


class TestAudit:
    async def test_refusal_becomes_audited(self, client, environment):
        await client.get("/aurora/bestaat-niet/")
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        row = rows[0]
        assert row.result == "refused"
        assert row.reason_code == "UNKNOWN_SITE"
        assert row.refs["group"] == "aurora"
        assert row.refs["site"] == "bestaat-niet"

    async def test_public_allow_does_not_become_audited(self, client, environment):
        response = await client.get("/aurora/site/")
        assert response.status_code == 200
        assert await _audit_rows(environment) == []

    async def test_looking_at_protected_content_becomes_audited(self, client, environment):
        """Viewing non-public content is logged, with the short retention
        (docs/audit-log.md). Key, sso and a login-gated preview each count."""
        set_content_session_cookie(
            client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/", "/aurora/site/")
        )
        assert (await client.get("/aurora/intern/")).status_code == 200
        assert (await client.get("/aurora/site/_preview/pr-besloten/")).status_code == 200

        rows = await _audit_rows(environment)
        assert [(row.result, row.refs["site"], row.refs["kind"]) for row in rows] == [
            ("allowed", "intern", "live"),
            ("allowed", "site", "preview"),
        ]
        assert all(row.actor_pseudonym is not None for row in rows)

    async def test_a_secret_link_counts_once_not_twice(self, client, environment):
        """Redeeming ?key= answers with a redirect; the view is the request that
        follows it, so that is the one row."""
        response = await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        assert response.status_code == 302
        assert (await client.get("/aurora/geheim/")).status_code == 200

        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].result == "allowed"
        # A secret-link visitor is not signed in, so there is nobody to name;
        # the link itself is named by its selector, never by its verifier.
        assert rows[0].actor_pseudonym is None
        selector, verifier = environment.world.key_plain.split(".")
        assert rows[0].refs["selector"] == selector
        assert verifier not in str(rows[0].refs)

    async def test_a_page_counts_its_parts_do_not(self, client, environment):
        """A page with fifty parts is one look, not fifty."""
        await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        assert (await client.get("/aurora/geheim/stijl.css")).status_code == 200
        assert (await client.get("/aurora/geheim/map/")).status_code == 200

        rows = await _audit_rows(environment)
        assert [row.refs["path"] for row in rows] == ["map/"]

    async def test_a_revisit_from_cache_still_counts(self, client, environment):
        await client.get(f"/aurora/geheim/?key={environment.world.key_plain}")
        etag = (await client.get("/aurora/geheim/")).headers["etag"]
        revisit = await client.get("/aurora/geheim/", headers={"If-None-Match": etag})
        assert revisit.status_code == 304

        assert len(await _audit_rows(environment)) == 2

    async def test_refs_contain_never_the_query_string(self, client, environment):
        # A refused key is audited, but without the key itself: the references
        # carry only the path, never the query.
        response = await client.get("/aurora/geheim/pagina.html?key=verkeerd.sleutelwaarde&x=1")
        assert response.status_code == 302
        assert response.headers["location"] == "/aurora/geheim/pagina.html?x=1"
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].result == "refused"
        assert rows[0].reason_code == "KEY_INVALID"
        assert rows[0].refs["path"] == "pagina.html"
        row = json.dumps(rows[0].refs)
        assert "key=" not in row
        assert "sleutelwaarde" not in row

    async def test_version_access_becomes_audited(self, client, environment):
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        response = await client.get(f"/aurora/site/_version/{environment.world.site_live_id}/")
        assert response.status_code == 200
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].result == "allowed"
        assert rows[0].refs["kind"] == "version"
        assert rows[0].actor_pseudonym is not None

    async def test_login_redirect_becomes_audited(self, client, environment):
        await client.get("/aurora/intern/")
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].result == "login_redirect"

    async def test_path_validation_refusal_becomes_audited(self, environment):
        await _raw_request(environment.app, "/aurora/site/..%2fx")
        rows = await _audit_rows(environment)
        assert len(rows) == 1
        assert rows[0].result == "refused"
        assert rows[0].reason_code == "PATH_INVALID"


async def _rename_group(environment: Environment, slug: str) -> None:
    async with environment.factory() as db:
        (await db.scalar(select(Group).where(Group.slug == "aurora"))).slug = slug
        await db.commit()


async def _rename_site(environment: Environment, old: str, new: str) -> None:
    async with environment.factory() as db:
        (await db.scalar(select(Site).where(Site.slug == old))).slug = new
        await db.commit()


async def _sunset(environment: Environment, namespace, slug: str) -> str:
    """The `Sunset` an old slug's redirect should carry."""
    async with environment.factory() as db:
        retired_at = await db.scalar(select(namespace.retired_at).where(namespace.slug == slug))
    return format_datetime(redirect_ends_at(retired_at), usegmt=True)


async def _move_back(environment: Environment, namespace, slug: str, days: int) -> None:
    """Dates the retirement of an old slug this many days back."""
    async with environment.factory() as db:
        await db.execute(
            update(namespace)
            .where(namespace.slug == slug)
            .values(retired_at=namespace.retired_at - timedelta(days=days))
        )
        await db.commit()


class TestOldAddress:
    """Spec 7.7: an old address redirects whoever may see the site at its
    current address, and answers everyone else exactly as before the rename,
    whatever Referer comes along."""

    NAVIGATION: ClassVar[dict[str, str]] = {"Sec-Fetch-Dest": "document", "Sec-Fetch-Site": "none"}
    IMAGE: ClassVar[dict[str, str]] = {"Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "same-origin"}

    async def test_a_page_redirects_to_the_same_path_at_the_new_address(self, client, environment):
        await _rename_site(environment, "site", "nieuw")

        response = await client.get("/aurora/site/docs/?utm=x")

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/nieuw/docs/?utm=x"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["sunset"] == await _sunset(environment, SiteSlug, "site")
        assert response.content == b""
        followed = await client.get(response.headers["location"])
        assert followed.status_code == 200
        assert followed.content == b"<h1>docs</h1>"

    async def test_a_renamed_group_takes_every_site_along(self, client, environment):
        await _rename_group(environment, "borealis")

        response = await client.get("/aurora/site/stijl.css")

        assert response.status_code == 301
        assert response.headers["location"] == "/borealis/site/stijl.css"
        assert response.headers["sunset"] == await _sunset(environment, GroupSlug, "aurora")

    async def test_a_group_and_a_site_both_renamed_go_in_one_step_until_the_first_ends(self, client, environment):
        await _rename_group(environment, "borealis")
        await _move_back(environment, GroupSlug, "aurora", days=10)
        await _rename_site(environment, "site", "nieuw")

        response = await client.get("/aurora/site/docs/")

        assert response.status_code == 301
        assert response.headers["location"] == "/borealis/nieuw/docs/"
        assert response.headers["sunset"] == await _sunset(environment, GroupSlug, "aurora")
        assert (await client.get("/borealis/site/docs/")).headers["location"] == "/borealis/nieuw/docs/"
        assert (await client.get("/aurora/nieuw/docs/")).headers["location"] == "/borealis/nieuw/docs/"

    async def test_every_key_leaves_the_query_and_the_rest_stays(self, client, environment):
        await _rename_site(environment, "site", "nieuw")

        response = await client.get("/aurora/site/?a=1&key=x&b=2&key=AbCdEfGh")

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/nieuw/?a=1&b=2"

    async def test_an_encoded_path_stays_encoded(self, environment):
        await _rename_site(environment, "site", "nieuw")

        status, headers, _ = await _raw_request(environment.app, "/aurora/site/een%20map/%3Fniet-de-query")

        assert status == 301
        assert dict(headers)["location"] == "/aurora/nieuw/een%20map/%3Fniet-de-query"

    async def test_a_preview_redirects_to_the_preview_at_the_new_address(self, client, environment):
        await _rename_site(environment, "site", "nieuw")

        response = await client.get("/aurora/site/_preview/pr-42/")

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/nieuw/_preview/pr-42/"

    async def test_a_version_view_redirects_a_member_without_an_audit_row(self, client, environment):
        await _rename_site(environment, "site", "nieuw")
        set_content_session_cookie(client, environment.app, sub="lid-actief", sites=("/aurora/site/",))
        version = environment.world.site_live_id

        response = await client.get(f"/aurora/site/_version/{version}/")

        assert response.status_code == 301
        assert response.headers["location"] == f"/aurora/nieuw/_version/{version}/"
        assert await _audit_rows(environment) == []

    async def test_a_secret_link_at_the_old_address_sets_its_cookie_for_the_new_path(self, client, environment):
        await _rename_site(environment, "geheim", "verborgen")

        response = await client.get(f"/aurora/geheim/map/?key={environment.world.key_plain}&x=1")

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/verborgen/map/?x=1"
        set_cookie = response.headers["set-cookie"]
        assert "Path=/aurora/verborgen/" in set_cookie
        value = set_cookie.split(";", 1)[0].removeprefix(f"{KEY_COOKIE}=")
        secret = environment.app.state.settings.session_secret
        assert check_signature(secret, value) == f"key:{environment.world.key_id}"
        followed = await client.get(response.headers["location"])
        assert followed.status_code == 200
        assert followed.content == b"<h1>map</h1>"

    async def test_a_secret_link_to_a_preview_sets_its_cookie_for_the_new_preview_path(self, client, environment):
        async with environment.factory() as db:
            site = await db.scalar(select(Site).where(Site.slug == "geheim"))
            db.add(Preview(site_id=site.id, ref="pr-7", version_id=environment.world.secret_live_id))
            await db.commit()
        await _rename_site(environment, "geheim", "verborgen")

        response = await client.get(f"/aurora/geheim/_preview/pr-7/?key={environment.world.key_plain}")

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/verborgen/_preview/pr-7/"
        assert "Path=/aurora/verborgen/_preview/pr-7/" in response.headers["set-cookie"]

    async def test_the_first_visit_to_a_version_view_logs_in_at_the_old_address(self, client, environment):
        await _rename_site(environment, "site", "nieuw")
        path = f"/aurora/site/_version/{environment.world.site_live_id}/"

        response = await client.get(path, headers=self.NAVIGATION)

        assert response.status_code == 302
        assert response.headers["location"] == f"/-/login?returnTo={quote(path, safe='')}"

    async def test_the_key_cookie_of_the_old_path_is_set_again_for_the_new_one_on_a_navigation(
        self, client, environment
    ):
        await _rename_site(environment, "geheim", "verborgen")
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/aurora/geheim/")

        response = await client.get("/aurora/geheim/", headers=self.NAVIGATION)

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/verborgen/"
        set_cookie = response.headers["set-cookie"]
        assert "Path=/aurora/verborgen/" in set_cookie
        assert set_cookie.split(";", 1)[0] == f"{KEY_COOKIE}={_signed_key_cookie(environment)}"
        followed = await client.get("/aurora/verborgen/", headers=self.NAVIGATION)
        assert followed.status_code == 200
        assert followed.content == SECRET_INDEX

    async def test_a_page_of_the_new_address_loads_an_old_path_without_a_new_cookie(self, client, environment):
        await _rename_site(environment, "geheim", "verborgen")
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/aurora/geheim/")

        response = await client.get(
            "/aurora/geheim/stijl.css", headers={**self.IMAGE, "Referer": f"{BASE_URL}/aurora/verborgen/"}
        )

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/verborgen/stijl.css"
        assert "set-cookie" not in response.headers

    async def test_an_allowed_request_from_another_sites_page_is_still_refused(self, client, environment):
        await _rename_site(environment, "geheim", "verborgen")
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/aurora/geheim/")
        unknown = await client.get("/aurora/bestaat-niet/")

        response = await client.get(
            "/aurora/geheim/stijl.css", headers={**self.IMAGE, "Referer": f"{BASE_URL}/aurora/site/"}
        )

        assert response.status_code == 404
        assert response.content == unknown.content
        rows = await _audit_rows(environment)
        assert (rows[-1].reason_code, rows[-1].refs["site"]) == ("FOREIGN_SUBRESOURCE", "geheim")

    @pytest.mark.parametrize("slug", ["geheim", "intern"])
    async def test_a_refused_visitor_gets_the_answer_of_before_the_rename_for_every_referer(
        self, client, environment, slug
    ):
        """Keys only (geheim) and SSO (intern), anonymous: before and after
        the rename, a navigation and a page's own request, with no Referer,
        the old address, the new address and another site as Referer."""
        cases = [
            (headers, referer)
            for headers in (self.NAVIGATION, self.IMAGE)
            for referer in (None, f"/aurora/{slug}/", f"/aurora/{slug}-nieuw/", "/aurora/site/")
        ]

        async def answers() -> list[tuple]:
            found = []
            for headers, referer in cases:
                sent = {**headers, **({"Referer": f"{BASE_URL}{referer}"} if referer else {})}
                response = await client.get(f"/aurora/{slug}/stijl.css", headers=sent)
                found.append((response.status_code, _header_list(response), response.content))
            return found

        before = await answers()
        await _rename_site(environment, slug, f"{slug}-nieuw")
        after = await answers()

        assert after == before
        assert {status for status, _, _ in after} == ({404} if slug == "geheim" else {302, 404})

    async def test_an_anonymous_visitor_logs_in_at_the_old_address(self, client, environment):
        await _rename_site(environment, "intern", "binnen")

        response = await client.get("/aurora/intern/x.html?y=1", headers=self.NAVIGATION)

        assert response.status_code == 302
        assert response.headers["location"] == f"/-/login?returnTo={quote('/aurora/intern/x.html?y=1', safe='')}"
        rows = await _audit_rows(environment)
        assert [(row.result, row.refs["site"]) for row in rows] == [("login_redirect", "intern")]

    async def test_a_session_cookie_of_the_old_path_gets_the_redirect(self, client, environment):
        """The cookie stays with the old path: at the new one the visitor is
        anonymous until the login shortcut sets one there (test_sessions.py)."""
        await _rename_site(environment, "intern", "binnen")
        set_content_session_cookie(client, environment.app, sub="willekeurige-kijker", sites=("/aurora/intern/",))

        response = await client.get("/aurora/intern/", headers=self.NAVIGATION)
        followed = await client.get(response.headers["location"], headers=self.NAVIGATION)

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/binnen/"
        assert followed.status_code == 302
        assert followed.headers["location"] == f"/-/login?returnTo={quote('/aurora/binnen/', safe='')}"

    async def test_the_first_visit_to_a_preview_logs_in_at_the_old_address(self, client, environment):
        await _rename_site(environment, "site", "nieuw")
        path = "/aurora/site/_preview/pr-besloten/"

        response = await client.get(path, headers=self.NAVIGATION)

        assert response.status_code == 302
        assert response.headers["location"] == f"/-/login?returnTo={quote(path, safe='')}"

    async def test_a_refusal_is_audited_with_the_slugs_asked_for(self, client, environment):
        await _rename_site(environment, "geheim", "verborgen")

        response = await client.get("/aurora/geheim/")

        assert response.status_code == 404
        rows = await _audit_rows(environment)
        assert [(row.result, row.reason_code, row.refs["site"]) for row in rows] == [
            ("refused", "NO_ACCESS", "geheim")
        ]

    async def test_the_redirect_writes_no_audit_row_and_the_look_at_the_new_address_does(self, client, environment):
        await _rename_site(environment, "geheim", "verborgen")
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/")

        redirect = await client.get("/aurora/geheim/")
        assert redirect.status_code == 301
        assert await _audit_rows(environment) == []

        await client.get(redirect.headers["location"])
        rows = await _audit_rows(environment)
        assert [(row.result, row.refs["site"]) for row in rows] == [("allowed", "verborgen")]

    async def test_a_selector_alone_gets_the_code_page_at_the_old_address(self, client, environment):
        await _rename_site(environment, "geheim", "verborgen")
        selector = environment.world.key_plain.split(".")[0]

        response = await client.get(f"/aurora/geheim/?key={selector}")

        assert response.status_code == 200
        assert 'value="/aurora/geheim/"' in response.text

    async def test_head_gets_the_redirect_too(self, client, environment):
        await _rename_site(environment, "site", "nieuw")

        response = await client.head("/aurora/site/docs/")

        assert response.status_code == 301
        assert response.headers["location"] == "/aurora/nieuw/docs/"

    async def test_once_the_redirect_has_ended_the_old_address_is_the_neutral_404(self, client, environment):
        await _rename_site(environment, "site", "nieuw")
        await _move_back(environment, SiteSlug, "site", days=32)
        unknown = await client.get("/aurora/bestaat-niet/")

        response = await client.get("/aurora/site/")

        assert response.status_code == 404
        assert response.content == unknown.content
        assert _header_list(response) == _header_list(unknown)

    async def test_a_site_that_took_a_released_slug_is_served_as_itself(self, client, environment):
        await _rename_site(environment, "site", "nieuw")
        async with environment.factory() as db:
            await db.execute(delete(SiteSlug).where(SiteSlug.slug == "site"))
            group = await db.scalar(select(Group).where(Group.slug == "aurora"))
            member = await db.scalar(select(Member))
            claimant = Site(
                group_id=group.id,
                slug="site",
                title="Opvolger",
                access_base=AccessBase.PUBLIC,
                external_sources=False,
                sandbox=False,
            )
            db.add(claimant)
            await db.flush()
            version_id = uuid.uuid4()
            environment.store.store_version(claimant.id, version_id, {"index.html": b"<h1>opvolger</h1>"})
            db.add(
                Version(
                    id=version_id,
                    site_id=claimant.id,
                    target=VersionTarget.LIVE,
                    member_id=member.id,
                )
            )
            await db.flush()
            claimant.live_version_id = version_id
            await db.commit()

        response = await client.get("/aurora/site/")

        assert response.status_code == 200
        assert response.content == b"<h1>opvolger</h1>"


    async def test_a_released_slug_serves_the_site_that_took_it_under_its_own_access(self, client, environment):
        """`site` moves and, while its old address still redirects, a group
        admin gives that slug to `geheim` (api/admin/, `release`): the old
        address is now `geheim`'s, behind its secret link, and no longer a
        redirect to `nieuw` for anyone."""
        await _rename_site(environment, "site", "nieuw")
        async with environment.factory() as db:
            await db.execute(delete(SiteSlug).where(SiteSlug.slug == "site"))
            await db.commit()
        await _rename_site(environment, "geheim", "site")
        unknown = await client.get("/aurora/bestaat-niet/")

        anonymous = await client.get("/aurora/site/")
        client.cookies.set(KEY_COOKIE, _signed_key_cookie(environment), domain="toon.example", path="/aurora/site/")
        with_the_key = await client.get("/aurora/site/")

        assert anonymous.status_code == 404
        assert anonymous.content == unknown.content
        assert with_the_key.status_code == 200
        assert with_the_key.content == SECRET_INDEX
        rows = await _audit_rows(environment)
        assert [(row.result, row.reason_code) for row in rows if row.refs.get("site") == "site"] == [
            ("refused", "NO_ACCESS"),
            ("allowed", "OK"),
        ]


class TestCurrentAddress:
    """serving/addresses.py on its own."""

    async def test_two_current_slugs_have_no_other_address(self, environment):
        async with environment.factory() as db:
            assert await addresses.current_address(db, "aurora", "site", datetime.now(UTC)) is None

    async def test_an_old_group_slug_with_an_unknown_site_leads_nowhere(self, environment):
        await _rename_group(environment, "borealis")
        async with environment.factory() as db:
            assert await addresses.current_address(db, "aurora", "bestaat-niet", datetime.now(UTC)) is None
            assert await addresses.current_address(db, "aurora", "site", datetime.now(UTC)) is not None

    def test_a_path_keeps_everything_after_the_two_segments(self):
        address = addresses.CurrentAddress("borealis", "nieuw", datetime.now(UTC))

        assert addresses.relocate("/aurora/site/a/b?c=d", "aurora", "site", address) == "/borealis/nieuw/a/b?c=d"
        assert addresses.relocate("/aurora/site", "aurora", "site", address) == "/borealis/nieuw"
        assert addresses.relocate("/aurora/site?c=d", "aurora", "site", address) == "/borealis/nieuw?c=d"
