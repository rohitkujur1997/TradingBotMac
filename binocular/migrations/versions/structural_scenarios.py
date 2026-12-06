"""Record immutable structural plans and their observed transitions."""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE structural_scenario (
        id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
        role TEXT NOT NULL, created INTEGER NOT NULL, active INTEGER NOT NULL,
        plan TEXT NOT NULL, outcome TEXT NOT NULL)""")
    op.execute("""CREATE UNIQUE INDEX ix_structural_active_role
        ON structural_scenario(symbol,timeframe,role) WHERE active=1""")
    op.execute("""CREATE INDEX ix_structural_scenario_frame
        ON structural_scenario(symbol,timeframe,created DESC)""")
    op.execute("""CREATE TABLE structural_transition (
        id INTEGER PRIMARY KEY, scenario_id TEXT NOT NULL REFERENCES structural_scenario(id),
        stamp INTEGER NOT NULL, payload TEXT NOT NULL)""")
    op.execute("CREATE INDEX ix_structural_transition_scenario ON structural_transition(scenario_id,stamp)")


def downgrade():
    raise RuntimeError("Restore a verified backup to preserve structural scenario history")
