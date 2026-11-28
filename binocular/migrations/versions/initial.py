"""Create initial local settings and paper ledger schema."""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("settings", sa.Column("key", sa.Text, primary_key=True),
                    sa.Column("value", sa.Text), if_not_exists=True)
    op.create_table("paper_position", sa.Column("symbol", sa.Text, primary_key=True),
                    sa.Column("interval", sa.Text, nullable=False),
                    sa.Column("payload", sa.Text, nullable=False), if_not_exists=True)
    op.create_table("paper_order", sa.Column("id", sa.Text, primary_key=True),
                    sa.Column("day", sa.Integer, nullable=False),
                    sa.Column("pnl", sa.Float, nullable=False),
                    sa.Column("payload", sa.Text, nullable=False), if_not_exists=True)


def downgrade():
    raise RuntimeError("Downgrading would remove the local ledger")
