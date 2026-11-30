"""Add the unified Gold paper ledger while preserving legacy history."""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE TABLE unified_gold_state (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    op.execute("""CREATE TABLE unified_gold_event (
        id TEXT PRIMARY KEY, session TEXT NOT NULL, stamp INTEGER NOT NULL, payload TEXT NOT NULL)""")
    op.execute("CREATE INDEX ix_unified_gold_event_stamp ON unified_gold_event(stamp)")
    op.execute("""CREATE TABLE unified_gold_candle (
        symbol TEXT NOT NULL, start INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(symbol, start))""")


def downgrade():
    raise RuntimeError("Restore the database backup to preserve unified Gold paper history")
