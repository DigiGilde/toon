"""A session archive in memory, for the tests of what gets stored and when.
The real one, against PostgreSQL, is covered in test_session_archive.py."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from toon.auth.sessions import Session, SessionStore


class RecordingArchive:
    def __init__(self) -> None:
        self.rows: dict[str, Session] = {}
        self.writes = 0
        self.broken = False

    def _touch(self) -> None:
        self.writes += 1
        if self.broken:
            raise ConnectionError("the database is away")

    async def save(self, session: Session) -> None:
        self._touch()
        self.rows[session.id] = session

    async def delete(self, session_id: str) -> None:
        self._touch()
        self.rows.pop(session_id, None)

    async def delete_others(self, session_ids: Iterable[str], *, before: datetime) -> None:
        self._touch()
        known = set(session_ids)
        self.rows = {i: s for i, s in self.rows.items() if i in known or s.created_at >= before}

    async def load(self) -> list[Session]:
        self._touch()
        return list(self.rows.values())


def record_sessions(store: SessionStore) -> RecordingArchive:
    """Gives the store an archive that already holds its sessions."""
    archive = RecordingArchive()
    archive.rows.update(store._sessions)
    store.archive = archive
    return archive
