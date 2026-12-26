"""Integration tests for create_app() (main.py): the full wiring of the rate
limit middleware, session handling, the platform/auth routes and the serving
router as catch-all.

Only `test_unknown_site_gives_neutral_404_by_full_stack` touches a
real PostgreSQL test container (through the conftest fixture
`migrated_dsn`); the other tests need no reachable DB, because the routes
involved never touch it (lexical redirect, /-/login).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from helpers_oidc import MockIdP, make_client_jwk, make_oidc_client, set_content_session_cookie
from sqlalchemy.ext.asyncio import async_sessionmaker

from toon.audit.ip_crypto import _key_id
from toon.audit.log import AuditLog
from toon.auth.oidc import OidcClient
from toon.auth.sessions import CONTENT_ANCHOR_COOKIE, SessionStore, sign
from toon.config import ConfigurationError, Settings
from toon.ingest.store import ContentStore
from toon.main import API_VERSION, ApiVersionHeaderMiddleware, SessionRecheckMiddleware, create_app
from toon.ratelimit import FEEDBACK_API_HEADERS, InMemoryCounter
from toon.security_headers import HSTS, PERMISSIONS_POLICY
from toon.serving import feedback_api
from toon.serving.feedback_api import PREFLIGHT_HEADERS
from toon.serving.feedback_body import BodyBudget
from toon.serving.feedback_editor import FeedbackEditor, editor_csp, frame_url, script_url
from toon.serving.feedback_widget import WidgetBundle, widget_url
from toon.serving.response import NEUTRAL_404_BODY

BASE_URL = "https://toon.example"


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    base: dict[str, object] = {
        "db_url": "postgresql+asyncpg://ongebruikt:ongebruikt@localhost:5432/ongebruikt",
        "content_root": tmp_path / "content",
        "oidc_issuer": "https://idp.example",
        "oidc_client_id": "toon-client",
        "oidc_client_private_jwk": make_client_jwk(),
        "oidc_required_acr": "urn:acr:hoog",
        "session_secret": "sessie-geheim-van-minstens-32-bytes!",
        "audit_pepper": "audit-pepper-van-minstens-32-bytes!!",
        "audit_ip_key": "a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=",
        "environment": "dev",
        "content_base_url": BASE_URL,
    }
    base.update(overrides)
    return Settings(**base)


def _client_for(app: FastAPI, base: str = BASE_URL) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=base, follow_redirects=False
    )


async def test_app_boots_with_test_settings(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        assert app.state.settings is settings
        assert isinstance(app.state.session_store, SessionStore)
        assert isinstance(app.state.content_store, ContentStore)
        assert isinstance(app.state.oidc_client, OidcClient)
        assert app.state.session_factory is not None
        assert app.state.audit_log is not None


async def test_startup_logs_the_idp_configuration_without_any_secret(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """One INFO line naming the issuer and the client id, so a wrong configuration
    shows up straight away. The private key and the client secret never do."""
    private_jwk = make_client_jwk()
    settings = _make_settings(
        tmp_path,
        oidc_issuer="https://idp.example/realms/toon",
        oidc_client_id="toon-client",
        oidc_client_private_jwk=private_jwk,
    )
    app = create_app(settings)

    with caplog.at_level(logging.INFO, logger="toon.main"):
        async with app.router.lifespan_context(app):
            pass

    lines = [row.getMessage() for row in caplog.records if row.name == "toon.main"]
    configuration = [line for line in lines if "OIDC configuration" in line]
    assert len(configuration) == 1
    assert "https://idp.example/realms/toon" in configuration[0]
    assert "toon-client" in configuration[0]
    assert private_jwk not in caplog.text
    assert settings.session_secret not in caplog.text
    assert settings.audit_pepper not in caplog.text


async def test_startup_log_of_the_idp_configuration_carries_no_client_secret(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = _make_settings(
        tmp_path,
        oidc_client_auth="client_secret_post",
        oidc_client_private_jwk="",
        oidc_client_secret="geheim-van-de-client",
    )
    app = create_app(settings)

    with caplog.at_level(logging.INFO, logger="toon.main"):
        async with app.router.lifespan_context(app):
            pass

    assert "OIDC configuration" in caplog.text
    assert "geheim-van-de-client" not in caplog.text


_PREVIOUS_PEPPER = "a-previous-audit-pepper-of-at-least-32-bytes"
_PREVIOUS_IP_KEYS = (base64.b64encode(b"m" * 32).decode(), base64.b64encode(b"n" * 32).decode())


@pytest.mark.parametrize(
    ("previous", "counts"),
    [
        ({"audit_pepper_previous": _PREVIOUS_PEPPER}, "1 previous pepper(s), 0 previous IP key(s)"),
        ({"audit_ip_key_previous": _PREVIOUS_IP_KEYS[0]}, "0 previous pepper(s), 1 previous IP key(s)"),
        (
            {"audit_pepper_previous": _PREVIOUS_PEPPER, "audit_ip_key_previous": ",".join(_PREVIOUS_IP_KEYS)},
            "1 previous pepper(s), 2 previous IP key(s)",
        ),
    ],
    ids=["pepper", "ip-key", "both"],
)
async def test_startup_logs_a_secret_rotation_as_counts_only(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, previous: dict[str, str], counts: str
) -> None:
    """Either rotation alone is enough for the line. It says how many previous
    secrets are configured, never which: no pepper, no key, no key id."""
    settings = _make_settings(tmp_path, **previous)
    app = create_app(settings)

    with caplog.at_level(logging.WARNING, logger="toon.main"):
        async with app.router.lifespan_context(app):
            pass

    lines = [row.getMessage() for row in caplog.records if row.name == "toon.main"]
    assert [line for line in lines if "rotation" in line] == [f"Audit secret rotation in progress: {counts}"]
    for pepper in settings.audit_peppers:
        assert pepper not in caplog.text
    for key in (settings.audit_ip_key_bytes, *settings.audit_ip_keys_previous_bytes):
        assert base64.b64encode(key).decode() not in caplog.text
        assert _key_id(key).hex() not in caplog.text


_SMTP = {"smtp_host": "relay.mail.svc", "smtp_from": "noreply@example.org", "base_url": "https://beheer.toon.example"}
_HARDENED = {
    "environment": "productie",
    "behind_proxy": True,
    "oidc_iss_required": True,
}


@pytest.mark.parametrize(
    ("overrides", "warned"),
    [
        ({**_SMTP, **_HARDENED, "smtp_tls": "none"}, True),
        ({**_SMTP, **_HARDENED}, False),
        ({**_SMTP, "smtp_tls": "none"}, False),
        ({**_HARDENED, "base_url": "https://beheer.toon.example", "smtp_tls": "none"}, False),
    ],
    ids=["hardened-without-tls", "hardened-starttls", "dev-without-tls", "no-email"],
)
async def test_startup_warns_once_about_email_without_tls_in_production(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, overrides: dict, warned: bool
) -> None:
    """The ZAD relay offers no TLS today, so production may have to run
    without it; that is said, with the host and never the password."""
    settings = _make_settings(tmp_path, smtp_username="toon", smtp_password="relay-wachtwoord", **overrides)
    app = create_app(settings)

    with caplog.at_level(logging.WARNING, logger="toon.main"):
        async with app.router.lifespan_context(app):
            assert not app.state.notification_task.done()
        assert app.state.notification_task.done()

    lines = [row.getMessage() for row in caplog.records if "TOON_SMTP_TLS=none" in row.getMessage()]
    assert lines == (
        ["TOON_SMTP_TLS=none: feedback email and the SMTP password go to relay.mail.svc without TLS"] if warned else []
    )
    assert "relay-wachtwoord" not in caplog.text


async def test_startup_without_a_secret_rotation_logs_no_rotation(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = create_app(_make_settings(tmp_path))

    with caplog.at_level(logging.INFO, logger="toon.main"):
        async with app.router.lifespan_context(app):
            pass

    assert "OIDC configuration" in caplog.text
    assert "rotation" not in caplog.text


async def test_the_audit_log_is_given_the_previous_peppers(tmp_path: Path) -> None:
    """So the daily lookup cap spans a pepper rotation; test_audit.py tests the
    counting itself against the database."""
    settings = _make_settings(tmp_path, audit_pepper_previous=f"{_PREVIOUS_PEPPER},{'c' * 32}")
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        assert app.state.audit_log._previous_peppers == (_PREVIOUS_PEPPER, "c" * 32)


_OLD_PEPPER = "  an old audit pepper, with a comma, of at least 32 bytes  "
_OLD_IP_KEY = base64.b64encode(b"o" * 32).decode()
_OLD_SESSION_SECRET = "an-old-session-secret-of-at-least-32-bytes"
_OLD_DATABASE_PASSWORD = "an-old-database-password"
_OLD_OPERATOR_NAME = "The Old Operator Name"


def _without_server_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.upper().startswith("TOON_"):
            monkeypatch.delenv(name)


async def test_an_app_on_only_the_old_names_does_not_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """From the environment alone, as the container starts it. The refusal names
    the variables to set, and no value."""
    _without_server_variables(monkeypatch)
    private_jwk = make_client_jwk()
    for name, value in {
        "PLAK_DB_URL": f"postgresql+asyncpg://unused:{_OLD_DATABASE_PASSWORD}@localhost:5432/unused",
        "PLAK_CONTENT_ROOT": str(tmp_path / "content"),
        "PLAK_OIDC_ISSUER": "https://idp.example",
        "PLAK_OIDC_CLIENT_ID": "a-client",
        "PLAK_OIDC_CLIENT_PRIVATE_JWK": private_jwk,
        "PLAK_SESSION_SECRET": _OLD_SESSION_SECRET,
        "PLAK_AUDIT_PEPPER": _OLD_PEPPER,
        "PLAK_AUDIT_IP_KEY": _OLD_IP_KEY,
        "PLAK_CONTENT_BASE_URL": BASE_URL,
        "PLAK_ENVIRONMENT": "dev",
    }.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(ConfigurationError) as excinfo:
        create_app()

    message = str(excinfo.value)
    assert "TOON_DB_URL: Field required" in message
    assert "PLAK_" not in message
    for secret in (_OLD_PEPPER, _OLD_IP_KEY, _OLD_SESSION_SECRET, _OLD_DATABASE_PASSWORD, private_jwk):
        assert secret not in message


async def test_the_old_names_beside_the_new_ones_are_not_read_and_not_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From the environment alone, as the container starts it: the log has no
    line on them, not even when an old audit secret differs from the new one."""
    _without_server_variables(monkeypatch)
    settings = _make_settings(tmp_path)
    for name, value in {
        "TOON_DB_URL": settings.db_url,
        "TOON_CONTENT_ROOT": str(settings.content_root),
        "TOON_OIDC_ISSUER": settings.oidc_issuer,
        "TOON_OIDC_CLIENT_ID": settings.oidc_client_id,
        "TOON_OIDC_CLIENT_PRIVATE_JWK": settings.oidc_client_private_jwk,
        "TOON_SESSION_SECRET": settings.session_secret,
        "TOON_AUDIT_PEPPER": settings.audit_pepper,
        "TOON_AUDIT_IP_KEY": settings.audit_ip_key,
        "TOON_CONTENT_BASE_URL": settings.content_base_url,
        "TOON_ENVIRONMENT": settings.environment,
        "PLAK_HOST": "https://admin.example.org",
        "PLAK_OPERATOR_NAME": _OLD_OPERATOR_NAME,
        "PLAK_AUDIT_PEPPER": _OLD_PEPPER,
        "PLAK_AUDIT_IP_KEY": _OLD_IP_KEY,
        "PLAK_AUDIT_PEPPER_PREVIOUS": _PREVIOUS_PEPPER,
    }.items():
        monkeypatch.setenv(name, value)
    app = create_app()

    with caplog.at_level(logging.INFO, logger="toon.main"):
        async with app.router.lifespan_context(app):
            assert app.state.audit_log._pepper == settings.audit_pepper
            assert app.state.audit_log._previous_peppers == ()
            assert app.state.settings.operator_name == ""

    assert "OIDC configuration" in caplog.text
    assert "PLAK_" not in caplog.text
    assert "rotation" not in caplog.text


async def test_robots_txt_not_shadowed_by_the_content_catch_all(tmp_path: Path) -> None:
    """The platform routes (pages.router) sit in main.py ahead of the
    serving catch-all; this pins that /robots.txt keeps being served by that
    route and is not read as a groep/site pair."""
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    async with app.router.lifespan_context(app), _client_for(app) as client:
        resp = await client.get("/robots.txt")

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    # On the content host: the published sites are exactly what may be
    # indexed. The admin host gets `Disallow: /` (test_host_separation.py).
    assert resp.text == "User-agent: *\nDisallow:\n"


async def test_unknown_site_gives_neutral_404_by_full_stack(
    tmp_path: Path, migrated_dsn: str
) -> None:
    settings = _make_settings(tmp_path, db_url=migrated_dsn)
    app = create_app(settings)

    # create_app() binds its own session factory straight to the shared test
    # container, and the refusal below really does write an audit row
    # (fail-open, its own commit). Without this rollback transaction (same
    # pattern as test_serving.py) that row would stay visible to other test
    # files sharing the same container (READ COMMITTED sees each other's
    # commits).
    async with app.router.lifespan_context(app), app.state.engine.connect() as connection:
        transaction = await connection.begin()
        factory = async_sessionmaker(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
        app.state.session_factory = factory
        app.state.audit_log = AuditLog(factory, settings.audit_pepper, settings.audit_ip_key_bytes)
        try:
            async with _client_for(app) as client:
                resp = await client.get("/onbekende-groep/onbekend-site/")
                # A refusal that went through the access gate and the audit
                # log, next to one that never got past the host separation:
                # same body, same headers. That is the whole promise
                # (docs/security.md), and the header set is the half most
                # likely to drift.
                elsewhere = await client.get("/-/onbekend")
        finally:
            await transaction.rollback()

    assert resp.status_code == 404
    assert resp.content == NEUTRAL_404_BODY
    assert resp.headers["cache-control"] == "no-store"
    assert sorted(resp.headers.multi_items()) == sorted(elsewhere.headers.multi_items())


async def test_login_redirect_to_idp(tmp_path: Path) -> None:
    idp = MockIdP()
    settings = _make_settings(tmp_path, oidc_issuer=idp.issuer)
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        # create_app() puts an OidcClient with a real httpx client on
        # app.state itself; here we replace only the underlying transport with
        # an in-process mock IdP, so this test touches no network.
        app.state.oidc_client = make_oidc_client(settings, idp)
        async with _client_for(app) as client:
            resp = await client.get("/-/login")

    assert resp.status_code == 302
    assert resp.headers["location"].startswith(idp.issuer + "/authorize?")


async def test_ratelimit_headers_on_429_on_content_path(tmp_path: Path) -> None:
    settings = _make_settings(
        tmp_path, ratelimit_content_max=2, ratelimit_content_window_s=60
    )
    app = create_app(settings)

    async with app.router.lifespan_context(app), _client_for(app) as client:
        # Purely lexical slash redirect (spec §5, behaviour requirement 2):
        # no DB call, so it is suited to hammering the rate limit layer alone.
        for _ in range(2):
            resp = await client.get("/team-aurora/website")
            assert resp.status_code == 301

        resp = await client.get("/team-aurora/website")

    assert resp.status_code == 429
    assert "retry-after" in resp.headers
    assert int(resp.headers["retry-after"]) > 0


async def test_ratelimit_counts_content_session_per_viewer_not_per_ip(tmp_path: Path) -> None:
    settings = _make_settings(
        tmp_path, ratelimit_content_max=2, ratelimit_content_window_s=60
    )
    app = create_app(settings)

    # Both clients share the ASGI transport's IP; only the session tells them
    # apart.
    async with app.router.lifespan_context(app):
        # The lexical 301 of a preview root: no DB call either, and unlike
        # /{group}/{site} it sits inside the site, so the site-scoped content
        # session cookie comes along and can key the limit.
        path = "/team-aurora/website/_preview/pr-1"
        async with _client_for(app) as anonymous:
            for _ in range(2):
                assert (await anonymous.get(path)).status_code == 301
            assert (await anonymous.get(path)).status_code == 429

        async with _client_for(app) as watcher:
            set_content_session_cookie(watcher, app, sub="kijker-1", sites=("/team-aurora/website/",))
            for _ in range(2):
                assert (await watcher.get(path)).status_code == 301
            resp = await watcher.get(path)

    assert resp.status_code == 429


async def test_ratelimit_ignores_an_anchor_that_arrives_twice(tmp_path: Path) -> None:
    """With the anchor twice nothing tells which value is the visitor's own,
    so the request counts per client IP, not against the budget of the
    session the other value names."""
    idp = MockIdP()
    settings = _make_settings(
        tmp_path, oidc_issuer=idp.issuer, ratelimit_login_max=1, ratelimit_login_window_s=60
    )
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        app.state.oidc_client = make_oidc_client(settings, idp)
        async with _client_for(app) as other:
            other_session = set_content_session_cookie(other, app, sub="ander")
            assert (await other.get("/-/login")).status_code == 302
            assert (await other.get("/-/login")).status_code == 429

        async with _client_for(app) as visitor:
            set_content_session_cookie(visitor, app, sub="bezoeker")
            visitor.cookies.set(
                CONTENT_ANCHOR_COOKIE,
                sign(settings.session_secret, other_session.id),
                domain="toon.example",
                path="/",
            )
            resp = await visitor.get("/-/login")

    assert resp.status_code == 302
    assert resp.headers["location"].startswith(idp.issuer + "/authorize?")


async def test_trustedhost_middleware_refused_on_wrong_host(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, base_url="https://beheer.toon.example")
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="https://kwaadaardig.example", follow_redirects=False
        ) as client:
            resp = await client.get("/robots.txt")

    assert resp.status_code == 400


async def test_trustedhost_middleware_allows_both_own_hosts(tmp_path: Path) -> None:
    # Two origins share this one app (spec §4a), so both are on the allowlist.
    settings = _make_settings(tmp_path, base_url="https://beheer.toon.example")
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        async with _client_for(app) as content:
            on_content = await content.get("/robots.txt")
        async with _client_for(app, base="https://beheer.toon.example") as admin:
            on_admin = await admin.get("/robots.txt")

    assert on_content.status_code == 200
    assert on_admin.status_code == 200


async def test_api_version_header_middleware_passes_a_non_http_scope_through() -> None:
    """A websocket (or lifespan) scope carries no response to stamp the
    header onto; the middleware must step aside rather than wrap `send`."""
    calls: list[dict] = []

    async def inner(scope, receive, send) -> None:
        calls.append(scope)

    middleware = ApiVersionHeaderMiddleware(inner)
    scope = {"type": "websocket", "path": "/ws"}

    async def receive() -> None:
        raise AssertionError("receive should not be called")

    async def send(message) -> None:
        raise AssertionError("send should not be called")

    await middleware(scope, receive, send)
    assert calls == [scope]


async def test_session_recheck_middleware_skips_revalidation_on_a_non_http_scope() -> None:
    """Only an http scope carries cookies to revalidate; a websocket scope
    must reach the app untouched, without a Request built around it."""
    calls: list[dict] = []

    async def inner(scope, receive, send) -> None:
        calls.append(scope)

    middleware = SessionRecheckMiddleware(inner)
    scope = {"type": "websocket", "path": "/ws"}

    async def receive() -> None:
        raise AssertionError("receive should not be called")

    async def send(message) -> None:
        raise AssertionError("send should not be called")

    await middleware(scope, receive, send)
    assert calls == [scope]


async def test_no_trustedhost_middleware_without_base_url(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="https://willekeurige-host.example", follow_redirects=False
        ) as client:
            resp = await client.get("/robots.txt")

    assert resp.status_code == 200


# --- Site feedback: the bundle, the counters and the routes in the stack --------


def _built_widget(tmp_path: Path) -> tuple[Path, bytes]:
    spa = tmp_path / "spa"
    spa.mkdir()
    content = b"/*! Toon feedback widget. */(()=>{})();\n"
    (spa / "feedback-widget.js").write_bytes(content)
    return spa, content


async def test_the_feedback_widget_is_read_at_startup_and_served_on_the_content_host(tmp_path: Path) -> None:
    spa, content = _built_widget(tmp_path)
    settings = _make_settings(tmp_path, spa_path=spa, base_url="https://beheer.toon.example")
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        bundle = app.state.feedback_widget
        assert isinstance(bundle, WidgetBundle)
        assert bundle.content == content
        async with _client_for(app) as content_host:
            served = await content_host.get(widget_url(bundle))
            other = await content_host.get("/-/feedback/widget.0000000000000000.js")
        async with _client_for(app, "https://beheer.toon.example") as admin_host:
            on_admin = await admin_host.get(widget_url(bundle))

    assert served.status_code == 200
    assert served.content == content
    assert served.headers["content-type"] == "text/javascript; charset=utf-8"
    assert served.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert (other.status_code, other.content) == (404, NEUTRAL_404_BODY)
    assert (on_admin.status_code, on_admin.content) == (404, NEUTRAL_404_BODY)


async def test_the_feedback_editor_is_read_at_startup_and_served_on_the_content_host(tmp_path: Path) -> None:
    """Through the whole stack: the security headers add nothing on the
    content host that would keep the frame out of a page, and its policy
    goes out as the route built it."""
    spa = tmp_path / "spa"
    spa.mkdir()
    content = b"/*! Toon feedback editor. */(()=>{})();\n"
    (spa / "feedback-editor.js").write_bytes(content)
    settings = _make_settings(tmp_path, spa_path=spa, base_url="https://beheer.toon.example")
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        editor = app.state.feedback_editor
        assert isinstance(editor, FeedbackEditor)
        assert editor.script.content == content
        async with _client_for(app) as content_host:
            script = await content_host.get(script_url(editor.script))
            frame = await content_host.get(frame_url(editor))
        async with _client_for(app, "https://beheer.toon.example") as admin_host:
            on_admin = [await admin_host.get(path) for path in (script_url(editor.script), frame_url(editor))]

    assert (script.status_code, script.content) == (200, content)
    assert script.headers["content-type"] == "text/javascript; charset=utf-8"
    assert frame.status_code == 200
    assert frame.content == editor.frame
    assert sorted(frame.headers.multi_items()) == sorted(
        {
            "content-type": "text/html; charset=utf-8",
            "content-length": str(len(editor.frame)),
            "cache-control": "public, max-age=31536000, immutable",
            "x-content-type-options": "nosniff",
            "referrer-policy": "no-referrer",
            "content-security-policy": editor_csp(BASE_URL, script_url(editor.script)),
            "permissions-policy": PERMISSIONS_POLICY,
            "strict-transport-security": HSTS,
            "api-version": API_VERSION,
        }.items()
    )
    assert "x-frame-options" not in frame.headers
    assert "frame-ancestors" not in frame.headers["content-security-policy"]
    for refused in on_admin:
        assert (refused.status_code, refused.content) == (404, NEUTRAL_404_BODY)


async def test_the_place_script_is_read_at_startup(tmp_path: Path) -> None:
    spa, _ = _built_widget(tmp_path)
    (spa / "feedback-place.js").write_bytes(b"(function(){})();\n")
    app = create_app(_make_settings(tmp_path, spa_path=spa))

    async with app.router.lifespan_context(app):
        assert app.state.feedback_place == b"(function(){})();"


async def test_without_a_built_editor_toon_starts_and_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    spa, _ = _built_widget(tmp_path)
    app = create_app(_make_settings(tmp_path, spa_path=spa))

    with caplog.at_level(logging.WARNING, logger="toon.serving.feedback_editor"):
        async with app.router.lifespan_context(app):
            assert app.state.feedback_editor is None
            assert app.state.feedback_widget is not None

    assert "Feedback editor not readable" in caplog.text


async def test_the_feedback_write_counters_are_each_one_of_their_own(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))

    async with app.router.lifespan_context(app):
        counters = (app.state.feedback_author_writes, app.state.feedback_site_writes, app.state.code_attempts)
        assert all(isinstance(counter, InMemoryCounter) for counter in counters)
        assert len({id(counter) for counter in counters}) == 3


async def test_the_feedback_bodies_in_flight_start_at_nothing(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))

    async with app.router.lifespan_context(app):
        assert isinstance(app.state.feedback_bodies, BodyBudget)
        assert app.state.feedback_bodies.in_flight == 0


async def test_the_feedback_routes_answer_before_the_serving_catch_all(tmp_path: Path) -> None:
    """Every path under /-/feedback/ reaches the feedback router first: a
    preflight gets its 204 rather than the serving router's 405, and any
    other method on any other path the neutral 404 that host separation
    gives elsewhere under /-/, header for header."""
    app = create_app(_make_settings(tmp_path))

    async with app.router.lifespan_context(app), _client_for(app) as client:
        preflight = await client.options(
            "/-/feedback/v1/items", headers={"Origin": "null", "Access-Control-Request-Method": "POST"}
        )
        elsewhere = await client.get("/-/onbekend")
        misses = [
            await client.request(method, path)
            for method in ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "PROPFIND", "QUERY")
            for path in ("/-/feedback/onbekend", "/-/feedback/v1/items/x/y")
        ]
        # A method no route names, on a path one does.
        unnamed = [await client.request(method, "/-/feedback/v1/items") for method in ("TRACE", "PROPFIND", "QUERY")]
        head = await client.head("/-/feedback/show")

    assert preflight.status_code == 204
    for name, value in PREFLIGHT_HEADERS.items():
        assert preflight.headers[name] == value, name
    for miss in misses + unnamed:
        assert miss.status_code == 404
        assert miss.content == NEUTRAL_404_BODY
        assert sorted(miss.headers.multi_items()) == sorted(elsewhere.headers.multi_items())
    assert head.status_code == 404
    assert "allow" not in head.headers


async def test_the_rate_limit_answers_the_widget_api_with_its_header_set(tmp_path: Path) -> None:
    """Preflights count against the feedback class like every request. The
    429 that follows carries the widget header set, or a shielded page would
    see a network error instead."""
    app = create_app(_make_settings(tmp_path, ratelimit_feedback_max=1, ratelimit_feedback_window_s=60))

    async with app.router.lifespan_context(app), _client_for(app) as client:
        first = await client.options("/-/feedback/v1/items")
        refused = await client.post("/-/feedback/v1/items", headers={"Accept-Language": "nl"})

    assert first.status_code == 204
    assert refused.status_code == 429
    assert refused.json()["code"] == "TOO_MANY_REQUESTS"
    assert int(refused.headers["retry-after"]) > 0
    for name, value in FEEDBACK_API_HEADERS.items():
        assert refused.headers[name] == value, name
    assert refused.headers["content-language"] == "nl"


async def test_a_preflight_over_budget_is_answered_as_within_it(tmp_path: Path) -> None:
    """Fetch turns a preflight that is not 2xx into a network error: a
    preflight over budget still gets its 204 on the content host and the
    neutral 404 on the admin host, and the request after it the 429 a
    shielded page can read."""
    app = create_app(_make_settings(tmp_path, ratelimit_feedback_max=1, ratelimit_feedback_window_s=60))
    preflight_headers = {"Origin": "null", "Access-Control-Request-Method": "POST"}

    async with app.router.lifespan_context(app):
        async with _client_for(app) as client:
            first = await client.options("/-/feedback/v1/items", headers=preflight_headers)
            over = await client.options("/-/feedback/v1/items", headers=preflight_headers)
            refused = await client.post("/-/feedback/v1/items", headers={"Origin": "null"})
        async with _client_for(app, "https://beheer.toon.example") as admin_host:
            on_admin = await admin_host.options("/-/feedback/v1/items", headers=preflight_headers)

    for preflight in (first, over):
        assert preflight.status_code == 204
        for name, value in PREFLIGHT_HEADERS.items():
            assert preflight.headers[name] == value, name
    assert refused.status_code == 429
    assert 1 <= int(refused.headers["retry-after"]) <= 60
    for name, value in FEEDBACK_API_HEADERS.items():
        assert refused.headers[name] == value, name
    assert (on_admin.status_code, on_admin.content) == (404, NEUTRAL_404_BODY)


async def test_the_feedback_write_counters_forget_a_key_without_another_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lifespan cleans both counters every window, so the address of the
    last giver does not wait in memory for a write that may never come."""
    now = [1000.0]
    monkeypatch.setattr(feedback_api, "_clock", lambda: now[0])
    monkeypatch.setattr(feedback_api, "FEEDBACK_WRITES_WINDOW_S", 1)
    app = create_app(_make_settings(tmp_path))

    async with app.router.lifespan_context(app):
        authors, sites = app.state.feedback_author_writes, app.state.feedback_site_writes
        authors.add("site:een:ip:203.0.113.5", 1, now[0])
        sites.add("site:een", 1, now[0])
        ended = asyncio.Event()
        cleanup = sites.cleanup

        def watched(now_: float) -> int:
            removed = cleanup(now_)
            if now_ >= 1001.0:
                ended.set()
            return removed

        monkeypatch.setattr(sites, "cleanup", watched)
        now[0] = 1001.0
        await asyncio.wait_for(ended.wait(), 5)
        assert (len(authors), len(sites)) == (0, 0)
