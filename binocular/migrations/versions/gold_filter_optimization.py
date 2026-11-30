"""Persist Gold filter optimization jobs and their replay artifacts."""
from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade():
    op.execute("""CREATE TABLE gold_filter_run (
        id TEXT PRIMARY KEY, created INTEGER NOT NULL, status TEXT NOT NULL,
        manifest TEXT NOT NULL, candles BLOB
    )""")
    op.execute("""CREATE TABLE gold_filter_result (
        run_id TEXT NOT NULL REFERENCES gold_filter_run(id) ON DELETE CASCADE,
        combination INTEGER NOT NULL, summary TEXT NOT NULL, replay BLOB NOT NULL,
        PRIMARY KEY (run_id, combination)
    )""")


def downgrade():
    op.execute("DROP TABLE gold_filter_result")
    op.execute("DROP TABLE gold_filter_run")
