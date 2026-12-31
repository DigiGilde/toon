"""0014_browser_sessions: the admin and content sessions, sealed.

A copy of the sessions the app holds in memory, so a restart does not sign
everyone out (docs/tdr/0026-browser-sessions-sealed-in-the-database.md). The
downgrade drops the table: whoever is signed in then has to sign in again.

Revision ID: 0014_browser_sessions
Revises: 0013_feedback_notifications
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0014_browser_sessions"
down_revision = "0013_feedback_notifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "browser_sessions",
        sa.Column("id_hash", sa.LargeBinary(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sealed", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("octet_length(id_hash) = 32", name="ck_browser_sessions_id_hash_length"),
    )


def downgrade() -> None:
    op.drop_table("browser_sessions")
