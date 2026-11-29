"""Store completed research candles independently from paper execution."""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE research_candle (
        symbol TEXT NOT NULL, interval INTEGER NOT NULL, start INTEGER NOT NULL,
        open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
        volume REAL NOT NULL, fetched_at INTEGER NOT NULL, source TEXT NOT NULL,
        PRIMARY KEY (symbol, interval, start)
    ) WITHOUT ROWID""")
    op.execute("""CREATE TABLE research_contract (
        symbol TEXT NOT NULL, observed_day INTEGER NOT NULL, observed_at INTEGER NOT NULL,
        metadata TEXT NOT NULL, PRIMARY KEY (symbol, observed_day)
    ) WITHOUT ROWID""")


def downgrade():
    op.drop_table("research_contract")
    op.drop_table("research_candle")
