"""Persist paper-reset receipts and generation boundaries."""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("paper_reset_receipt",
                    sa.Column("ticket", sa.Text, primary_key=True),
                    sa.Column("generation", sa.Text, nullable=False, unique=True),
                    sa.Column("stamp", sa.Integer, nullable=False),
                    sa.Column("backup", sa.Text, nullable=False))


def downgrade():
    op.drop_table("paper_reset_receipt")
