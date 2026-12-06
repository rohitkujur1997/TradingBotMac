"""Add immutable public FineAlgo scans and changes."""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE finealgo_scan (
        stamp INTEGER PRIMARY KEY, retrieved INTEGER NOT NULL, payload TEXT NOT NULL)""")
    op.execute("""CREATE TABLE finealgo_bot (
        stamp INTEGER NOT NULL REFERENCES finealgo_scan(stamp), bot TEXT NOT NULL,
        timeframe TEXT, payload TEXT NOT NULL, PRIMARY KEY(stamp, bot))""")
    op.execute("""CREATE TABLE finealgo_pair (
        stamp INTEGER NOT NULL, bot TEXT NOT NULL, symbol TEXT NOT NULL,
        payload TEXT NOT NULL, PRIMARY KEY(stamp, bot, symbol),
        FOREIGN KEY(stamp, bot) REFERENCES finealgo_bot(stamp, bot))""")
    op.execute("CREATE INDEX ix_finealgo_pair_history ON finealgo_pair(bot, symbol, stamp DESC)")
    op.execute("""CREATE TABLE finealgo_condition (
        stamp INTEGER NOT NULL, bot TEXT NOT NULL, symbol TEXT NOT NULL, identity TEXT NOT NULL,
        ordinal INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(stamp, bot, symbol, identity),
        FOREIGN KEY(stamp, bot, symbol) REFERENCES finealgo_pair(stamp, bot, symbol))""")
    op.execute("""CREATE TABLE finealgo_event (
        id INTEGER PRIMARY KEY, scan INTEGER REFERENCES finealgo_scan(stamp), observed INTEGER NOT NULL,
        kind TEXT NOT NULL, bot TEXT NOT NULL, symbol TEXT NOT NULL, payload TEXT NOT NULL,
        UNIQUE(scan, kind, bot, symbol))""")
    op.execute("CREATE INDEX ix_finealgo_event_recent ON finealgo_event(COALESCE(scan, observed*1000000) DESC, id DESC)")
    op.execute("""CREATE TABLE finealgo_checkpoint (
        key TEXT PRIMARY KEY, value TEXT NOT NULL)""")


def downgrade():
    raise RuntimeError("Restore a verified backup to preserve FineAlgo scan history")
