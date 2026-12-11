"""Normalize job status values from the parsing-only worker."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("UPDATE jobs SET status = 'succeeded' WHERE status IN ('completed', 'partial')"))
    op.execute(sa.text("UPDATE documents SET status = 'queued' WHERE status = 'pending'"))


def downgrade() -> None:
    op.execute(sa.text("UPDATE jobs SET status = 'completed' WHERE status = 'succeeded'"))
    op.execute(sa.text("UPDATE documents SET status = 'pending' WHERE status = 'queued'"))
