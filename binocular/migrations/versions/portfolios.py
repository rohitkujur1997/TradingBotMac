"""Give GG Shot its own prospective ledger without rewriting legacy orders."""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("gg_paper_position",
                    sa.Column("symbol", sa.Text, primary_key=True),
                    sa.Column("interval", sa.Text, nullable=False),
                    sa.Column("payload", sa.Text, nullable=False))
    op.create_table("gg_paper_order",
                    sa.Column("id", sa.Text, primary_key=True),
                    sa.Column("day", sa.Integer, nullable=False),
                    sa.Column("pnl", sa.Float, nullable=False),
                    sa.Column("payload", sa.Text, nullable=False))
    op.add_column("notification_outbox", sa.Column("scope", sa.Text, nullable=False, server_default="system"))
    op.execute("""UPDATE notification_outbox SET scope=CASE
        WHEN id LIKE 'gold_event:%' OR id LIKE 'gold:%' THEN 'gold_asian'
        WHEN id LIKE 'paper_order:%' OR id LIKE 'daily:%' OR id LIKE 'signal:%' THEN 'binocular'
        ELSE 'system' END""")
    op.create_index("ix_paper_order_day", "paper_order", ["day"])
    op.create_index("ix_gg_paper_order_day", "gg_paper_order", ["day"])


def downgrade():
    connection = op.get_bind()
    for table in ("gg_paper_order", "gg_paper_position"):
        if connection.execute(sa.text(f"SELECT EXISTS(SELECT 1 FROM {table})")).scalar():
            raise RuntimeError("Export the GG Shot ledger before downgrading")
    op.drop_column("notification_outbox", "scope")
    op.drop_index("ix_paper_order_day", table_name="paper_order")
    op.drop_index("ix_gg_paper_order_day", table_name="gg_paper_order")
    op.drop_table("gg_paper_order")
    op.drop_table("gg_paper_position")
