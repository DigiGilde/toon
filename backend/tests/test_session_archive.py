"""Tests for the stored copy of the browser sessions (auth/session_archive.py)
and for when the store writes it (auth/sessions.py).

The archive itself and a restart of the whole app run against the real
PostgreSQL test container. What each route stores is checked right after its
answer with a recording archive, because the round at shutdown would hide a
write that was forgotten.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from helpers_oidc import (
    MockIdP,
    complete_login,
    make_app,
    make_content_test_client,
    make_oidc_client,
    make_settings,
    make_test_client,
    set_content_session_cookie,
    set_session_cookie,
)
from helpers_sessions import RecordingArchive, record_sessions
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from toon.auth import session_archive, sessions
from toon.auth.session_archive import SessionArchive, session_archive_job
from toon.auth.sessions import CONTENT_SESSION_COOKIE, MAX_SESSION_AGE, Session, SessionKind, SessionStore
from toon.constants import PATH_BACKCHANNEL_LOGOUT, PATH_CONTENT_LOGIN
from toon.db import make_session_factory
from toon.main import create_app
from toon.models.sessions import BrowserSession

SECRET = "sessie-geheim-van-minstens-32-bytes!"
OTHER_SECRET = "x" * 40
CONTENT_CALLBACK = "/-/oauth2/callback"

Factory = async_sessionmaker[AsyncSession]


@pytest_asyncio.fixture
async def factory(migrated_dsn: str) -> AsyncIterator[Factory]:
    engine = create_async_engine(migrated_dsn)
    made = make_session_factory(engine)
    async with made.begin() as db:
        await db.execute(delete(BrowserSession))
    try:
        yield made
    finally:
        async with made.begin() as db:
            await db.execute(delete(BrowserSession))
        await engine.dispose()


def a_session(**changes: object) -> Session:
    """A session with every field set, and none to its default."""
    now = datetime.now(UTC)
    values: dict[str, object] = {
        "id": "sessie-id-1",
        "sub": "gebruiker-één",
        "email": "geheim@example.nl",
        "email_verified": True,
        "acr": "urn:acr:hoog",
        "csrf_token": "csrf-geheim",
        "created_at": now - timedelta(hours=1),
        "kind": SessionKind.CONTENT,
        "name": "Zoë 'de' Vries",
        "id_token": "id-token-geheim",
        "refresh_token": "ververs-geheim",
        "sid": "sid-1",
        "checked_at": now,
        "recheck_not_before": now + timedelta(seconds=60),
        "content_sites": frozenset({"/a/b/", "/a/c/"}),
        "feedback_sites": frozenset({"site-1"}),
        "self_initiated": False,
    }
    return Session(**(values | changes))


async def stored(factory: Factory) -> list[BrowserSession]:
    async with factory() as db:
        return list(await db.scalars(select(BrowserSession)))


class TestTheArchive:
    @pytest.mark.parametrize(
        "changes",
        [
            {},
            {"kind": SessionKind.ADMIN, "self_initiated": True},
            {
                "email": None,
                "name": None,
                "id_token": None,
                "refresh_token": None,
                "sid": None,
                "checked_at": None,
                "recheck_not_before": None,
                "content_sites": frozenset(),
                "feedback_sites": frozenset(),
            },
        ],
        ids=["content", "admin", "as-bare-as-can-be"],
    )
    async def test_a_session_comes_back_as_it_was(self, factory, changes):
        session = a_session(**changes)
        await SessionArchive(factory, SECRET).save(session)
        assert await SessionArchive(factory, SECRET).load() == [session]

    async def test_a_later_save_replaces_the_row(self, factory):
        archive = SessionArchive(factory, SECRET)
        await archive.save(a_session())
        await archive.save(a_session(refresh_token="nieuw"))
        (session,) = await archive.load()
        assert session.refresh_token == "nieuw"

    async def test_a_row_shows_nothing_of_the_session(self, factory):
        session = a_session()
        await SessionArchive(factory, SECRET).save(session)
        (row,) = await stored(factory)
        assert row.created_at == session.created_at
        for secret in (session.id, session.sub, session.email, session.csrf_token, session.refresh_token):
            assert secret.encode() not in row.id_hash + row.sealed

    async def test_two_saves_of_one_session_share_no_nonce(self, factory):
        archive = SessionArchive(factory, SECRET)
        await archive.save(a_session())
        (first,) = await stored(factory)
        await archive.save(a_session())
        (second,) = await stored(factory)
        assert first.sealed[:12] != second.sealed[:12]

    async def test_another_secret_opens_nothing(self, factory, caplog):
        await SessionArchive(factory, SECRET).save(a_session())
        with caplog.at_level(logging.WARNING):
            assert await SessionArchive(factory, OTHER_SECRET).load() == []
        assert "1 stored session(s) could not be opened" in caplog.text
        assert "geheim@example.nl" not in caplog.text

    async def test_a_sealed_session_does_not_open_in_another_row(self, factory):
        archive = SessionArchive(factory, SECRET)
        await archive.save(a_session(id="een"))
        await archive.save(a_session(id="twee"))
        one, two = await stored(factory)
        async with factory.begin() as db:
            await db.execute(
                update(BrowserSession).where(BrowserSession.id_hash == one.id_hash).values(sealed=two.sealed)
            )
        assert len(await archive.load()) == 1

    @pytest.mark.parametrize("sealed", [b"", b"kort", b"x" * 200], ids=["empty", "short", "garbage"])
    async def test_a_damaged_row_does_not_stop_the_others(self, factory, sealed):
        archive = SessionArchive(factory, SECRET)
        session = a_session()
        await archive.save(session)
        async with factory.begin() as db:
            db.add(BrowserSession(id_hash=b"h" * 32, created_at=datetime.now(UTC), sealed=sealed))
        assert await archive.load() == [session]

    @pytest.mark.parametrize("fields", [{"scope"}, {"-self_initiated"}], ids=["one-more", "one-less"])
    async def test_a_session_with_other_fields_ends(self, factory, monkeypatch, fields):
        """A version with other fields wrote it. A default for a missing one
        could widen what the session may do."""
        await SessionArchive(factory, SECRET).save(a_session())
        name = fields.pop()
        known = session_archive._FIELDS
        monkeypatch.setattr(session_archive, "_FIELDS", known - {name[1:]} if name[0] == "-" else known | {name})
        assert await SessionArchive(factory, SECRET).load() == []

    async def test_delete_takes_one_row(self, factory):
        archive = SessionArchive(factory, SECRET)
        await archive.save(a_session(id="een"))
        await archive.save(a_session(id="twee"))
        await archive.delete("een")
        assert [session.id for session in await archive.load()] == ["twee"]

    async def test_delete_others_spares_the_known_and_the_new(self, factory):
        archive = SessionArchive(factory, SECRET)
        now = datetime.now(UTC)
        await archive.save(a_session(id="bekend", created_at=now - timedelta(hours=1)))
        await archive.save(a_session(id="onbekend", created_at=now - timedelta(hours=1)))
        await archive.save(a_session(id="net-ingelogd", created_at=now + timedelta(seconds=1)))
        await archive.delete_others(["bekend"], before=now)
        assert {session.id for session in await archive.load()} == {"bekend", "net-ingelogd"}

    async def test_delete_others_without_any_session_left(self, factory):
        archive = SessionArchive(factory, SECRET)
        await archive.save(a_session())
        await archive.delete_others([], before=datetime.now(UTC))
        assert await stored(factory) == []


def a_store(**changes: object) -> tuple[SessionStore, RecordingArchive, Session]:
    archive = RecordingArchive()
    store = SessionStore(archive=archive)
    values = {"sub": "s", "email": None, "email_verified": False, "acr": "acr", "refresh_token": "oud"}
    return store, archive, store.create_session(**(values | changes))


class TestTheStoreWrites:
    async def test_only_what_changed(self):
        store, archive, session = a_store()
        await store.persist(session.id)
        await store.persist(session.id)
        assert archive.rows == {session.id: session}
        assert archive.writes == 1

    async def test_a_change_during_a_write_is_written_after_it(self, monkeypatch):
        store, archive, session = a_store()
        entered, release = asyncio.Event(), asyncio.Event()
        save = archive.save

        async def slow(found: Session) -> None:
            entered.set()
            await release.wait()
            await save(found)

        monkeypatch.setattr(archive, "save", slow)
        first = asyncio.create_task(store.persist(session.id))
        await entered.wait()
        store.mark_checked(session.id, refresh_token="nieuw", at=datetime.now(UTC))
        second = asyncio.create_task(store.persist(session.id))
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(first, second)
        assert archive.rows[session.id].refresh_token == "nieuw"
        assert store._marks == {}

    async def test_a_logout_during_the_first_write_leaves_no_row(self, monkeypatch):
        store, archive, session = a_store()
        entered, release = asyncio.Event(), asyncio.Event()
        save = archive.save

        async def slow(found: Session) -> None:
            entered.set()
            await release.wait()
            await save(found)

        monkeypatch.setattr(archive, "save", slow)
        login = asyncio.create_task(store.persist(session.id))
        await entered.wait()
        store.delete_session(session.id)
        logout = asyncio.create_task(store.persist(session.id))
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(login, logout)
        assert archive.rows == {}

    async def test_a_failed_write_does_not_fail_the_request_and_is_done_again(self, caplog):
        store, archive, session = a_store()
        await store.persist(session.id)
        store.delete_session(session.id)
        archive.broken = True
        with caplog.at_level(logging.ERROR):
            await store.persist(session.id)
        assert "Storing a session failed" in caplog.text
        assert session.id in archive.rows

        archive.broken = False
        await store.reconcile()
        assert archive.rows == {}

    async def test_a_change_whose_write_failed_is_written_by_the_next_round(self):
        store, archive, session = a_store(kind=SessionKind.CONTENT)
        store.consent_feedback(session.id, "site-1")
        await store.persist(session.id)
        store.withdraw_feedback(session.id, "site-1")
        archive.broken = True
        await store.persist(session.id)
        assert archive.rows[session.id].feedback_sites == {"site-1"}

        archive.broken = False
        await store.reconcile()
        assert archive.rows[session.id].feedback_sites == frozenset()

    async def test_a_cancelled_write_is_done_by_the_next_round(self, monkeypatch):
        store, archive, session = a_store()
        entered = asyncio.Event()
        with monkeypatch.context() as patch:

            async def hang(_session: Session) -> None:
                entered.set()
                await asyncio.Event().wait()

            patch.setattr(archive, "save", hang)
            writing = asyncio.create_task(store.persist(session.id))
            await entered.wait()
            writing.cancel()
            with pytest.raises(asyncio.CancelledError):
                await writing
        assert archive.rows == {}
        await store.reconcile()
        assert archive.rows == {session.id: session}

    async def test_a_database_that_hangs_does_not_hold_up_the_request(self, monkeypatch):
        monkeypatch.setattr(sessions, "_WRITE_TIMEOUT_S", 0.01)
        store, archive, session = a_store()

        async def hang(_session: Session) -> None:
            await asyncio.Event().wait()

        monkeypatch.setattr(archive, "save", hang)
        async with asyncio.timeout(5):
            await store.persist(session.id)
        assert session.id in store._marks

    async def test_a_round_stops_at_the_first_write_that_fails(self):
        store, archive, _ = a_store()
        store.create_session(sub="t", email=None, email_verified=False, acr="acr")
        archive.broken = True
        await store.reconcile()
        assert archive.writes == 1

    async def test_a_round_drops_the_row_of_an_expired_session(self):
        store, archive, session = a_store()
        await store.persist(session.id)
        expired = dataclasses.replace(session, created_at=datetime.now(UTC) - MAX_SESSION_AGE - timedelta(seconds=1))
        store._sessions[session.id] = archive.rows[session.id] = expired
        await store.reconcile()
        assert archive.rows == {}

    async def test_ending_a_session_that_is_not_there_writes_nothing(self):
        store, archive, session = a_store()
        await store.persist(session.id)
        store.delete_session("onbekend")
        await store.persist("onbekend")
        assert archive.writes == 1

    async def test_a_postponed_check_is_not_stored(self):
        store, archive, session = a_store()
        await store.persist(session.id)
        store.defer_check(session.id, until=datetime.now(UTC))
        await store.persist(session.id)
        assert archive.writes == 1

    async def test_without_an_archive_nothing_is_kept_track_of(self):
        store = SessionStore()
        session = store.create_session(sub="s", email=None, email_verified=False, acr="acr")
        await store.persist(session.id)
        await store.reconcile()
        await store.restore()
        assert store._marks == {}
        assert store.get_session(session.id) == session


class TestRestoring:
    async def test_a_session_comes_back_due_for_a_check(self):
        archive = RecordingArchive()
        session = a_session()
        archive.rows[session.id] = session
        store = SessionStore(archive=archive)
        await store.restore()
        found = store.get_session(session.id)
        assert datetime.now(UTC) - found.last_confirmed_at > MAX_SESSION_AGE
        assert found == dataclasses.replace(session, checked_at=found.checked_at, recheck_not_before=None)

    async def test_an_expired_session_does_not_come_back(self):
        archive = RecordingArchive()
        session = a_session(created_at=datetime.now(UTC) - MAX_SESSION_AGE - timedelta(seconds=1))
        archive.rows[session.id] = session
        store = SessionStore(archive=archive)
        await store.restore()
        assert store._sessions == {}


    @pytest.mark.parametrize(
        ("rechecks", "refresh_token"), [(False, "ververs"), (True, None)], ids=["checks-off", "no-refresh-token"]
    )
    async def test_a_session_that_cannot_be_checked_does_not_come_back(self, rechecks, refresh_token):
        archive = RecordingArchive()
        session = a_session(refresh_token=refresh_token)
        archive.rows[session.id] = session
        store = SessionStore(archive=archive, rechecks=rechecks)
        await store.restore()
        assert store._sessions == {}
        await store.reconcile()
        assert archive.rows == {}


class TestTheJob:
    async def test_sessions_that_could_not_be_read_are_gone_right_after_the_start(self):
        archive = RecordingArchive()
        old = a_session()
        archive.rows[old.id] = old
        archive.broken = True
        async with session_archive_job(SessionStore(archive=archive)):
            archive.broken = False
            await asyncio.sleep(0)
            assert archive.rows == {}

    async def test_sessions_that_could_not_be_read_do_not_come_back_later(self, caplog):
        archive = RecordingArchive()
        old = a_session()
        archive.rows[old.id] = old
        archive.broken = True
        store = SessionStore(archive=archive)
        with caplog.at_level(logging.ERROR):
            async with session_archive_job(store):
                archive.broken = False
        assert "everyone has to sign in again" in caplog.text
        assert store._sessions == archive.rows == {}

    async def test_it_goes_on_after_a_round_that_failed(self, monkeypatch, caplog):
        monkeypatch.setattr(session_archive, "RECONCILE_INTERVAL_S", 0)
        archive = RecordingArchive()
        failed, worked = asyncio.Event(), asyncio.Event()
        rounds = 0

        async def delete_others(*_args: object, **_kwargs: object) -> None:
            nonlocal rounds
            rounds += 1
            if rounds == 1:
                failed.set()
                raise ConnectionError("the database is away")
            worked.set()

        monkeypatch.setattr(archive, "delete_others", delete_others)
        with caplog.at_level(logging.ERROR):
            async with session_archive_job(SessionStore(archive=archive)) as task, asyncio.timeout(5):
                await failed.wait()
                await worked.wait()
                assert not task.done()
        assert "Bringing the stored sessions in line failed" in caplog.text
        assert task.done()

    async def test_the_last_round_writes_what_was_left(self):
        archive = RecordingArchive()
        store = SessionStore(archive=archive)
        async with session_archive_job(store):
            session = store.create_session(sub="s", email=None, email_verified=False, acr="acr")
        assert archive.rows == {session.id: session}

    async def test_a_database_that_hangs_does_not_hold_up_the_shutdown(self, monkeypatch):
        monkeypatch.setattr(session_archive, "_EDGE_TIMEOUT_S", 0.01)
        store, archive, _ = a_store()

        async def hang(*_args: object, **_kwargs: object) -> None:
            await asyncio.Event().wait()

        monkeypatch.setattr(archive, "save", hang)
        async with asyncio.timeout(5):
            async with session_archive_job(store):
                pass


def _recorded(**overrides: object) -> tuple[MockIdP, FastAPI, RecordingArchive]:
    idp = MockIdP()
    app = make_app(make_settings(idp, **overrides), idp)
    return idp, app, record_sessions(app.state.session_store)


def _in_step(app: FastAPI, archive: RecordingArchive) -> bool:
    return archive.rows == app.state.session_store._sessions


class TestWhatEachRouteStores:
    async def test_a_login_and_the_session_it_replaces(self):
        idp, app, archive = _recorded()
        async with make_test_client(app) as client:
            await complete_login(client, idp)
            (first,) = archive.rows
            await complete_login(client, idp)
        assert len(archive.rows) == 1
        assert first not in archive.rows
        assert _in_step(app, archive)

    async def test_the_next_site_of_a_content_session(self):
        _, app, archive = _recorded()
        async with make_content_test_client(app) as client:
            session = set_content_session_cookie(client, app)
            await client.get(
                PATH_CONTENT_LOGIN, params={"returnTo": "/fin/rapport/"}, headers={"Sec-Fetch-Dest": "document"}
            )
        assert archive.rows[session.id].content_sites == {"/fin/rapport/"}

    async def test_logging_out_of_the_admin(self):
        _, app, archive = _recorded(base_url="https://toon.example")
        async with make_test_client(app) as client:
            set_session_cookie(client, app)
            await app.state.session_store.reconcile()
            assert len(archive.rows) == 1
            await client.post("/-/logout", headers={"Origin": "https://toon.example"})
        assert archive.rows == {}

    async def test_logging_out_of_the_content(self):
        _, app, archive = _recorded()
        async with make_content_test_client(app) as client:
            set_content_session_cookie(client, app)
            await app.state.session_store.reconcile()
            assert len(archive.rows) == 1
            await client.get("/-/logout")
        assert archive.rows == {}

    async def test_a_logout_at_the_idp(self):
        idp, app, archive = _recorded()
        async with make_test_client(app) as client:
            session = set_session_cookie(client, app, sid="sid-1")
            await app.state.session_store.reconcile()
            assert session.id in archive.rows
            token = idp.make_logout_token(sid="sid-1")
            response = await client.post(PATH_BACKCHANNEL_LOGOUT, data={"logout_token": token})
        assert response.status_code == 200
        assert archive.rows == {}

    async def test_a_logout_ends_every_session_before_it_waits(self, monkeypatch):
        idp, app, archive = _recorded()
        store = app.state.session_store
        left: list[int] = []
        delete_row = archive.delete

        async def watched(session_id: str) -> None:
            left.append(len(store._sessions))
            await delete_row(session_id)

        monkeypatch.setattr(archive, "delete", watched)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sid="sid-1")
            set_session_cookie(client, app, sid="sid-1")
            await client.post(PATH_BACKCHANNEL_LOGOUT, data={"logout_token": idp.make_logout_token(sid="sid-1")})
        assert left == [0, 0]

    @pytest.mark.parametrize("rp_logout", [False, True])
    async def test_the_id_token_only_where_the_logout_needs_it(self, rp_logout):
        idp, app, archive = _recorded(oidc_rp_logout=rp_logout)
        async with make_test_client(app) as client:
            await complete_login(client, idp)
        (session,) = archive.rows.values()
        assert (session.id_token is not None) is rp_logout

    @pytest.mark.parametrize("refused", [False, True], ids=["confirmed", "ended"])
    async def test_a_check_at_the_idp(self, refused):
        idp, app, archive = _recorded(idp_recheck_seconds=900)
        idp.next_refresh_token = "ververstoken-2"
        idp.refresh_error = "invalid_grant" if refused else None
        idp.refresh_status = 400 if refused else 200
        store = app.state.session_store
        async with make_test_client(app) as client:
            session = set_session_cookie(client, app, refresh_token="ververstoken-1")
            await store.reconcile()
            an_hour_ago = datetime.now(UTC) - timedelta(hours=1)
            store._sessions[session.id] = dataclasses.replace(session, checked_at=an_hour_ago)
            await client.get("/-/logout")
        if refused:
            assert archive.rows == {}
        else:
            assert archive.rows[session.id].refresh_token == "ververstoken-2"


@asynccontextmanager
async def _running(dsn: str, content_root: Path, idp: MockIdP, **overrides: object) -> AsyncIterator[FastAPI]:
    """The whole app from start to stop, as a rollout does it."""
    settings = make_settings(idp, db_url=dsn, content_root=content_root, base_url="https://toon.example", **overrides)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        app.state.oidc_client = make_oidc_client(settings, idp)
        yield app


async def _signed_in(app: FastAPI, cookies: dict[str, str]) -> bool:
    async with make_test_client(app) as client:
        client.cookies.update(cookies)
        return (await client.get("/-/api/v1/me")).status_code == 200


class TestARestart:
    """Two runs of the app on one database, with the cookies of the first."""

    @pytest.fixture(autouse=True)
    def _empty(self, factory: Factory) -> None: ...

    async def _login(self, app: FastAPI, idp: MockIdP) -> dict[str, str]:
        async with make_test_client(app) as client:
            await complete_login(client, idp)
            cookies = dict(client.cookies)
        assert await _signed_in(app, cookies)
        return cookies

    async def test_keeps_a_member_signed_in_after_a_check_at_the_idp(self, migrated_dsn, tmp_path):
        idp = MockIdP()
        async with _running(migrated_dsn, tmp_path, idp) as app:
            cookies = await self._login(app, idp)
        assert idp.refresh_requests == []
        async with _running(migrated_dsn, tmp_path, idp) as app:
            assert await _signed_in(app, cookies)
            assert await _signed_in(app, cookies)
        assert len(idp.refresh_requests) == 1

    async def test_keeps_a_visitor_signed_in(self, migrated_dsn, tmp_path):
        idp = MockIdP()
        async with _running(migrated_dsn, tmp_path, idp) as app, make_content_test_client(app) as client:
            await complete_login(
                client, idp, path_login=PATH_CONTENT_LOGIN, path_callback=CONTENT_CALLBACK, return_to="/fin/rapport/"
            )
            assert client.cookies.get(CONTENT_SESSION_COOKIE)
            (session,) = app.state.session_store._sessions.values()
        async with _running(migrated_dsn, tmp_path, idp) as app:
            found = app.state.session_store.get_session(session.id)
            assert found.kind is SessionKind.CONTENT
            assert found.content_sites == {"/fin/rapport/"}

    async def test_does_not_bring_back_who_signed_out(self, migrated_dsn, tmp_path, factory):
        idp = MockIdP()
        async with _running(migrated_dsn, tmp_path, idp) as app:
            cookies = await self._login(app, idp)
            assert len(await stored(factory)) == 1
            async with make_test_client(app) as client:
                client.cookies.update(cookies)
                await client.post("/-/logout", headers={"Origin": "https://toon.example"})
            assert await stored(factory) == []
        async with _running(migrated_dsn, tmp_path, idp) as app:
            assert not await _signed_in(app, cookies)

    async def test_ends_a_session_the_idp_ended_while_toon_was_down(self, migrated_dsn, tmp_path):
        idp = MockIdP()
        async with _running(migrated_dsn, tmp_path, idp) as app:
            cookies = await self._login(app, idp)
        idp.refresh_error, idp.refresh_status = "invalid_grant", 400
        async with _running(migrated_dsn, tmp_path, idp) as app:
            assert not await _signed_in(app, cookies)

    async def test_ends_every_session_when_checks_are_off(self, migrated_dsn, tmp_path):
        idp = MockIdP()
        async with _running(migrated_dsn, tmp_path, idp, idp_recheck_seconds=0) as app:
            cookies = await self._login(app, idp)
        async with _running(migrated_dsn, tmp_path, idp, idp_recheck_seconds=0) as app:
            assert not await _signed_in(app, cookies)

    async def test_with_another_secret_signs_everyone_out_for_good(self, migrated_dsn, tmp_path, factory):
        idp = MockIdP()
        async with _running(migrated_dsn, tmp_path, idp) as app:
            cookies = await self._login(app, idp)
        async with _running(migrated_dsn, tmp_path, idp, session_secret=OTHER_SECRET) as app:
            assert not await _signed_in(app, cookies)
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(BrowserSession)) == 0
        async with _running(migrated_dsn, tmp_path, idp) as app:
            assert not await _signed_in(app, cookies)
