"""Persist native delivery independently of existing Telegram credentials and history."""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE mac_notification (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, scope TEXT NOT NULL,
        message TEXT NOT NULL, route TEXT NOT NULL, created INTEGER NOT NULL,
        updated INTEGER NOT NULL, due INTEGER NOT NULL, critical INTEGER NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending', error TEXT
    )""")
    op.execute("CREATE INDEX mac_notification_dispatch ON mac_notification(status, due)")


def downgrade():
    op.drop_table("mac_notification")
