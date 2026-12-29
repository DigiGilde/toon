"""Pytest fixtures for DB tests: PostgreSQL 16 via testcontainers (Podman
socket) and a test database migrated once, with per-test isolation through a
transaction that is rolled back at the end.

Only tests that explicitly ask for the fixtures below (e.g. test_migrations.py)
start a container; test_config.py and test_constants.py stay untouched.
"""

from __future__ import annotations

import os
import platform
import subprocess
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import parts
import pytest
import pytest_asyncio
import yaml
from alembic.config import Config

from alembic import command

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
DB_URL_VAR = "TOON_DB_URL"
DEV_COMPOSE = Path(__file__).resolve().parents[2] / "dev" / "compose.yml"


def postgres_image() -> str:
    """The postgres image the dev stack pins, so the tests run on the very
    image Dependabot keeps current in dev/compose.yml."""
    compose = yaml.safe_load(DEV_COMPOSE.read_text(encoding="utf-8"))
    image = ((compose.get("services") or {}).get("postgres") or {}).get("image")
    if not isinstance(image, str) or not image:
        raise RuntimeError(f"No postgres service with an image in {DEV_COMPOSE}")
    return image


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    part = os.environ.get(parts.PART_VAR)
    if not part or not collection_path.name.startswith("test_") or collection_path.suffix != ".py":
        return None
    if part not in parts.PARTS:
        raise pytest.UsageError(f"{parts.PART_VAR}={part!r}; expected one of {', '.join(parts.PARTS)}")
    return not parts.runs_in(part, collection_path.name)


def _podman_socket() -> str | None:
    """Finds the Podman socket; respects a DOCKER_HOST that is already set (justfile)."""
    if os.environ.get("DOCKER_HOST"):
        return os.environ["DOCKER_HOST"]

    if platform.system() == "Darwin":
        # macOS has no native Podman daemon: the socket lives in the podman machine.
        path = ""
        try:
            # podman deliberately via PATH, like the justfile does
            result = subprocess.run(
                ["podman", "machine", "inspect", "--format", "{{.ConnectionInfo.PodmanSocket.Path}}"],  # noqa: S607
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            path = result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            path = ""
        if not path:
            path = os.path.expanduser("~/.local/share/containers/podman/machine/podman.sock")
        return f"unix://{path}" if os.path.exists(path) else None

    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", ""), "podman", "podman.sock")
    return f"unix://{path}" if os.path.exists(path) else None


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[object]:
    socket = _podman_socket()
    if socket is None:
        pytest.skip(
            "No Podman socket found for testcontainers. Run 'podman machine "
            "start' (macOS) or point DOCKER_HOST at the Podman socket."
        )

    os.environ.setdefault("DOCKER_HOST", socket)
    # The ryuk cleanup container is not always available or needed under Podman.
    os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

    from testcontainers.community.postgres import PostgresContainer

    # The database is thrown away afterwards, so it need not survive a crash:
    # without the waits for the disk the suite takes a third less time.
    container = PostgresContainer(postgres_image(), driver=None).with_command(
        "postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off"
    )
    try:
        container.start()
    except Exception as error:  # pragma: no cover - depends on the environment
        pytest.skip(f"No container runtime reachable via {socket}: {error}")
        return

    try:
        yield container
    finally:
        container.stop()


@pytest.fixture(scope="session")
def migrated_dsn(postgres_container) -> str:
    """DSN (asyncpg scheme) of the testcontainer database, after a one-off
    'alembic upgrade head'."""
    base_url = postgres_container.get_connection_url(driver=None)
    asyncpg_dsn = base_url.replace("postgresql://", "postgresql+asyncpg://", 1)

    os.environ[DB_URL_VAR] = asyncpg_dsn
    try:
        cfg = Config()
        cfg.set_main_option("script_location", str(ALEMBIC_DIR))
        cfg.set_main_option("version_locations", str(ALEMBIC_DIR / "versions"))
        cfg.set_main_option("path_separator", "os")
        command.upgrade(cfg, "head")
    finally:
        os.environ.pop(DB_URL_VAR, None)

    return asyncpg_dsn


@pytest_asyncio.fixture
async def db_connection(migrated_dsn: str) -> AsyncIterator[asyncpg.Connection]:
    """Asyncpg connection inside a transaction that is rolled back after the
    test, so tests cannot touch each other."""
    dsn = migrated_dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    connection = await asyncpg.connect(dsn)
    transaction = connection.transaction()
    await transaction.start()
    try:
        yield connection
    finally:
        await transaction.rollback()
        await connection.close()


# All data tables, child to parent (CASCADE covers the FK order anyway).
_DATA_TABLES = (
    "audit_log_entries, audit_log_chain_heads, content_viewers, audit_purge_holds, feedback_email_days, "
    "feedback_notice_items, feedback_notices, feedback_webhooks, site_feedback_email, "
    "feedback_screenshots, "
    "feedback_replies, feedback_items, previews, versions, access_keys, invitees, "
    "site_repositories, cli_refresh_tokens, cli_sessions, cli_device_authorizations, site_members, site_slugs, "
    "sites, group_members, group_slugs, groups, members"
)

# The tables whose BEFORE TRUNCATE guard (0001_base, 0010_audit_purge_hold)
# the cleanup switches off.
_TRUNCATE_GUARDED = ("audit_log_entries", "audit_log_chain_heads", "content_viewers", "audit_purge_holds")

# Fixtures that use the migrated test database; when a test asks for one of
# them we clean up beforehand. That way container-free tests (test_config,
# test_constants) still leave the container alone.
_DB_FIXTURES = {"migrated_dsn", "db_connection", "postgres_container"}


@pytest_asyncio.fixture(autouse=True)
async def _clean_db(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    """Empties every data table before each DB test.

    Needed because some tests really commit (audit rows, member rows) through
    their own SQLAlchemy session factories in the session-scoped container;
    those commits would otherwise leak into other test files. The audit tables
    refuse TRUNCATE, so their guards are switched off for this one
    transaction, the way the owner of the schema can; DDL is transactional,
    so no other session ever sees them off.
    """
    if not (_DB_FIXTURES & set(request.fixturenames)):
        yield
        return
    dsn = request.getfixturevalue("migrated_dsn").replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )
    connection = await asyncpg.connect(dsn)
    try:
        async with connection.transaction():
            for table in _TRUNCATE_GUARDED:
                await connection.execute(f"ALTER TABLE {table} DISABLE TRIGGER {table}_no_truncate")
            await connection.execute(f"TRUNCATE {_DATA_TABLES} RESTART IDENTITY CASCADE")
            for table in _TRUNCATE_GUARDED:
                await connection.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_truncate")
    finally:
        await connection.close()
    yield
