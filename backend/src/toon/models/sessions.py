"""The stored copy of a browser session (auth/session_archive.py)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, LargeBinary
from sqlalchemy.orm import Mapped, mapped_column

from toon.models.base import Base


class BrowserSession(Base):
    """One admin or content session, sealed. The row names nobody: everything
    about the person is in `sealed`, and `id_hash` is the SHA-256 of an id
    that only the visitor's cookie carries."""

    __tablename__ = "browser_sessions"

    id_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = (CheckConstraint("octet_length(id_hash) = 32", name="ck_browser_sessions_id_hash_length"),)
