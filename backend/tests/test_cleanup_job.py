"""Tests for previews/cleanup_job.py: expired previews, orphaned preview
versions, live versions beyond the kept number and stale _tmp get swept; and
that the docs HTML touches no external origin (spec §8).

The DB tests really commit against the test container database (through a
session factory of their own), just like test_ingest_service.py.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import Delete, event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.util import await_only

from toon.api.docs import _ASSETS, _DOCS_HTML, DOCS_CSP, STATIC_DOCS_DIR
from toon.audit import vocabulary
from toon.cli import service as cli
from toon.config import Settings
from toon.constants import AccessBase, FeedbackIdentity, FeedbackKind, FeedbackReplyAuthor, FeedbackStatus
from toon.ingest.service import Deployer, IngestError, IngestService
from toon.ingest.store import ContentStore, version_ref
from toon.models.audit import ActorKind, AuditLogEntry
from toon.models.cli import CliDeviceAuthorization, CliSession
from toon.models.feedback import FeedbackItem, FeedbackReply, FeedbackScreenshot
from toon.models.identity import Group, Member, MemberStatus
from toon.models.publication import Preview, Site, Version, VersionTarget
from toon.models.slugs import GroupSlug, SiteSlug
from toon.previews.cleanup_job import (
    ORPHAN_OLDER_THAN,
    RECLAIMED_KEPT,
    TIMESTAMP_DEFAULT,
    TMP_OLDER_THAN_DEFAULT,
    CleanupResult,
    _cleanup_site_live_versions,
    _run_daily,
    _seconds_until,
    cleanup_job,
    delete_expired,
)
from toon.slug_window import redirect_ends_at


@pytest_asyncio.fixture
async def session_factory(migrated_dsn: str):
    engine = create_async_engine(migrated_dsn)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@dataclass(frozen=True)
class Environment:
    group: Group
    site: Site
    member: Member
    store: ContentStore
    content_root: Path
    session_factory: async_sessionmaker[AsyncSession]


@pytest_asyncio.fixture
async def environment(session_factory, tmp_path: Path) -> Environment:
    unique_ = uuid.uuid4().hex[:10]
    member = Member(id=uuid.uuid4(), sso_subject=f"sub-{unique_}", email=f"lid-{unique_}@example.org", name="Testlid")
    group = Group(
        id=uuid.uuid4(), slug=f"g{unique_}", name="Testgroep", default_access_base=AccessBase.PUBLIC
    )
    site = Site(
        id=uuid.uuid4(),
        group_id=group.id,
        slug=f"p{unique_}",
        title="Testsite",
        access_base=AccessBase.PUBLIC,
    )
    async with session_factory() as session, session.begin():
        session.add_all([member, group, site])

    store = ContentStore(tmp_path)
    return Environment(
        group=group, site=site, member=member, store=store, content_root=tmp_path, session_factory=session_factory
    )


async def _make_preview_version(
    environment: Environment, *, expires_at: datetime | None, ref: str | None = None
) -> tuple[uuid.UUID, str]:
    """Creates a version with target=preview and, when ref is set, a matching
    preview row; returns (version_id, storage_ref)."""
    version_id = uuid.uuid4()
    storage_ref = environment.store.store_version(
        environment.site.id, version_id, {"index.html": b"<h1>preview</h1>"}
    )
    async with environment.session_factory() as session, session.begin():
        session.add(
            Version(
                id=version_id,
                site_id=environment.site.id,
                target=VersionTarget.PREVIEW,
                member_id=environment.member.id,
            )
        )
        await session.flush()
        if ref is not None:
            session.add(
                Preview(
                    id=uuid.uuid4(),
                    site_id=environment.site.id,
                    ref=ref,
                    version_id=version_id,
                    expires_at=expires_at,
                )
            )
    return version_id, storage_ref


async def _all_versions(environment: Environment) -> list[Version]:
    async with environment.session_factory() as session:
        return list((await session.execute(select(Version))).scalars())


async def _all_previews(environment: Environment) -> list[Preview]:
    async with environment.session_factory() as session:
        return list((await session.execute(select(Preview))).scalars())


def _settings(content_root: Path) -> Settings:
    return Settings(
        db_url="postgresql+asyncpg://ongebruikt/ongebruikt",
        content_root=content_root,
        oidc_issuer="https://idp.example",
        oidc_client_id="toon",
        oidc_client_private_jwk="{}",
        oidc_required_acr="urn:acr",
        session_secret="s" * 32,
        audit_pepper="p" * 32,
        audit_ip_key="a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=",
        content_base_url="https://toon.example",
        environment="dev",
    )


async def _wait_for_a_lock_wait(environment: Environment) -> None:
    """Returns once another backend is blocked on a row lock."""
    async with environment.session_factory() as session:
        for _ in range(200):
            waiting = await session.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE wait_event_type = 'Lock' AND datname = current_database()"
                )
            )
            await session.rollback()
            if waiting:
                return
            await asyncio.sleep(0.05)
    raise AssertionError("the sweep never waited on the renewed row")


class TestExpiredPreviews:
    async def test_expired_preview_deletes_row_version_and_files(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        version_id, storage_ref = await _make_preview_version(
            environment, expires_at=now_ - timedelta(days=1), ref="pr-1"
        )
        file_path = environment.content_root / storage_ref

        result = await delete_expired(environment.session_factory, environment.store, now_)

        assert result.expired_previews == 1
        assert await _all_previews(environment) == []
        assert all(v.id != version_id for v in await _all_versions(environment))
        assert not file_path.exists()

    async def test_not_expired_preview_stays(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        version_id, storage_ref = await _make_preview_version(
            environment, expires_at=now_ + timedelta(days=29), ref="pr-2"
        )

        result = await delete_expired(environment.session_factory, environment.store, now_)

        assert result.expired_previews == 0
        previews = await _all_previews(environment)
        assert len(previews) == 1
        assert previews[0].version_id == version_id
        assert (environment.content_root / storage_ref).exists()

    async def test_preview_without_expiry_date_stays(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        await _make_preview_version(environment, expires_at=None, ref="pr-geen-vervaldatum")

        result = await delete_expired(environment.session_factory, environment.store, now_)

        assert result.expired_previews == 0
        assert len(await _all_previews(environment)) == 1


    async def test_a_preview_renewed_while_the_sweep_runs_survives(self, environment: Environment, tmp_path: Path):
        """A same-ref deploy renews the expired row (new version, later expiry)
        and commits while the sweep is already under way: the sweep must not
        delete the renewed preview, nor, as an orphan, its new version."""
        now_ = datetime.now(tz=UTC)
        old_version_id, old_storage_ref = await _make_preview_version(
            environment, expires_at=now_ - timedelta(days=1), ref="pr-renewed"
        )
        service = IngestService(environment.store, _settings(environment.content_root))
        source = tmp_path / "upload.html"
        source.write_bytes(b"<h1>renewed</h1>")
        commit_gate = asyncio.Event()
        renewal_ready = asyncio.Event()

        async def renew() -> uuid.UUID:
            async with environment.session_factory() as db:
                # Holds the renewed row locked, uncommitted, until released.
                def hold_before_commit(_session: object) -> None:
                    renewal_ready.set()
                    await_only(commit_gate.wait())

                event.listen(db.sync_session, "before_commit", hold_before_commit)
                return await service.preview_deploy(
                    db,
                    environment.site,
                    "pr-renewed",
                    "index.html",
                    source,
                    Deployer(member_id=environment.member.id),
                )

        renewal = asyncio.create_task(renew())
        await asyncio.wait_for(renewal_ready.wait(), timeout=10)
        sweep = asyncio.create_task(delete_expired(environment.session_factory, environment.store, now_))
        await _wait_for_a_lock_wait(environment)
        commit_gate.set()
        new_version_id = await renewal
        result = await sweep

        assert result.expired_previews == 0
        assert result.orphan_versions == 0
        previews = await _all_previews(environment)
        assert [preview.version_id for preview in previews] == [new_version_id]
        assert previews[0].expires_at > now_
        versions = await _all_versions(environment)
        assert [version.id for version in versions] == [new_version_id]
        assert (environment.content_root / version_ref(environment.site.id, versions[0].id)).exists()
        assert all(version.id != old_version_id for version in versions)
        assert not (environment.content_root / old_storage_ref).exists()


class TestOrphanPreviewVersions:
    async def test_orphan_preview_version_without_preview_row_becomes_deleted(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        version_id, storage_ref = await _make_preview_version(environment, expires_at=None, ref=None)
        file_path = environment.content_root / storage_ref

        result = await delete_expired(environment.session_factory, environment.store, now_)

        assert result.orphan_versions == 1
        assert all(v.id != version_id for v in await _all_versions(environment))
        assert not file_path.exists()

    async def test_preview_version_with_row_is_no_orphan(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        version_id, _ = await _make_preview_version(
            environment, expires_at=now_ + timedelta(days=1), ref="pr-actief"
        )

        result = await delete_expired(environment.session_factory, environment.store, now_)

        assert result.orphan_versions == 0
        assert any(v.id == version_id for v in await _all_versions(environment))


async def _make_site(environment: Environment) -> Site:
    site = Site(
        id=uuid.uuid4(),
        group_id=environment.group.id,
        slug=f"p{uuid.uuid4().hex[:10]}",
        title="Andere site",
        access_base=AccessBase.PUBLIC,
    )
    async with environment.session_factory() as session, session.begin():
        session.add(site)
    return site


async def _make_live_versions(
    environment: Environment, count: int, *, site: Site | None = None, live: int | None = -1
) -> list[tuple[uuid.UUID, str]]:
    """Creates `count` live versions an hour apart, oldest first, and points the
    site at the one with index `live` (None leaves it without a live version)."""
    site = site or environment.site
    start = datetime.now(tz=UTC) - timedelta(days=30)
    versions = []
    async with environment.session_factory() as session, session.begin():
        for index in range(count):
            version_id = uuid.uuid4()
            storage_ref = environment.store.store_version(
                site.id, version_id, {"index.html": f"<h1>{index}</h1>".encode()}
            )
            session.add(
                Version(
                    id=version_id,
                    site_id=site.id,
                    target=VersionTarget.LIVE,
                    member_id=environment.member.id,
                    created_at=start + timedelta(hours=index),
                )
            )
            versions.append((version_id, storage_ref))
        await session.flush()
        if live is not None:
            await session.execute(
                update(Site).where(Site.id == site.id).values(live_version_id=versions[live][0])
            )
    return versions


async def _live_version_id(environment: Environment, site: Site | None = None) -> uuid.UUID | None:
    async with environment.session_factory() as session:
        return await session.scalar(select(Site.live_version_id).where(Site.id == (site or environment.site).id))


async def _version_ids(environment: Environment) -> set[uuid.UUID]:
    return {version.id for version in await _all_versions(environment)}


async def _cleanup_rows(environment: Environment) -> list[AuditLogEntry]:
    async with environment.session_factory() as session:
        return list(
            await session.scalars(select(AuditLogEntry).where(AuditLogEntry.action == vocabulary.VERSION_CLEANUP))
        )


class TestOldLiveVersions:
    async def test_keeps_the_live_version_and_exactly_the_n_newest_others(self, environment: Environment):
        versions = await _make_live_versions(environment, 8)

        result = await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=5
        )

        assert result.old_live_versions == 2
        assert await _version_ids(environment) == {version_id for version_id, _ in versions[2:]}
        assert await _live_version_id(environment) == versions[7][0]
        for _, storage_ref in versions[:2]:
            assert not (environment.content_root / storage_ref).exists()
        for _, storage_ref in versions[2:]:
            assert (environment.content_root / storage_ref).exists()

    async def test_a_site_at_exactly_the_kept_number_loses_nothing(self, environment: Environment):
        versions = await _make_live_versions(environment, 6)

        result = await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=5
        )

        assert result.old_live_versions == 0
        assert await _version_ids(environment) == {version_id for version_id, _ in versions}
        assert await _cleanup_rows(environment) == []

    async def test_after_a_rollback_the_old_live_version_survives_and_the_window_skips_it(
        self, environment: Environment
    ):
        versions = await _make_live_versions(environment, 8)
        service = IngestService(environment.store, _settings(environment.content_root))
        async with environment.session_factory() as session:
            await service.rollback_to(session, environment.site, versions[1][0])

        result = await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=5
        )

        # Live is index 1; the five newest others are 3..7; 0 and 2 go.
        assert result.old_live_versions == 2
        assert await _version_ids(environment) == {versions[i][0] for i in (1, 3, 4, 5, 6, 7)}
        assert await _live_version_id(environment) == versions[1][0]
        assert (environment.content_root / versions[1][1]).exists()
        assert not (environment.content_root / versions[2][1]).exists()

    async def test_a_site_without_a_live_version_keeps_the_n_newest(self, environment: Environment):
        versions = await _make_live_versions(environment, 4, live=None)

        result = await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=3
        )

        assert result.old_live_versions == 1
        assert await _version_ids(environment) == {version_id for version_id, _ in versions[1:]}

    async def test_zero_keeps_every_live_version(self, environment: Environment):
        versions = await _make_live_versions(environment, 8)

        explicit = await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=0
        )
        default = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert explicit.old_live_versions == default.old_live_versions == 0
        assert await _version_ids(environment) == {version_id for version_id, _ in versions}

    async def test_previews_are_neither_removed_nor_counted(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        live = await _make_live_versions(environment, 3)
        previews = [
            await _make_preview_version(environment, expires_at=now_ + timedelta(days=1), ref=f"pr-{i}")
            for i in range(4)
        ]

        result = await delete_expired(environment.session_factory, environment.store, now_, live_versions_kept=1)

        assert result.old_live_versions == 1
        assert await _version_ids(environment) == {live[1][0], live[2][0]} | {v for v, _ in previews}
        assert len(await _all_previews(environment)) == 4
        for _, storage_ref in previews:
            assert (environment.content_root / storage_ref).exists()

    async def test_other_sites_are_neither_touched_nor_counted(self, environment: Environment):
        other = await _make_site(environment)
        mine = await _make_live_versions(environment, 4)
        theirs = await _make_live_versions(environment, 2, site=other)

        result = await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=1
        )

        assert result.old_live_versions == 2
        assert await _version_ids(environment) == {mine[2][0], mine[3][0]} | {v for v, _ in theirs}
        assert await _live_version_id(environment, other) == theirs[1][0]

    async def test_the_removal_is_audited_once_per_site_as_a_system_action(self, environment: Environment):
        versions = await _make_live_versions(environment, 4)

        await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=1
        )

        [row] = await _cleanup_rows(environment)
        assert row.actor_kind == ActorKind.SYSTEM
        assert row.actor_pseudonym is None
        assert row.result == vocabulary.ALLOWED
        assert row.refs.pop("versions") in (
            [str(versions[0][0]), str(versions[1][0])],
            [str(versions[1][0]), str(versions[0][0])],
        )
        assert row.refs == {"group": environment.group.slug, "site": environment.site.slug, "kept": 1}

    async def test_a_failing_audit_write_is_logged_and_the_removal_still_counts(
        self, environment: Environment, monkeypatch, caplog
    ):
        versions = await _make_live_versions(environment, 3)

        def broken_entry(**_kwargs):
            raise RuntimeError("audit storing")

        monkeypatch.setattr("toon.previews.cleanup_job.AuditLogEntry", broken_entry)
        with caplog.at_level(logging.ERROR):
            result = await delete_expired(
                environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=1
            )

        assert result.old_live_versions == 1
        assert versions[0][0] not in await _version_ids(environment)
        assert not (environment.content_root / versions[0][1]).exists()
        assert any("live versions" in record.getMessage() for record in caplog.records)

    async def test_a_rollback_that_commits_while_the_sweep_waits_keeps_its_version(
        self, environment: Environment
    ):
        """The rollback holds the site row and commits only once the sweep is
        blocked on it: the sweep must read the new live pointer, not the old."""
        versions = await _make_live_versions(environment, 8)
        service = IngestService(environment.store, _settings(environment.content_root))
        commit_gate = asyncio.Event()
        rollback_ready = asyncio.Event()

        async def roll_back() -> None:
            async with environment.session_factory() as db:
                def hold_before_commit(_session: object) -> None:
                    rollback_ready.set()
                    await_only(commit_gate.wait())

                event.listen(db.sync_session, "before_commit", hold_before_commit)
                await service.rollback_to(db, environment.site, versions[0][0])

        rollback = asyncio.create_task(roll_back())
        await asyncio.wait_for(rollback_ready.wait(), timeout=10)
        sweep = asyncio.create_task(
            delete_expired(
                environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=5
            )
        )
        await _wait_for_a_lock_wait(environment)
        commit_gate.set()
        await rollback
        result = await sweep

        # Live is index 0 now; 3..7 are the five newest others; 1 and 2 go.
        assert result.old_live_versions == 2
        assert await _live_version_id(environment) == versions[0][0]
        assert await _version_ids(environment) == {versions[i][0] for i in (0, 3, 4, 5, 6, 7)}
        assert (environment.content_root / versions[0][1]).exists()

    async def test_a_rollback_to_a_version_being_removed_finds_it_unknown(self, environment: Environment):
        """The sweep has deleted the old rows but not committed yet; a rollback to
        one of them waits for it and then refuses cleanly, leaving the live
        pointer where it was rather than failing on the foreign key."""
        versions = await _make_live_versions(environment, 3)
        service = IngestService(environment.store, _settings(environment.content_root))
        commit_gate = asyncio.Event()
        sweep_ready = asyncio.Event()

        def holding_factory() -> AsyncSession:
            session = environment.session_factory()

            def hold_before_commit(_session: object) -> None:
                sweep_ready.set()
                await_only(commit_gate.wait())

            event.listen(session.sync_session, "before_commit", hold_before_commit)
            return session

        sweep = asyncio.create_task(
            _cleanup_site_live_versions(holding_factory, environment.store, environment.site.id, 1)
        )
        await asyncio.wait_for(sweep_ready.wait(), timeout=10)

        async def roll_back() -> None:
            async with environment.session_factory() as db:
                await service.rollback_to(db, environment.site, versions[0][0])

        rollback = asyncio.create_task(roll_back())
        await _wait_for_a_lock_wait(environment)
        commit_gate.set()
        removed, kept = await sweep

        with pytest.raises(IngestError) as refused:
            await rollback
        assert refused.value.reason == "UNKNOWN_VERSION"
        assert (removed, kept) == ([versions[0][0]], 1)
        assert await _live_version_id(environment) == versions[2][0]
        assert not (environment.content_root / versions[0][1]).exists()


async def _set_site_kept(environment: Environment, kept: int | None, site: Site | None = None) -> None:
    async with environment.session_factory() as session, session.begin():
        await session.execute(
            update(Site).where(Site.id == (site or environment.site).id).values(live_versions_kept=kept)
        )


class TestLiveVersionsKeptPerSite:
    """A site's own number wins over the platform default, in both directions."""

    async def _sweep(self, environment: Environment, default: int) -> CleanupResult:
        return await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), live_versions_kept=default
        )

    async def test_an_own_number_above_the_default_keeps_more(self, environment: Environment):
        versions = await _make_live_versions(environment, 8)
        await _set_site_kept(environment, 6)

        result = await self._sweep(environment, 2)

        assert result.old_live_versions == 1
        assert await _version_ids(environment) == {version_id for version_id, _ in versions[1:]}

    async def test_an_own_number_below_the_default_keeps_fewer(self, environment: Environment):
        versions = await _make_live_versions(environment, 8)
        await _set_site_kept(environment, 1)

        result = await self._sweep(environment, 5)

        assert result.old_live_versions == 6
        assert await _version_ids(environment) == {versions[6][0], versions[7][0]}
        [row] = await _cleanup_rows(environment)
        assert row.refs["kept"] == 1

    async def test_an_own_zero_keeps_everything_under_a_default_of_five(self, environment: Environment):
        versions = await _make_live_versions(environment, 8)
        await _set_site_kept(environment, 0)

        result = await self._sweep(environment, 5)

        assert result.old_live_versions == 0
        assert await _version_ids(environment) == {version_id for version_id, _ in versions}
        assert await _cleanup_rows(environment) == []

    async def test_an_own_number_is_cleaned_under_a_default_that_keeps_all(self, environment: Environment):
        other = await _make_site(environment)
        mine = await _make_live_versions(environment, 6)
        theirs = await _make_live_versions(environment, 6, site=other)
        await _set_site_kept(environment, 3)

        result = await self._sweep(environment, 0)

        assert result.old_live_versions == 2
        assert await _version_ids(environment) == {v for v, _ in mine[2:]} | {v for v, _ in theirs}
        [row] = await _cleanup_rows(environment)
        assert (row.refs["site"], row.refs["kept"]) == (environment.site.slug, 3)

    async def test_null_follows_the_default(self, environment: Environment):
        other = await _make_site(environment)
        mine = await _make_live_versions(environment, 5)
        theirs = await _make_live_versions(environment, 5, site=other)
        await _set_site_kept(environment, 4, site=other)

        result = await self._sweep(environment, 2)

        assert result.old_live_versions == 2
        assert await _version_ids(environment) == {v for v, _ in mine[2:]} | {v for v, _ in theirs}

    async def test_a_site_switched_to_keep_all_after_selection_loses_nothing(self, environment: Environment):
        """The number is read again under the site lock: a site picked as a
        candidate whose admin then set 0 must not lose its history."""
        versions = await _make_live_versions(environment, 4)
        await _set_site_kept(environment, 0)

        removed = await _cleanup_site_live_versions(
            environment.session_factory, environment.store, environment.site.id, 1
        )

        assert removed == ([], 0)
        assert await _version_ids(environment) == {version_id for version_id, _ in versions}

    async def test_a_site_deleted_after_selection_is_skipped(self, environment: Environment):
        removed = await _cleanup_site_live_versions(
            environment.session_factory, environment.store, uuid.uuid4(), 1
        )

        assert removed == ([], 0)


class TestTmpSweeper:
    async def test_stale_tmp_becomes_swept(self, environment: Environment):
        stale_map = environment.content_root / "_tmp" / "stale-werkdir"
        stale_map.mkdir(parents=True)
        (stale_map / "restant.bin").write_bytes(b"x")
        old = datetime.now(tz=UTC) - timedelta(hours=48)
        os.utime(stale_map, (old.timestamp(), old.timestamp()))

        fresh_dir = environment.content_root / "_tmp" / "vers-werkdir"
        fresh_dir.mkdir(parents=True)

        result = await delete_expired(
            environment.session_factory, environment.store, datetime.now(tz=UTC), tmp_older_than=timedelta(hours=24)
        )

        assert result.tmp_swept == 1
        assert not stale_map.exists()
        assert fresh_dir.exists()


def _age(path: Path, age: timedelta = timedelta(hours=48)) -> None:
    old = (datetime.now(tz=UTC) - age).timestamp()
    os.utime(path, (old, old))


def _reclaimed_names(environment: Environment) -> set[str]:
    reclaimed = environment.content_root / "_reclaimed"
    return {entry.name.split("-", 1)[1] for entry in reclaimed.iterdir()} if reclaimed.exists() else set()


class TestOrphanDirectories:
    """Directories that lost their row: a publish that stopped between its
    rename and its insert, a cleanup that stopped between its commit and its
    rmtree, a site deleted in the same way."""

    async def test_a_directory_whose_insert_never_came_is_moved_aside(self, environment: Environment, caplog):
        ((_, kept),) = await _make_live_versions(environment, 1)
        orphan = environment.store.store_version(environment.site.id, uuid.uuid4(), {"index.html": b"x"})
        _age(environment.content_root / orphan)

        with caplog.at_level(logging.WARNING):
            result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.orphan_directories == 1
        assert result.held_directories == 0
        assert not (environment.content_root / orphan).exists()
        assert _reclaimed_names(environment) == {orphan.replace("/", "_")}
        assert (environment.content_root / kept).is_dir()
        assert any(orphan in record.getMessage() for record in caplog.records)

    async def test_a_directory_whose_row_was_deleted_is_moved_aside(self, environment: Environment):
        (_, kept), (deleted_id, orphan) = await _make_live_versions(environment, 2, live=0)
        async with environment.session_factory() as session, session.begin():
            await session.execute(text("DELETE FROM versions WHERE id = :id"), {"id": deleted_id})
        _age(environment.content_root / orphan)

        result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.orphan_directories == 1
        assert not (environment.content_root / orphan).exists()
        assert (environment.content_root / kept).is_dir()

    async def test_the_directory_of_a_deleted_site_is_moved_aside(self, environment: Environment):
        await _make_live_versions(environment, 1)
        gone = await _make_site(environment)
        await _make_live_versions(environment, 1, site=gone)
        async with environment.session_factory() as session, session.begin():
            await session.execute(text("DELETE FROM sites WHERE id = :id"), {"id": gone.id})
        _age(environment.content_root / str(gone.id))

        result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.orphan_directories == 1
        assert not (environment.content_root / str(gone.id)).exists()
        assert _reclaimed_names(environment) == {str(gone.id)}

    async def test_a_directory_within_the_grace_period_stays(self, environment: Environment):
        await _make_live_versions(environment, 1)
        in_flight = environment.store.store_version(environment.site.id, uuid.uuid4(), {"index.html": b"x"})

        result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.orphan_directories == 0
        assert (environment.content_root / in_flight).is_dir()

    async def test_the_grace_period_is_the_boundary(self, environment: Environment):
        await _make_live_versions(environment, 1)
        younger = environment.store.store_version(environment.site.id, uuid.uuid4(), {"index.html": b"x"})
        _age(environment.content_root / younger, ORPHAN_OLDER_THAN - timedelta(minutes=1))
        older = environment.store.store_version(environment.site.id, uuid.uuid4(), {"index.html": b"x"})
        _age(environment.content_root / older, ORPHAN_OLDER_THAN + timedelta(minutes=1))

        result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.orphan_directories == 1
        assert (environment.content_root / younger).is_dir()
        assert not (environment.content_root / older).exists()

    async def test_the_leftover_of_a_site_without_versions_is_moved_aside(self, environment: Environment, caplog):
        """A first publish that stopped between its rename and its insert: the
        site row is there, no version row is. Nothing to disagree with, so it
        is not held forever against the site's quota."""
        await _make_live_versions(environment, 1)
        started = await _make_site(environment)
        leftover = environment.store.store_version(started.id, uuid.uuid4(), {"index.html": b"x"})
        _age(environment.content_root / leftover)

        with caplog.at_level(logging.WARNING):
            result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.orphan_directories == 1
        assert result.held_directories == 0
        assert not (environment.content_root / leftover).exists()
        assert _reclaimed_names(environment) == {leftover.replace("/", "_")}
        assert not any(record.levelno == logging.ERROR for record in caplog.records)

    async def test_a_site_whose_versions_match_no_directory_is_held(self, environment: Environment, caplog):
        """What a database that belongs to another volume looks like for one
        site: it has versions, the volume has other directories."""
        await _make_live_versions(environment, 1)
        disputed = await _make_site(environment)
        ((_, elsewhere),) = await _make_live_versions(environment, 1, site=disputed)
        environment.store.delete_version(elsewhere)
        leftover = environment.store.store_version(disputed.id, uuid.uuid4(), {"index.html": b"x"})
        _age(environment.content_root / leftover)

        with caplog.at_level(logging.ERROR):
            result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.orphan_directories == 0
        assert result.held_directories == 1
        assert (environment.content_root / leftover).is_dir()
        errors = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
        assert len(errors) == 1
        assert leftover in errors[0]

    async def test_a_brake_that_holds_is_logged_as_an_error_and_moves_nothing(
        self, environment: Environment, caplog
    ):
        await _make_live_versions(environment, 1)
        orphans = [
            environment.store.store_version(environment.site.id, uuid.uuid4(), {"index.html": b"x"})
            for _ in range(2)
        ]
        for orphan in orphans:
            _age(environment.content_root / orphan)

        with caplog.at_level(logging.ERROR):
            result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.orphan_directories == 0
        assert result.held_directories == 2
        assert all((environment.content_root / orphan).is_dir() for orphan in orphans)
        errors = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
        assert len(errors) == 1
        assert all(orphan in errors[0] for orphan in orphans)

    async def test_what_cooled_off_in_reclaimed_is_removed(self, environment: Environment):
        cooled = environment.content_root / "_reclaimed" / "20260901T030000-oud"
        cooled.mkdir(parents=True)
        old = (datetime.now(tz=UTC) - timedelta(days=8)).timestamp()
        os.utime(cooled, (old, old))

        result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.reclaimed_swept == 1
        assert not cooled.exists()

    async def test_the_cooling_off_period_is_the_boundary(self, environment: Environment):
        reclaimed = environment.content_root / "_reclaimed"
        younger = reclaimed / "20260901T030000-jonger"
        younger.mkdir(parents=True)
        _age(younger, RECLAIMED_KEPT - timedelta(minutes=1))
        older = reclaimed / "20260901T030000-ouder"
        older.mkdir()
        _age(older, RECLAIMED_KEPT + timedelta(minutes=1))

        result = await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC))

        assert result.reclaimed_swept == 1
        assert younger.is_dir()
        assert not older.exists()


class TestSecondsUntil:
    def test_later_today_needs_no_rollover(self):
        reference = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        assert _seconds_until(time(12, 0), reference) == 2 * 3600

    def test_already_passed_today_rolls_over_to_tomorrow(self):
        reference = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        assert _seconds_until(time(3, 0), reference) == 17 * 3600


# The platform defaults, for the loop tests that do not look at them.
_RETENTIONS = {
    "feedback_resolved_retention_days": 90,
    "feedback_screenshot_retention_days": 30,
    "feedback_open_retention_days": 365,
}


class TestRunDaily:
    """`_run_daily` must survive a sweep that raises, and its stop event must
    still end the loop without running another sweep."""

    async def test_a_failing_sweep_is_logged_and_the_next_tick_still_runs(
        self, environment: Environment, monkeypatch, caplog
    ):
        calls: list[datetime] = []
        second_call = asyncio.Event()

        async def fake_delete_expired(factory, store, now, *, tmp_older_than, live_versions_kept, **retentions):
            calls.append(now)
            if len(calls) == 1:
                raise RuntimeError("tijdelijke databankstoring")
            second_call.set()
            return CleanupResult(expired_previews=0, orphan_versions=0, tmp_swept=0)

        monkeypatch.setattr("toon.previews.cleanup_job.delete_expired", fake_delete_expired)
        # No real day-long wait between ticks: each iteration is due at once.
        monkeypatch.setattr("toon.previews.cleanup_job._seconds_until", lambda occurred_at, reference: 0.0)

        stop = asyncio.Event()
        with caplog.at_level(logging.ERROR):
            task = asyncio.create_task(
                _run_daily(
                    environment.session_factory,
                    environment.store,
                    occurred_at=TIMESTAMP_DEFAULT,
                    tmp_older_than=TMP_OLDER_THAN_DEFAULT,
                    live_versions_kept=5,
                    **_RETENTIONS,
                    stop=stop,
                )
            )
            await asyncio.wait_for(second_call.wait(), timeout=5)
            stop.set()
            await asyncio.wait_for(task, timeout=5)

        assert len(calls) >= 2
        assert any("cleanup" in record.getMessage().lower() for record in caplog.records)
        assert any(record.levelno == logging.ERROR for record in caplog.records)

    async def test_stopping_while_waiting_runs_no_sweep_and_ends_the_task(
        self, environment: Environment, monkeypatch
    ):
        called = False

        async def fake_delete_expired(*args, **kwargs):
            nonlocal called
            called = True

        monkeypatch.setattr("toon.previews.cleanup_job.delete_expired", fake_delete_expired)
        # A long wait, so the task is still blocked on stop.wait() when stop is set.
        monkeypatch.setattr("toon.previews.cleanup_job._seconds_until", lambda occurred_at, reference: 3600.0)

        stop = asyncio.Event()
        task = asyncio.create_task(
            _run_daily(
                environment.session_factory,
                environment.store,
                occurred_at=TIMESTAMP_DEFAULT,
                tmp_older_than=TMP_OLDER_THAN_DEFAULT,
                live_versions_kept=5,
                **_RETENTIONS,
                stop=stop,
            )
        )
        await asyncio.sleep(0)  # lets the task start waiting on stop.wait()
        stop.set()
        await asyncio.wait_for(task, timeout=5)

        assert called is False

    async def test_the_kept_number_and_the_feedback_retentions_reach_the_sweep(
        self, environment: Environment, monkeypatch
    ):
        received: asyncio.Queue[dict[str, int]] = asyncio.Queue()

        async def fake_delete_expired(factory, store, now, *, tmp_older_than, **numbers):
            received.put_nowait(numbers)
            return CleanupResult(expired_previews=0, orphan_versions=0, tmp_swept=0)

        monkeypatch.setattr("toon.previews.cleanup_job.delete_expired", fake_delete_expired)
        monkeypatch.setattr("toon.previews.cleanup_job._seconds_until", lambda occurred_at, reference: 0.0)

        retentions = {
            "feedback_resolved_retention_days": 91,
            "feedback_screenshot_retention_days": 31,
            "feedback_open_retention_days": 366,
        }
        async with cleanup_job(environment.session_factory, environment.store, live_versions_kept=3, **retentions):
            assert await asyncio.wait_for(received.get(), timeout=5) == {"live_versions_kept": 3, **retentions}

    async def test_stop_already_set_before_the_first_tick_runs_no_sweep(
        self, environment: Environment, monkeypatch
    ):
        called = False

        async def fake_delete_expired(*args, **kwargs):
            nonlocal called
            called = True

        monkeypatch.setattr("toon.previews.cleanup_job.delete_expired", fake_delete_expired)

        stop = asyncio.Event()
        stop.set()
        await asyncio.wait_for(
            _run_daily(
                environment.session_factory,
                environment.store,
                occurred_at=TIMESTAMP_DEFAULT,
                tmp_older_than=TMP_OLDER_THAN_DEFAULT,
                live_versions_kept=5,
                **_RETENTIONS,
                stop=stop,
            ),
            timeout=5,
        )

        assert called is False


_EXTERN_ORIGIN_RE = re.compile(r"""(?:src|href)\s*=\s*["']https?://""", re.IGNORECASE)


# The assets we write ourselves; the bundled swagger-ui files do name URLs in
# their texts (RFC references) but load nothing from them.
_OWN_ASSETS = ("docs.css", "docs-init.js", "docs-theme.js")
_CSS_URL_RE = re.compile(r"""url\(\s*(?!["\']?data:)""", re.IGNORECASE)


class TestDocsNoExternalOrigins:
    def test_docs_html_points_not_to_external_origin(self):
        assert _EXTERN_ORIGIN_RE.search(_DOCS_HTML) is None
        assert "//cdn." not in _DOCS_HTML

    def test_own_assets_point_not_to_external_origin(self):
        for name in _OWN_ASSETS:
            content = (STATIC_DOCS_DIR / name).read_text(encoding="utf-8")
            assert _EXTERN_ORIGIN_RE.search(content) is None, name
            assert "http://" not in content, name
            assert "https://" not in content, name

    def test_swagger_stylesheet_loads_no_external_files(self):
        # A `url(https://fonts...)` in the bundled CSS would be the only way
        # left for the docs page to still fetch from a CDN.
        content = (STATIC_DOCS_DIR / "swagger-ui.css").read_text(encoding="utf-8")
        assert _CSS_URL_RE.search(content) is None

    def test_all_served_assets_exist_and_stand_on_the_allowlist(self):
        on_disk = {file.name for file in STATIC_DOCS_DIR.iterdir() if file.is_file()}
        # SHA256SUMS records which bytes the vendored files are; it is a
        # reviewed manifest, not an asset, and may never become servable.
        assert "SHA256SUMS" in on_disk
        assert "SHA256SUMS" not in _ASSETS
        assert on_disk - {"SHA256SUMS"} == set(_ASSETS)

    def test_the_theme_script_is_for_the_bundle_and_without_defer(self):
        # Swagger UI's dark theme hangs off `html.dark-mode` and knows no
        # prefers-color-scheme; this script sets that class. If it only runs
        # after rendering, the page flashes white first.
        header = _DOCS_HTML.split("</head>")[0]
        assert "docs-theme.js" in header
        # The tag itself, not the explanation beside it.
        tag = re.search(r"<script[^>]*docs-theme\.js[^>]*>", header)
        assert tag is not None
        assert "defer" not in tag.group(0)
        assert "async" not in tag.group(0)
        assert header.index("docs-theme.js") < _DOCS_HTML.index("swagger-ui-bundle.js")

    def test_the_dark_theme_sits_in_the_bundled_stylesheet(self):
        content = (STATIC_DOCS_DIR / "swagger-ui.css").read_text(encoding="utf-8")
        # If a new version dropped this, the theme script would set a class
        # nothing hangs off any more and dark mode would be silently gone.
        assert "html.dark-mode" in content

    def test_docs_csp_keeps_scripts_on_the_own_origin(self):
        # Swagger UI sets inline style attributes, so style-src is widened;
        # script-src must never be, because that is where the attack route is.
        assert "script-src 'self';" in DOCS_CSP
        assert "'unsafe-inline'" not in DOCS_CSP.split("style-src")[0]
        assert "<script>" not in _DOCS_HTML


class TestCliSweep:
    async def test_expired_device_codes_and_cli_sessions_go_and_live_ones_stay(self, environment: Environment):
        now_ = datetime.now(UTC)
        async with environment.session_factory() as db:
            # Fresh first: creating one sweeps what has expired by then.
            fresh = await cli.create_device_authorization(db, client_name=None, ip_truncated=None, now=now_)
            old = await cli.create_device_authorization(
                db, client_name=None, ip_truncated=None, now=now_ - timedelta(minutes=30)
            )
        async with environment.session_factory() as db:
            member = await db.get(Member, environment.member.id)
            member.status = MemberStatus.ACTIVE
            await db.commit()
            await cli.decide(db, fresh.user_code, member, approve=True, now=now_)
        async with environment.session_factory() as db:
            live = await cli.exchange_device_code(db, fresh.device_code, now=now_)
        async with environment.session_factory() as db:
            for created_at, expires_at, max_expires_at in (
                (now_, now_ - timedelta(days=1), now_ + timedelta(days=10)),
                (now_, now_ + timedelta(days=10), now_ - timedelta(days=1)),
                (now_ - cli.SESSION_TTL, now_ + timedelta(days=10), now_ + timedelta(days=10)),
            ):
                db.add(
                    CliSession(
                        member_id=environment.member.id,
                        created_at=created_at,
                        expires_at=expires_at,
                        max_expires_at=max_expires_at,
                        access_selector=uuid.uuid4().hex,
                        access_hash="x",
                        access_expires_at=now_,
                    )
                )
            await db.commit()

        result = await delete_expired(environment.session_factory, environment.store, now_)

        assert (result.cli_device_authorizations, result.cli_sessions) == (1, 3)
        async with environment.session_factory() as db:
            authorizations = list(await db.scalars(select(CliDeviceAuthorization.id)))
            sessions = list(await db.scalars(select(CliSession.id)))
        assert old.authorization.id not in authorizations
        assert sessions == [live.session.id]


# A rename well in the past, so the end of its redirect is a fixed moment.
RETIRED_AT = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)


async def _move(environment: Environment) -> tuple[str, str]:
    """Gives the group and the site a new slug, and dates both changes to
    RETIRED_AT; returns their old slugs."""
    old_group, old_site = environment.group.slug, environment.site.slug
    async with environment.session_factory() as db:
        (await db.get(Group, environment.group.id)).slug = f"{old_group}-nieuw"
        (await db.get(Site, environment.site.id)).slug = f"{old_site}-nieuw"
        await db.commit()
    async with environment.session_factory() as db:
        await db.execute(update(GroupSlug).where(GroupSlug.slug == old_group).values(retired_at=RETIRED_AT))
        await db.execute(update(SiteSlug).where(SiteSlug.slug == old_site).values(retired_at=RETIRED_AT))
        await db.commit()
    return old_group, old_site


async def _slugs(environment: Environment) -> dict[str, bool]:
    """The slugs of the environment's group and site, and whether each is retired."""
    groups = select(GroupSlug.slug, GroupSlug.retired_at).where(GroupSlug.group_id == environment.group.id)
    sites = select(SiteSlug.slug, SiteSlug.retired_at).where(SiteSlug.site_id == environment.site.id)
    async with environment.session_factory() as db:
        rows = [*await db.execute(groups), *await db.execute(sites)]
    return {slug: retired_at is not None for slug, retired_at in rows}


class TestReleasedSlugs:
    async def test_an_old_slug_is_released_at_the_end_of_its_redirect_and_not_before(
        self, environment: Environment
    ):
        old_group, old_site = await _move(environment)
        end = redirect_ends_at(RETIRED_AT)

        before = await delete_expired(environment.session_factory, environment.store, end - timedelta(seconds=1))

        assert before.released_slugs == 0
        assert await _slugs(environment) == {
            old_group: True,
            f"{old_group}-nieuw": False,
            old_site: True,
            f"{old_site}-nieuw": False,
        }

        at_the_end = await delete_expired(environment.session_factory, environment.store, end)

        assert at_the_end.released_slugs == 2
        assert await _slugs(environment) == {f"{old_group}-nieuw": False, f"{old_site}-nieuw": False}

    async def test_a_released_slug_can_be_claimed_again(self, environment: Environment):
        old_group, old_site = await _move(environment)
        await delete_expired(environment.session_factory, environment.store, redirect_ends_at(RETIRED_AT))

        async with environment.session_factory() as db:
            db.add(Group(slug=old_group, name="Nieuw", default_access_base=AccessBase.PUBLIC))
            db.add(Site(group_id=environment.group.id, slug=old_site, title="Nieuw", access_base=AccessBase.PUBLIC))
            await db.commit()

    async def test_a_slug_taken_back_while_the_cleanup_runs_stays(self, environment: Environment, monkeypatch):
        """The cleanup read the old slug as ended; before its delete, the group
        took it back. The delete matches the row only as it was read."""
        old_group, _ = await _move(environment)
        execute = AsyncSession.execute

        async def take_back_first(session, statement, *args, **kwargs):
            if isinstance(statement, Delete) and statement.table.name == GroupSlug.__tablename__:
                monkeypatch.setattr(AsyncSession, "execute", execute)
                async with environment.session_factory() as db:
                    (await db.get(Group, environment.group.id)).slug = old_group
                    await db.commit()
            return await execute(session, statement, *args, **kwargs)

        monkeypatch.setattr(AsyncSession, "execute", take_back_first)

        result = await delete_expired(environment.session_factory, environment.store, redirect_ends_at(RETIRED_AT))

        assert result.released_slugs == 1
        slugs = await _slugs(environment)
        assert slugs[old_group] is False
        assert slugs[f"{old_group}-nieuw"] is True


# A PNG signature is enough here: the database checks the size, not the image.
_PNG = b"\x89PNG\r\n\x1a\n"


async def _make_feedback(
    environment: Environment,
    *,
    created_at: datetime,
    status: FeedbackStatus = FeedbackStatus.NEW,
    resolved_at: datetime | None = None,
) -> uuid.UUID:
    """A point remark on a preview, with a reply from the site team and a
    screenshot."""
    item_id = uuid.uuid4()
    async with environment.session_factory() as session, session.begin():
        session.add(
            FeedbackItem(
                id=item_id,
                site_id=environment.site.id,
                target=VersionTarget.PREVIEW,
                preview_ref="pr-1",
                page_path="docs/",
                kind=FeedbackKind.POINT,
                anchor={
                    "selectors": [{"type": "CssSelector", "value": "main"}],
                    "point": {"x": 0.5, "y": 0.5, "pageX": 640, "pageY": 400},
                },
                comment="Klopt dit bedrag?",
                author_kind=FeedbackIdentity.ANONYMOUS,
                viewport={"width": 1280, "height": 800, "dpr": 2},
                status=status,
                resolved_at=resolved_at,
                created_at=created_at,
            )
        )
        await session.flush()
        session.add_all(
            [
                FeedbackReply(
                    item_id=item_id,
                    author_kind=FeedbackReplyAuthor.MEMBER,
                    member_id=environment.member.id,
                    body="Aangepast, dank je.",
                ),
                FeedbackScreenshot(
                    item_id=item_id, media_type="image/png", data=_PNG, size_bytes=len(_PNG), width=1280, height=800
                ),
            ]
        )
    return item_id


async def _feedback_left(environment: Environment) -> dict[uuid.UUID, tuple[bool, int]]:
    """Every item left, with whether it still has its screenshot and how many
    replies it has."""
    async with environment.session_factory() as session:
        items = set(await session.scalars(select(FeedbackItem.id)))
        with_screenshot = set(await session.scalars(select(FeedbackScreenshot.item_id)))
        replies = list(await session.scalars(select(FeedbackReply.item_id)))
    return {item: (item in with_screenshot, replies.count(item)) for item in items}


async def _feedback_rows(environment: Environment) -> tuple[int, int, int]:
    async with environment.session_factory() as session:
        return (
            len(list(await session.scalars(select(FeedbackItem.id)))),
            len(list(await session.scalars(select(FeedbackReply.id)))),
            len(list(await session.scalars(select(FeedbackScreenshot.item_id)))),
        )


def _purged(result: CleanupResult) -> tuple[int, int, int]:
    return result.feedback_resolved_items, result.feedback_screenshots, result.feedback_open_items


class TestFeedbackPurge:
    """Site feedback past its retention goes in the nightly sweep: each term
    in days, 0 keeps, and an item exactly on its term still stays."""

    async def test_feedback_stays_without_a_retention(self, environment: Environment):
        """delete_expired keeps feedback unless it is given a term, as it keeps
        every live version unless it is given a number."""
        now_ = datetime.now(tz=UTC)
        long_ago = now_ - timedelta(days=3650)
        items = {
            await _make_feedback(environment, created_at=long_ago),
            await _make_feedback(environment, created_at=long_ago, status=FeedbackStatus.SEEN),
            await _make_feedback(
                environment, created_at=long_ago, status=FeedbackStatus.RESOLVED, resolved_at=long_ago
            ),
        }

        result = await delete_expired(environment.session_factory, environment.store, now_)

        assert _purged(result) == (0, 0, 0)
        assert await _feedback_left(environment) == dict.fromkeys(items, (True, 1))

    @pytest.mark.parametrize(
        ("age", "goes"), [(timedelta(days=90), False), (timedelta(days=90, seconds=1), True)], ids=["on", "past"]
    )
    async def test_a_resolved_item_goes_once_its_term_since_resolving_has_passed(
        self, environment: Environment, age: timedelta, goes: bool
    ):
        """The term counts from resolving: the item came in long before."""
        now_ = datetime.now(tz=UTC)
        item = await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=1000),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - age,
        )

        result = await delete_expired(
            environment.session_factory, environment.store, now_, feedback_resolved_retention_days=90
        )

        assert _purged(result) == ((1, 0, 0) if goes else (0, 0, 0))
        assert await _feedback_left(environment) == ({} if goes else {item: (True, 1)})

    async def test_a_resolved_item_takes_its_replies_and_screenshot_along(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=200),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - timedelta(days=100),
        )
        assert await _feedback_rows(environment) == (1, 1, 1)

        await delete_expired(environment.session_factory, environment.store, now_, **_RETENTIONS)

        assert await _feedback_rows(environment) == (0, 0, 0)

    async def test_zero_keeps_resolved_items(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        long_ago = now_ - timedelta(days=3650)
        item = await _make_feedback(
            environment, created_at=long_ago, status=FeedbackStatus.RESOLVED, resolved_at=long_ago
        )

        result = await delete_expired(
            environment.session_factory,
            environment.store,
            now_,
            **{**_RETENTIONS, "feedback_resolved_retention_days": 0, "feedback_screenshot_retention_days": 0},
        )

        assert _purged(result) == (0, 0, 0)
        assert await _feedback_left(environment) == {item: (True, 1)}

    @pytest.mark.parametrize(
        ("age", "goes"), [(timedelta(days=30), False), (timedelta(days=30, seconds=1), True)], ids=["on", "past"]
    )
    async def test_the_screenshot_of_a_resolved_item_goes_sooner_than_the_item(
        self, environment: Environment, age: timedelta, goes: bool
    ):
        now_ = datetime.now(tz=UTC)
        item = await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=1000),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - age,
        )

        result = await delete_expired(environment.session_factory, environment.store, now_, **_RETENTIONS)

        assert _purged(result) == ((0, 1, 0) if goes else (0, 0, 0))
        assert await _feedback_left(environment) == {item: (not goes, 1)}

    async def test_zero_keeps_the_screenshots(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        item = await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=100),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - timedelta(days=89),
        )

        result = await delete_expired(
            environment.session_factory,
            environment.store,
            now_,
            **{**_RETENTIONS, "feedback_screenshot_retention_days": 0},
        )

        assert _purged(result) == (0, 0, 0)
        assert await _feedback_left(environment) == {item: (True, 1)}

    @pytest.mark.parametrize("status", [FeedbackStatus.NEW, FeedbackStatus.SEEN])
    async def test_an_item_nobody_resolved_keeps_its_screenshot(self, environment: Environment, status):
        """The screenshot term counts from resolving, and only a resolved item
        has a moment it was resolved."""
        now_ = datetime.now(tz=UTC)
        item = await _make_feedback(environment, created_at=now_ - timedelta(days=364), status=status)

        result = await delete_expired(environment.session_factory, environment.store, now_, **_RETENTIONS)

        assert _purged(result) == (0, 0, 0)
        assert await _feedback_left(environment) == {item: (True, 1)}

    @pytest.mark.parametrize("status", [FeedbackStatus.NEW, FeedbackStatus.SEEN])
    @pytest.mark.parametrize(
        ("age", "goes"), [(timedelta(days=365), False), (timedelta(days=365, seconds=1), True)], ids=["on", "past"]
    )
    async def test_an_open_item_goes_once_its_term_since_coming_in_has_passed(
        self, environment: Environment, status: FeedbackStatus, age: timedelta, goes: bool
    ):
        now_ = datetime.now(tz=UTC)
        item = await _make_feedback(environment, created_at=now_ - age, status=status)

        result = await delete_expired(
            environment.session_factory, environment.store, now_, feedback_open_retention_days=365
        )

        assert _purged(result) == ((0, 0, 1) if goes else (0, 0, 0))
        assert await _feedback_left(environment) == ({} if goes else {item: (True, 1)})

    async def test_a_resolved_item_does_not_count_as_open(self, environment: Environment):
        """It came in ten years ago and was resolved yesterday: its terms run
        from yesterday."""
        now_ = datetime.now(tz=UTC)
        item = await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=3650),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - timedelta(days=1),
        )

        result = await delete_expired(environment.session_factory, environment.store, now_, **_RETENTIONS)

        assert _purged(result) == (0, 0, 0)
        assert await _feedback_left(environment) == {item: (True, 1)}

    async def test_zero_keeps_open_items(self, environment: Environment):
        now_ = datetime.now(tz=UTC)
        item = await _make_feedback(environment, created_at=now_ - timedelta(days=3650))

        result = await delete_expired(
            environment.session_factory,
            environment.store,
            now_,
            **{**_RETENTIONS, "feedback_open_retention_days": 0},
        )

        assert _purged(result) == (0, 0, 0)
        assert await _feedback_left(environment) == {item: (True, 1)}

    async def test_the_purge_says_what_it_took_in_one_log_line_and_writes_no_audit_row(
        self, environment: Environment, caplog
    ):
        now_ = datetime.now(tz=UTC)
        await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=200),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - timedelta(days=100),
        )
        recently_resolved = await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=200),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - timedelta(days=40),
        )
        await _make_feedback(environment, created_at=now_ - timedelta(days=400), status=FeedbackStatus.SEEN)

        with caplog.at_level(logging.INFO, logger="toon.previews.cleanup_job"):
            result = await delete_expired(environment.session_factory, environment.store, now_, **_RETENTIONS)

        assert _purged(result) == (1, 1, 1)
        assert await _feedback_left(environment) == {recently_resolved: (False, 1)}
        lines = [record for record in caplog.records if record.getMessage().startswith("Feedback purge")]
        assert [(record.levelno, record.getMessage()) for record in lines] == [
            (
                logging.INFO,
                "Feedback purge removed 1 resolved items, 1 screenshots of resolved items and 1 open items",
            )
        ]
        async with environment.session_factory() as session:
            assert list(await session.scalars(select(AuditLogEntry))) == []

    async def test_a_content_volume_that_refuses_every_change_does_not_hold_it_up(
        self, environment: Environment, monkeypatch, caplog
    ):
        """A volume remounted read-only fails every step that deletes from it,
        night after night while pages are still served from it. The purge
        touches only the database, so it has run by the time the first of
        those steps fails the sweep."""
        now_ = datetime.now(tz=UTC)
        await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=200),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - timedelta(days=100),
        )
        await _make_feedback(environment, created_at=now_ - timedelta(days=400))
        await _make_preview_version(environment, expires_at=now_ - timedelta(days=1), ref="pr-1")

        def read_only(*_args: object) -> None:
            raise OSError(errno.EROFS, "Read-only file system")

        for step in ("delete_version", "sweep_tmp", "reclaim", "sweep_reclaimed"):
            monkeypatch.setattr(environment.store, step, read_only)

        with caplog.at_level(logging.INFO, logger="toon.previews.cleanup_job"), pytest.raises(OSError) as failed:
            await delete_expired(environment.session_factory, environment.store, now_, **_RETENTIONS)

        assert failed.value.errno == errno.EROFS
        assert await _feedback_left(environment) == {}
        assert "Feedback purge removed 1 resolved items, 0 screenshots of resolved items and 1 open items" in [
            record.getMessage() for record in caplog.records
        ]

    async def test_a_run_with_nothing_to_purge_still_says_so(self, environment: Environment, caplog):
        """The log line is the only trace that the retention runs at all."""
        with caplog.at_level(logging.INFO, logger="toon.previews.cleanup_job"):
            await delete_expired(environment.session_factory, environment.store, datetime.now(tz=UTC), **_RETENTIONS)

        assert "Feedback purge removed 0 resolved items, 0 screenshots of resolved items and 0 open items" in [
            record.getMessage() for record in caplog.records
        ]

    @pytest.mark.parametrize(
        "retention",
        [{"feedback_resolved_retention_days": 90}, {"feedback_screenshot_retention_days": 30}],
        ids=["item", "screenshot"],
    )
    async def test_an_item_opened_again_while_the_purge_waits_keeps_everything(
        self, environment: Environment, retention: dict[str, int]
    ):
        """The site team opens the item again and commits only once the purge
        is blocked on it: the purge must read the item as it is now."""
        now_ = datetime.now(tz=UTC)
        item = await _make_feedback(
            environment,
            created_at=now_ - timedelta(days=200),
            status=FeedbackStatus.RESOLVED,
            resolved_at=now_ - timedelta(days=100),
        )
        commit_gate = asyncio.Event()
        reopen_ready = asyncio.Event()

        async def reopen() -> None:
            async with environment.session_factory() as db:
                def hold_before_commit(_session: object) -> None:
                    reopen_ready.set()
                    await_only(commit_gate.wait())

                event.listen(db.sync_session, "before_commit", hold_before_commit)
                await db.execute(
                    update(FeedbackItem)
                    .where(FeedbackItem.id == item)
                    .values(status=FeedbackStatus.NEW, resolved_at=None, status_changed_at=now_)
                )
                await db.commit()

        reopening = asyncio.create_task(reopen())
        await asyncio.wait_for(reopen_ready.wait(), timeout=10)
        sweep = asyncio.create_task(
            delete_expired(environment.session_factory, environment.store, now_, **retention)
        )
        await _wait_for_a_lock_wait(environment)
        commit_gate.set()
        await reopening
        result = await sweep

        assert _purged(result) == (0, 0, 0)
        assert await _feedback_left(environment) == {item: (True, 1)}
