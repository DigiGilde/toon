"""Tests for auth/members.py: member upsert only on a /admin visit, active from
the first login, deactivation, reactivation and bootstrap promotion. Runs
against the testcontainers PostgreSQL from conftest.py; the mock IdP comes
from helpers_oidc."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import Depends
from helpers_oidc import (
    OMIT,
    MockIdP,
    complete_login,
    make_app,
    make_content_test_client,
    make_settings,
    make_test_client,
    set_session_cookie,
)
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from toon.api.errors import register_error_handlers
from toon.auth.members import (
    PREVIEW_GROUP,
    REASON_DEACTIVATED,
    get_or_create_member,
    require_active_member,
)
from toon.auth.sessions import SessionStore
from toon.constants import AccessBase, Role
from toon.db import make_session_factory
from toon.models.identity import Group, GroupMember, Member, MemberStatus, PlatformRole
from toon.platform import pages

BOOTSTRAP_SUB = "bootstrap-beheerder-sub"


@pytest.fixture
def idp() -> MockIdP:
    return MockIdP()


@pytest_asyncio.fixture
async def db_environment(migrated_dsn: str):
    engine = create_async_engine(migrated_dsn, poolclass=NullPool)
    factory = make_session_factory(engine)
    try:
        yield engine, factory
    finally:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM groups"))
            await connection.execute(text("DELETE FROM group_members"))
            await connection.execute(text("DELETE FROM members"))
        await engine.dispose()


def _make_admin_app(idp: MockIdP, factory, **settings_overrides):
    app = make_app(make_settings(idp, **settings_overrides), idp)
    app.state.session_factory = factory
    # require_active_member refuses with an ApiError, which only becomes a 403
    # once the handlers are registered; main.py does that for the real app.
    register_error_handlers(app)

    @app.get("/admin")
    async def admin_start(member: Annotated[Member, Depends(require_active_member)]):
        return {"member_id": str(member.id), "status": member.status.value, "role": member.platform_role.value}

    return app


async def _members(factory) -> list[Member]:
    async with factory() as db:
        return list((await db.execute(select(Member))).scalars())


async def _member(factory, sub: str, email: str, platform_role: PlatformRole = PlatformRole.MEMBER) -> Member:
    async with factory() as db:
        member = Member(sso_subject=sub, email=email, platform_role=platform_role, status=MemberStatus.ACTIVE)
        db.add(member)
        await db.commit()
        return member


class TestLoginCreatesNoMember:
    async def test_full_login_flow_does_not_touch_the_members_table(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            response = await complete_login(client, idp)
            assert response.status_code == 303
        assert await _members(factory) == []

    async def test_first_admin_visit_creates_an_active_member(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            await complete_login(client, idp)
            assert await _members(factory) == []

            response = await client.get("/admin")
            assert response.status_code == 200

        members = await _members(factory)
        assert len(members) == 1
        assert members[0].sso_subject == "gebruiker-1"
        assert members[0].status.value == "active"
        assert members[0].platform_role.value == "member"
        assert members[0].email == "gebruiker@example.nl"


class TestRequireActiveMember:
    async def test_without_session_401_and_no_member(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            response = await client.get("/admin")
            assert response.status_code == 401
        assert await _members(factory) == []

    async def test_repeated_visit_creates_no_duplicate(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app)
            assert (await client.get("/admin")).status_code == 200
            assert (await client.get("/admin")).status_code == 200
        assert len(await _members(factory)) == 1

    async def test_reactivated_member_gets_access_back(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app)
            assert (await client.get("/admin")).status_code == 200

            async with factory() as db:
                await db.execute(
                    text("UPDATE members SET status = 'deactivated' WHERE sso_subject = 'gebruiker-1'")
                )
                await db.commit()
            assert (await client.get("/admin")).status_code == 403

            async with factory() as db:
                await db.execute(text("UPDATE members SET status = 'active' WHERE sso_subject = 'gebruiker-1'"))
                await db.commit()

            response = await client.get("/admin")
            assert response.status_code == 200
            assert response.json()["status"] == "active"

    async def test_deactivated_member_403_with_own_message(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app)
            await client.get("/admin")

            async with factory() as db:
                await db.execute(
                    text("UPDATE members SET status = 'deactivated' WHERE sso_subject = 'gebruiker-1'")
                )
                await db.commit()

            response = await client.get("/admin")
            assert response.status_code == 403
            assert response.json()["code"] == REASON_DEACTIVATED

    async def test_email_is_stored_lowercase(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, email="Gebruiker@Example.NL")
            await client.get("/admin")
        members = await _members(factory)
        assert members[0].email == "gebruiker@example.nl"


    async def test_an_unverified_email_is_not_stored(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, email="alice@example.nl", email_verified=False)
            assert (await client.get("/admin")).status_code == 200
        members = await _members(factory)
        assert members[0].email == ""

    async def test_a_visit_leaves_the_stored_email_alone(self, idp, db_environment):
        """The email follows a login, not a request: with two sessions open the
        one from before the address changed would put the old one back."""
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, email="gebruiker@example.nl", email_verified=True)
            await client.get("/admin")
            set_session_cookie(client, app, email="ander@example.nl", email_verified=True)
            await client.get("/admin")
        members = await _members(factory)
        assert [member.email for member in members] == ["gebruiker@example.nl"]


async def _login(app, idp: MockIdP, make_client=make_test_client, **claims) -> None:
    idp.token_claim_overrides = claims
    async with make_client(app) as client:
        assert (await complete_login(client, idp)).status_code == 303


class TestTheEmailFollowsTheLogin:
    """`members.email` is what the IdP last vouched for, for the same sub."""

    @pytest.mark.parametrize("make_client", [make_test_client, make_content_test_client])
    async def test_a_login_on_either_host_takes_over_the_verified_address(self, idp, db_environment, make_client):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        await _member(factory, "gebruiker-1", "oud@example.nl")

        await _login(app, idp, make_client, email="Nieuw@Example.NL")

        members = await _members(factory)
        assert [member.email for member in members] == ["nieuw@example.nl"]

    async def test_a_verified_address_fills_an_empty_one(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        await _member(factory, "gebruiker-1", "")

        await _login(app, idp, email="nieuw@example.nl")

        members = await _members(factory)
        assert members[0].email == "nieuw@example.nl"

    @pytest.mark.parametrize(
        "claims",
        [
            {"email": OMIT, "email_verified": OMIT},
            {"email": OMIT, "email_verified": True},
            {"email": "", "email_verified": True},
            {"email": "Oud@Example.NL", "email_verified": False},
            {"email": "oud@example.nl", "email_verified": OMIT},
        ],
    )
    async def test_a_login_that_names_no_other_address_keeps_the_stored_one(self, idp, db_environment, claims):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        await _member(factory, "gebruiker-1", "oud@example.nl")

        await _login(app, idp, **claims)

        members = await _members(factory)
        assert members[0].email == "oud@example.nl"

    @pytest.mark.parametrize("verified", [False, OMIT, "true"])
    async def test_another_unverified_address_clears_the_stored_one(self, idp, db_environment, verified):
        """The old address is no longer this person's, and nobody vouched for
        the new one."""
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        await _member(factory, "gebruiker-1", "oud@example.nl")

        await _login(app, idp, email="nieuw@example.nl", email_verified=verified)

        members = await _members(factory)
        assert members[0].email == ""

    async def test_a_login_changes_only_its_own_member(self, idp, db_environment):
        """An address that already stands on another member: the login finds its
        member by sub, so the other one keeps its address and its role, and
        this one gains no role."""
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        other = await _member(factory, "ander-sub", "gedeeld@example.nl", platform_role=PlatformRole.ADMIN)
        own = await _member(factory, "gebruiker-1", "oud@example.nl")

        await _login(app, idp, email="gedeeld@example.nl")

        members = {member.id: member for member in await _members(factory)}
        assert members.keys() == {other.id, own.id}
        assert {member.email for member in members.values()} == {"gedeeld@example.nl"}
        assert members[other.id].platform_role is PlatformRole.ADMIN
        assert members[own.id].platform_role is PlatformRole.MEMBER

    async def test_the_roles_stay_with_the_member_when_the_address_changes(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        await _demo_group(factory)
        member = await _member(factory, "gebruiker-1", "oud@example.nl")
        async with factory() as db:
            group_id = await db.scalar(select(Group.id).where(Group.slug == PREVIEW_GROUP))
            db.add(GroupMember(group_id=group_id, member_id=member.id, role=Role.EDITOR))
            await db.commit()

        await _login(app, idp, email="nieuw@example.nl")

        assert await _memberships(factory) == [("gebruiker-1", PREVIEW_GROUP, Role.EDITOR)]


_LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)


async def _set_last_login(factory, sub: str, moment: datetime | None) -> None:
    async with factory() as db:
        await db.execute(
            text("UPDATE members SET last_login_at = :moment WHERE sso_subject = :sub"),
            {"moment": moment, "sub": sub},
        )
        await db.commit()


class TestLastLogin:
    """`last_login_at` is the moment of signing in, not of the last request."""

    async def test_a_new_member_takes_the_moment_of_its_login(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            session = set_session_cookie(client, app)
            assert (await client.get("/admin")).status_code == 200
        members = await _members(factory)
        assert members[0].last_login_at == session.created_at

    async def test_an_admin_request_leaves_it_alone(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app)
            assert (await client.get("/admin")).status_code == 200
            await _set_last_login(factory, "gebruiker-1", _LONG_AGO)
            assert (await client.get("/admin")).status_code == 200
        members = await _members(factory)
        assert members[0].last_login_at == _LONG_AGO

    async def test_an_unchanged_member_costs_no_write(self, idp, db_environment):
        _, factory = db_environment
        store = SessionStore()
        session = store.create_session(sub="stil", email="s@example.nl", email_verified=True, acr="urn:acr:hoog")
        async with factory() as db:
            await get_or_create_member(db, session, "")

        async with factory() as db:
            db.commit = AsyncMock()
            member = await get_or_create_member(db, session, "")
            db.commit.assert_not_awaited()
        assert member.sso_subject == "stil"

    async def test_an_admin_login_stamps_an_existing_member(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app)
            assert (await client.get("/admin")).status_code == 200
            await _set_last_login(factory, "gebruiker-1", _LONG_AGO)

            before = datetime.now(UTC)
            assert (await complete_login(client, idp)).status_code == 303
        members = await _members(factory)
        assert len(members) == 1
        assert members[0].last_login_at >= before

    async def test_a_content_login_does_not_count_as_an_admin_login(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app)
            assert (await client.get("/admin")).status_code == 200
        await _set_last_login(factory, "gebruiker-1", _LONG_AGO)

        async with make_content_test_client(app) as client:
            assert (await complete_login(client, idp)).status_code == 303
        members = await _members(factory)
        assert members[0].last_login_at == _LONG_AGO

    async def test_a_failing_update_does_not_block_the_login(self, idp, db_environment, monkeypatch):
        _, factory = db_environment
        app = _make_admin_app(idp, factory)
        stamp = AsyncMock(side_effect=RuntimeError("database gone"))
        monkeypatch.setattr(pages, "record_login", stamp)
        async with make_test_client(app) as client:
            response = await complete_login(client, idp)
        assert response.status_code == 303
        stamp.assert_awaited_once()
        assert await _members(factory) == []


class TestBootstrap:
    async def test_bootstrap_sub_becomes_direct_admin_and_active(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory, bootstrap_admin_sub=BOOTSTRAP_SUB)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub=BOOTSTRAP_SUB)
            response = await client.get("/admin")
            assert response.status_code == 200
            assert response.json() == {
                "member_id": response.json()["member_id"],
                "status": "active",
                "role": "admin",
            }

    async def test_existing_member_with_bootstrap_sub_becomes_promoted(self, idp, db_environment):
        _, factory = db_environment
        # First without bootstrap: the member is created as an ordinary member.
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub=BOOTSTRAP_SUB)
            assert (await client.get("/admin")).status_code == 200

        # Then with bootstrap configured: the existing record is promoted.
        app_met_bootstrap = _make_admin_app(idp, factory, bootstrap_admin_sub=BOOTSTRAP_SUB)
        async with make_test_client(app_met_bootstrap) as client:
            set_session_cookie(client, app_met_bootstrap, sub=BOOTSTRAP_SUB)
            response = await client.get("/admin")
            assert response.status_code == 200
            assert response.json()["role"] == "admin"
            assert response.json()["status"] == "active"

        members = await _members(factory)
        assert len(members) == 1

    async def test_other_sub_does_not_become_promoted(self, idp, db_environment):
        _, factory = db_environment
        app = _make_admin_app(idp, factory, bootstrap_admin_sub=BOOTSTRAP_SUB)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub="gewoon-lid-sub")
            response = await client.get("/admin")
            assert response.status_code == 200
        members = await _members(factory)
        assert members[0].platform_role.value == "member"
        assert members[0].status.value == "active"


class TestConcurrentFirstVisit:
    async def test_concurrent_insert_falls_back_to_the_existing_row(self, idp, db_environment):
        """Two concurrent first visits: the unique constraint on sso_subject
        wins one of them; the loser adopts the record the winner created,
        instead of raising or creating a duplicate."""
        _, factory = db_environment
        store = SessionStore()
        session = store.create_session(
            sub="race-sub", email="race@example.nl", email_verified=True, acr="urn:acr:hoog"
        )

        async with factory() as db:
            async def racing_commit() -> None:
                # Simulates a second, concurrent request whose insert commits
                # first: our own db.commit() below fails on the unique
                # constraint instead.
                async with factory() as other:
                    other.add(
                        Member(
                            sso_subject="race-sub",
                            email="",
                            platform_role=PlatformRole.MEMBER,
                            status=MemberStatus.ACTIVE,
                        )
                    )
                    await other.commit()
                raise IntegrityError("insert", {}, Exception("duplicate key value violates unique constraint"))

            db.commit = AsyncMock(side_effect=racing_commit)
            member = await get_or_create_member(db, session, "")

        assert member.sso_subject == "race-sub"
        members = await _members(factory)
        assert len(members) == 1


class TestTheDisplayName:
    """The `name` claim, the one field the IdP fills and nothing else writes."""

    async def test_the_name_from_the_claim_lands_on_a_new_member(self, idp, db_environment):
        _, factory = db_environment
        store = SessionStore()
        session = store.create_session(
            sub="naam-sub",
            email="naam@example.nl",
            email_verified=True,
            acr="urn:acr:hoog",
            name="Stéphanie Anne-marie de Vries",
        )

        async with factory() as db:
            member = await get_or_create_member(db, session, "")

        assert member.name == "Stéphanie Anne-marie de Vries"

    async def test_a_changed_name_follows_on_the_next_visit(self, idp, db_environment):
        """The name follows the IdP: nothing else writes it, so a correction has
        to show."""
        _, factory = db_environment
        store = SessionStore()
        first = store.create_session(
            sub="hernoemd", email="h@example.nl", email_verified=True, acr="urn:acr:hoog", name="R. Bos"
        )
        async with factory() as db:
            await get_or_create_member(db, first, "")

        later = store.create_session(
            sub="hernoemd", email="h@example.nl", email_verified=True, acr="urn:acr:hoog", name="Robbert Bos"
        )
        async with factory() as db:
            member = await get_or_create_member(db, later, "")

        assert member.name == "Robbert Bos"

    async def test_a_login_without_the_claim_leaves_the_name_alone(self, idp, db_environment):
        """An IdP that stops sending the claim must not erase what it told us
        before: an empty name would read as "Onbekend" in the interface."""
        _, factory = db_environment
        store = SessionStore()
        named = store.create_session(
            sub="stil", email="s@example.nl", email_verified=True, acr="urn:acr:hoog", name="Wim Wever"
        )
        async with factory() as db:
            await get_or_create_member(db, named, "")

        silent = store.create_session(
            sub="stil", email="s@example.nl", email_verified=True, acr="urn:acr:hoog"
        )
        async with factory() as db:
            member = await get_or_create_member(db, silent, "")

        assert member.name == "Wim Wever"

    async def test_the_claim_travels_the_whole_login_into_the_record(self, idp, db_environment):
        """The mapping in platform/pages.py, not just the member upsert: the
        claim has to survive the token exchange and the session to reach the
        row the interface reads."""
        _, factory = db_environment
        idp.token_claim_overrides = {"name": "Robbert Bos"}
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            await complete_login(client, idp)
            assert (await client.get("/admin")).status_code == 200

        members = await _members(factory)
        assert members[0].name == "Robbert Bos"

    async def test_a_structured_name_is_refused(self, idp, db_environment):
        """An IdP that sends an object where OIDC says string would otherwise
        put that object where the interface prints a person."""
        _, factory = db_environment
        idp.token_claim_overrides = {"name": {"given": "Robbert", "family": "Bos"}}
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            await complete_login(client, idp)
            assert (await client.get("/admin")).status_code == 200

        members = await _members(factory)
        assert members[0].name is None


DEMO_ADMIN_SUB = "demo-beheerder-sub"


async def _demo_group(factory) -> Group:
    """The demo group as the seed leaves it: a group always keeps an admin
    (the ck_groups_keep_one_admin trigger)."""
    async with factory() as db:
        group = Group(slug=PREVIEW_GROUP, name="Rijksoverheid", default_access_base=AccessBase.PUBLIC)
        admin = Member(
            sso_subject=DEMO_ADMIN_SUB, email="", platform_role=PlatformRole.MEMBER, status=MemberStatus.ACTIVE
        )
        db.add_all([group, admin])
        await db.flush()
        db.add(GroupMember(group_id=group.id, member_id=admin.id, role=Role.ADMIN))
        await db.commit()
        return group


async def _memberships(factory) -> list[tuple[str, str, Role]]:
    """Every group membership but the demo admin's."""
    async with factory() as db:
        rows = await db.execute(
            select(Member.sso_subject, Group.slug, GroupMember.role)
            .join(GroupMember, GroupMember.member_id == Member.id)
            .join(Group, Group.id == GroupMember.group_id)
            .where(Member.sso_subject != DEMO_ADMIN_SUB)
        )
        return [tuple(row) for row in rows]


async def _subs(factory) -> list[str]:
    return sorted(member.sso_subject for member in await _members(factory) if member.sso_subject != DEMO_ADMIN_SUB)


def _make_preview_app(idp: MockIdP, factory, **settings_overrides):
    app = _make_admin_app(idp, factory, **settings_overrides)
    app.state.settings = app.state.settings.model_copy(update={"environment": "preview"})
    return app


class TestPreviewEditorRole:
    """In a preview, whoever signs in for the first time becomes an editor of
    the demo group, so a colleague can try the change without anyone adding
    them first."""

    async def test_first_sign_in_to_a_preview_makes_an_editor_of_the_demo_group(self, idp, db_environment):
        _, factory = db_environment
        await _demo_group(factory)
        app = _make_preview_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub="collega-sub")
            response = await client.get("/admin")
            assert response.status_code == 200
            assert response.json()["role"] == "member"
        assert await _memberships(factory) == [("collega-sub", PREVIEW_GROUP, Role.EDITOR)]

    async def test_second_sign_in_adds_no_second_membership(self, idp, db_environment):
        _, factory = db_environment
        await _demo_group(factory)
        app = _make_preview_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub="collega-sub")
            assert (await client.get("/admin")).status_code == 200
            assert (await client.get("/admin")).status_code == 200
        assert await _memberships(factory) == [("collega-sub", PREVIEW_GROUP, Role.EDITOR)]

    async def test_an_existing_member_gets_no_membership(self, idp, db_environment):
        """A seeded member already has the roles the seed gave it: signing in
        to the preview adds nothing on top."""
        _, factory = db_environment
        await _demo_group(factory)
        async with factory() as db:
            db.add(
                Member(
                    sso_subject="gezaaid-sub",
                    email="",
                    platform_role=PlatformRole.MEMBER,
                    status=MemberStatus.ACTIVE,
                )
            )
            await db.commit()
        app = _make_preview_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub="gezaaid-sub")
            assert (await client.get("/admin")).status_code == 200
        assert await _memberships(factory) == []

    async def test_a_removed_editor_is_not_added_back_on_the_next_visit(self, idp, db_environment):
        _, factory = db_environment
        await _demo_group(factory)
        app = _make_preview_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub="collega-sub")
            assert (await client.get("/admin")).status_code == 200
            async with factory() as db:
                await db.execute(text("DELETE FROM group_members WHERE role = 'editor'"))
                await db.commit()
            assert (await client.get("/admin")).status_code == 200
        assert await _memberships(factory) == []

    async def test_a_preview_without_the_demo_group_still_creates_the_member(self, idp, db_environment):
        _, factory = db_environment
        app = _make_preview_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub="collega-sub")
            assert (await client.get("/admin")).status_code == 200
        assert await _subs(factory) == ["collega-sub"]
        assert await _memberships(factory) == []

    async def test_outside_a_preview_no_membership_is_added(self, idp, db_environment):
        _, factory = db_environment
        await _demo_group(factory)
        app = _make_admin_app(idp, factory)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub="collega-sub")
            assert (await client.get("/admin")).status_code == 200
        assert await _subs(factory) == ["collega-sub"]
        assert await _memberships(factory) == []

    async def test_the_bootstrap_admin_is_an_editor_too(self, idp, db_environment):
        _, factory = db_environment
        await _demo_group(factory)
        app = _make_preview_app(idp, factory, bootstrap_admin_sub=BOOTSTRAP_SUB)
        async with make_test_client(app) as client:
            set_session_cookie(client, app, sub=BOOTSTRAP_SUB)
            response = await client.get("/admin")
            assert response.json()["role"] == "admin"
        assert await _memberships(factory) == [(BOOTSTRAP_SUB, PREVIEW_GROUP, Role.EDITOR)]

    async def test_a_concurrent_first_visit_adds_no_second_membership(self, idp, db_environment):
        """The losing request of two concurrent first visits adopts the
        winner's member and leaves the membership to the winner. In a preview
        the unique constraint bites on the flush that puts the member in
        before its membership, not on the commit."""
        _, factory = db_environment
        group = await _demo_group(factory)
        store = SessionStore()
        session = store.create_session(
            sub="race-sub", email="race@example.nl", email_verified=True, acr="urn:acr:hoog"
        )

        async with factory() as db:
            async def racing_flush() -> None:
                async with factory() as other:
                    winner = Member(
                        sso_subject="race-sub",
                        email="",
                        platform_role=PlatformRole.MEMBER,
                        status=MemberStatus.ACTIVE,
                    )
                    other.add(winner)
                    await other.flush()
                    other.add(GroupMember(group_id=group.id, member_id=winner.id, role=Role.EDITOR))
                    await other.commit()
                raise IntegrityError("insert", {}, Exception("duplicate key value violates unique constraint"))

            db.flush = AsyncMock(side_effect=racing_flush)
            member = await get_or_create_member(db, session, "", PREVIEW_GROUP)

        assert member.sso_subject == "race-sub"
        assert await _subs(factory) == ["race-sub"]
        assert await _memberships(factory) == [("race-sub", PREVIEW_GROUP, Role.EDITOR)]
