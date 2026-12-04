"""Persist independent, immutable Gold strategy revisions."""
from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade():
    op.execute("CREATE INDEX gold_result_training_net ON gold_filter_result (run_id,json_extract(summary,'$.train.net'))")
    op.execute("CREATE INDEX gold_result_validation_net ON gold_filter_result (run_id,json_extract(summary,'$.validation.net'))")
    op.execute("""CREATE TABLE gold_preset (
        id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
        description TEXT NOT NULL, created INTEGER NOT NULL, modified INTEGER NOT NULL,
        archived INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL
    )""")
    op.execute("""CREATE TABLE gold_preset_revision (
        preset_id TEXT NOT NULL REFERENCES gold_preset(id), revision INTEGER NOT NULL,
        created INTEGER NOT NULL, configuration_hash TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY (preset_id, revision)
    )""")
    op.execute("""CREATE TABLE gold_consensus_holdout (
        run_id TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
        created INTEGER NOT NULL, report TEXT, PRIMARY KEY (run_id,start,end)
    )""")


def downgrade():
    op.execute("DROP INDEX gold_result_validation_net")
    op.execute("DROP INDEX gold_result_training_net")
    op.execute("DROP TABLE gold_consensus_holdout")
    op.execute("DROP TABLE gold_preset_revision")
    op.execute("DROP TABLE gold_preset")
