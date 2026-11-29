"""Persist the Gold paper account and its append-only execution audit."""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("gold_state", sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("payload", sa.Text, nullable=False))
    op.create_table("gold_event", sa.Column("id", sa.Text, primary_key=True),
                    sa.Column("session", sa.Text, nullable=False),
                    sa.Column("stamp", sa.Integer, nullable=False),
                    sa.Column("payload", sa.Text, nullable=False))
    op.create_table("gold_candle", sa.Column("symbol", sa.Text, primary_key=True),
                    sa.Column("start", sa.Integer, primary_key=True),
                    sa.Column("payload", sa.Text, nullable=False))
    op.create_index("ix_gold_event_stamp", "gold_event", ["stamp"])


def downgrade():
    raise RuntimeError("Downgrading would remove the Gold paper ledger")
