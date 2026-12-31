"""The stored copy of the browser sessions, so a restart keeps them.

`SessionStore` in memory decides who is signed in; the table
`browser_sessions` only follows it and is read once, at startup. That takes
one process: a second one on the same database would drop the rows of the
first.

A row is worth nothing on its own. The id is stored as its SHA-256, and the
session itself, refresh token included, is sealed with AES-256-GCM. The key is
HKDF-SHA256 over TOON_SESSION_SECRET with an info string of its own, so
replacing that secret ends every session. The associated data holds the hash
of the id, so a sealed session moved to another row does not open there.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager, suppress
from dataclasses import fields
from datetime import datetime
from typing import TYPE_CHECKING

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import LargeBinary, all_, delete, literal, select
from sqlalchemy.dialects.postgresql import ARRAY, insert

from toon.auth.sessions import Session, SessionKind
from toon.models.sessions import BrowserSession

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from toon.auth.sessions import SessionStore

_logger = logging.getLogger(__name__)

# How often the table is brought in line with memory: what a failed write left
# behind, and the rows of sessions that are over.
RECONCILE_INTERVAL_S = 60.0
# What startup and shutdown spend on the database at most.
_EDGE_TIMEOUT_S = 10.0

_KEY_INFO = b"toon-browser-sessions-v1"
_AAD_PREFIX = b"toon-browser-session-v1"
_NONCE_LENGTH = 12

_FIELDS = frozenset(field.name for field in fields(Session))
_MOMENTS = ("created_at", "checked_at", "recheck_not_before")
_SETS = ("content_sites", "feedback_sites")


def _id_hash(session_id: str) -> bytes:
    # No salt and no slow hash: the id is 256 random bits.
    return hashlib.sha256(session_id.encode("utf-8")).digest()


def _to_json(session: Session) -> bytes:
    values = {name: getattr(session, name) for name in _FIELDS}
    for name in _MOMENTS:
        values[name] = values[name] and values[name].isoformat()
    for name in _SETS:
        values[name] = sorted(values[name])
    return json.dumps(values).encode("utf-8")


def _from_json(plaintext: bytes) -> Session:
    """Raises ValueError for a session with other fields than this version
    has: a default for a missing one could widen what the session may do."""
    values = json.loads(plaintext)
    if values.keys() != _FIELDS:
        raise ValueError("a stored session with other fields")
    for name in _MOMENTS:
        values[name] = values[name] and datetime.fromisoformat(values[name])
    for name in _SETS:
        values[name] = frozenset(values[name])
    values["kind"] = SessionKind(values["kind"])
    return Session(**values)


class SessionArchive:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], secret: str) -> None:
        self._session_factory = session_factory
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_KEY_INFO).derive(secret.encode("utf-8"))
        self._cipher = AESGCM(key)

    async def save(self, session: Session) -> None:
        id_hash = _id_hash(session.id)
        nonce = os.urandom(_NONCE_LENGTH)
        sealed = nonce + self._cipher.encrypt(nonce, _to_json(session), _AAD_PREFIX + id_hash)
        statement = insert(BrowserSession).values(id_hash=id_hash, created_at=session.created_at, sealed=sealed)
        async with self._session_factory.begin() as db:
            await db.execute(
                statement.on_conflict_do_update(index_elements=["id_hash"], set_={"sealed": statement.excluded.sealed})
            )

    async def delete(self, session_id: str) -> None:
        async with self._session_factory.begin() as db:
            await db.execute(delete(BrowserSession).where(BrowserSession.id_hash == _id_hash(session_id)))

    async def delete_others(self, session_ids: Iterable[str], *, before: datetime) -> None:
        """Deletes every row from before `before` that is none of these."""
        # One array and not a list of parameters, of which PostgreSQL takes 65535.
        known = literal([_id_hash(session_id) for session_id in session_ids], ARRAY(LargeBinary))
        async with self._session_factory.begin() as db:
            await db.execute(
                delete(BrowserSession).where(
                    BrowserSession.created_at < before, BrowserSession.id_hash != all_(known)
                )
            )

    async def load(self) -> list[Session]:
        """Every session that opens. One sealed with another secret, by a
        version with other fields, or tampered with is left out."""
        async with self._session_factory() as db:
            rows = (await db.execute(select(BrowserSession.id_hash, BrowserSession.sealed))).all()
        opened = [self._open(id_hash, sealed) for id_hash, sealed in rows]
        found = [session for session in opened if session is not None]
        if len(found) < len(rows):
            _logger.warning("%d stored session(s) could not be opened and ended", len(rows) - len(found))
        return found

    def _open(self, id_hash: bytes, sealed: bytes) -> Session | None:
        nonce, ciphertext = sealed[:_NONCE_LENGTH], sealed[_NONCE_LENGTH:]
        try:
            return _from_json(self._cipher.decrypt(nonce, ciphertext, _AAD_PREFIX + id_hash))
        except (InvalidTag, ValueError):
            return None


async def _reconcile(store: SessionStore) -> None:
    try:
        await store.reconcile()
    except Exception:
        _logger.exception("Bringing the stored sessions in line failed, the next round tries again")


async def _reconcile_every(store: SessionStore, interval: float) -> None:
    while True:
        await _reconcile(store)
        await asyncio.sleep(interval)


@asynccontextmanager
async def session_archive_job(store: SessionStore) -> AsyncGenerator[asyncio.Task]:
    """Reads the stored sessions back, then keeps the table in line with the
    store until the lifespan of main.py ends."""
    try:
        async with asyncio.timeout(_EDGE_TIMEOUT_S):
            await store.restore()
    except Exception:
        # The first round, right after this, deletes the rows that were not
        # read. Left alone, they would come back at a later start, also after
        # their owner signed out.
        _logger.exception("Reading the stored sessions failed: everyone has to sign in again")
    task = asyncio.create_task(_reconcile_every(store, RECONCILE_INTERVAL_S))
    try:
        yield task
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        with suppress(TimeoutError):
            async with asyncio.timeout(_EDGE_TIMEOUT_S):
                await _reconcile(store)


__all__ = ["RECONCILE_INTERVAL_S", "SessionArchive", "session_archive_job"]
