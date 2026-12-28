"""Member administration: upsert only on an admin visit.

Viewing never creates a member record (data minimisation); a record comes
into being only once require_active_member runs, so on management endpoints.
`last_login_at` is the moment of signing in: an admin login stamps it on an
existing record, and a record created later takes it from the session. The
email address of an existing record follows the IdP at every login.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from toon.api.errors import ApiError
from toon.auth.sessions import Session, SessionKind, session_from_request
from toon.constants import Role
from toon.db import request_db
from toon.models.identity import Group, GroupMember, Member, MemberStatus, PlatformRole

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import async_sessionmaker

# Message keys in toon/messages.py; the code a client sees is what stands
# before the dot.
KEY_NOT_LOGGED_IN = "NO_SESSION.not_logged_in"
KEY_DEACTIVATED = "MEMBER_DEACTIVATED"

REASON_DEACTIVATED = "MEMBER_DEACTIVATED"
REASON_NO_SESSION = "NO_SESSION"

# The demo group of the seed (dev/seed.py GROUP_PUBLIC): in a preview, whoever
# signs in for the first time becomes an editor there.
PREVIEW_GROUP = "rijksoverheid"


def _verified_email(session: Session) -> str:
    """The address the IdP vouched for, or empty.

    Adding a member with a role resolves an email to a member (api/admin/),
    and an unverified claim is whatever someone typed into their IdP profile.
    """
    return (session.email or "").lower() if session.email_verified else ""


async def get_or_create_member(
    db: AsyncSession, session: Session, bootstrap_sub: str, preview_group: str | None = None
) -> Member:
    """Looks up the member for the session sub, or creates it active.

    Anyone who can complete SSO Rijk login may use Toon, so a first admin
    visit needs no approval: the member is created active straight away. The
    bootstrap sub (TOON_BOOTSTRAP_ADMIN_SUB) becomes admin besides, also when
    the record already existed before the bootstrap was configured
    (idempotent promotion). With `preview_group`, a member created here also
    becomes an editor of the group with that slug, if there is one.
    """
    is_bootstrap = bool(bootstrap_sub) and session.sub == bootstrap_sub
    # The display name has no verified counterpart in OIDC, so there is nothing
    # to hold it against; it is shown next to the email, never matched on.
    claimed_name = (session.name or "").strip()

    result = await db.execute(select(Member).where(Member.sso_subject == session.sub))
    member = result.scalar_one_or_none()

    if member is None:
        # Looked up before the member is added: a query after it would
        # autoflush the insert outside the IntegrityError handling below.
        group_id = (
            await db.scalar(select(Group.id).where(Group.slug == preview_group))
            if preview_group
            else None
        )
        member = Member(
            sso_subject=session.sub,
            email=_verified_email(session),
            name=claimed_name or None,
            platform_role=PlatformRole.ADMIN if is_bootstrap else PlatformRole.MEMBER,
            status=MemberStatus.ACTIVE,
            last_login_at=session.created_at,
        )
        db.add(member)
        try:
            if group_id is not None:
                # Without a relationship between the two models the flush does
                # not order the inserts, so the member goes in first.
                await db.flush()
                db.add(GroupMember(group_id=group_id, member_id=member.id, role=Role.EDITOR))
            await db.commit()
        except IntegrityError:
            # Two concurrent first visits: the unique on sso_subject wins,
            # we adopt the record that was created already.
            await db.rollback()
            result = await db.execute(select(Member).where(Member.sso_subject == session.sub))
            member = result.scalar_one()
        return member

    changed = False
    if is_bootstrap and (member.platform_role != PlatformRole.ADMIN or member.status != MemberStatus.ACTIVE):
        member.platform_role = PlatformRole.ADMIN
        member.status = MemberStatus.ACTIVE
        changed = True
    # The name follows the IdP here, the email only at the login (record_login):
    # adding a member by address resolves against it, and a session from before
    # the address changed would put the old one back.
    if claimed_name and member.name != claimed_name:
        member.name = claimed_name
        changed = True
    if changed:
        await db.commit()
    return member


def _email_after_login(stored: str, session: Session) -> str:
    """The address a member has after this login.

    A verified address replaces the stored one. Without one, the stored
    address stays unless the IdP names another: a missing claim, or the same
    address no longer marked verified, does not say the person lost it.
    Another address does, and it cannot take the place of the old one while
    it is unverified, so the member is left without.
    """
    if verified := _verified_email(session):
        return verified
    claimed = (session.email or "").lower()
    return stored if claimed in ("", stored) else ""


async def record_login(session_factory: async_sessionmaker[AsyncSession], session: Session) -> None:
    """Brings the member behind this login up to date, if there is one.

    The email follows a login on either host, `last_login_at` only one on the
    admin host. The member is found by sub, never by address: an address can
    move from one person to another. Two members may therefore hold the same
    one, and a lookup by that address refuses to choose (api/admin/lookup.py).

    Never creates a record: logging in alone makes no member.
    """
    async with session_factory() as db:
        member = await db.scalar(select(Member).where(Member.sso_subject == session.sub))
        if member is None:
            return
        member.email = _email_after_login(member.email, session)
        if session.kind is SessionKind.ADMIN:
            member.last_login_at = datetime.now(UTC)
        await db.commit()


async def require_active_member(
    request: Request, db: Annotated[AsyncSession, Depends(request_db)]
) -> Member:
    """FastAPI dependency for management endpoints: requires an active member.

    The member record is upserted here (a first admin visit creates it,
    active) and stays in place even when the 403 follows: a deactivated
    member keeps its record, so reactivation by a platform administrator
    brings back the same one. It is read through the request's own database
    session, the one the handler gets as well, so the member stays attached.
    """
    session = session_from_request(request)
    if session is None:
        # The same code the admin API's own session check uses: a 401 with no
        # session is one condition, whichever dependency happens to spot it,
        # and the SPA should not have to tell them apart by their wording.
        raise ApiError(401, KEY_NOT_LOGGED_IN)

    settings = request.app.state.settings
    preview_group = PREVIEW_GROUP if settings.is_preview else None
    member = await get_or_create_member(db, session, settings.bootstrap_admin_sub, preview_group)

    if member.status != MemberStatus.ACTIVE:
        raise ApiError(403, KEY_DEACTIVATED)
    return member


__all__ = [
    "KEY_DEACTIVATED",
    "KEY_NOT_LOGGED_IN",
    "PREVIEW_GROUP",
    "REASON_DEACTIVATED",
    "REASON_NO_SESSION",
    "get_or_create_member",
    "record_login",
    "require_active_member",
]
