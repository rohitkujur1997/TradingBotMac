"""Add a New York ledger and retire the old scanner strategy in place."""
import json

from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("ny_gold_state", sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("payload", sa.Text, nullable=False))
    op.create_table("ny_gold_event", sa.Column("id", sa.Text, primary_key=True),
                    sa.Column("session", sa.Text, nullable=False), sa.Column("stamp", sa.Integer, nullable=False),
                    sa.Column("payload", sa.Text, nullable=False))
    op.create_index("ix_ny_gold_event_stamp", "ny_gold_event", ["stamp"])
    op.create_table("ny_gold_candle", sa.Column("symbol", sa.Text, primary_key=True),
                    sa.Column("start", sa.Integer, primary_key=True), sa.Column("payload", sa.Text, nullable=False))
    op.create_table("archived_scanner_position", sa.Column("symbol", sa.Text, primary_key=True),
                    sa.Column("interval", sa.Text, nullable=False), sa.Column("payload", sa.Text, nullable=False))
    connection = op.get_bind()
    settings = sa.text("SELECT value FROM settings WHERE key=:key")
    save = sa.text("UPDATE settings SET value=:value WHERE key=:key")
    raw = connection.execute(settings, {"key": "strategy"}).scalar_one_or_none()
    if raw:
        config = json.loads(raw)
        if config.get("indicator") == "GG Shot":
            connection.execute(save, {"key": "scanner_enabled", "value": "false"})
        config = {k: v for k, v in config.items() if not k.startswith("gg_")}
        config["indicator"] = "Binocular"
        connection.execute(save, {"key": "strategy", "value": json.dumps(config)})
    raw = connection.execute(settings, {"key": "telegram"}).scalar_one_or_none()
    if raw:
        config = json.loads(raw)
        scopes = config.get("scoped_events", {})
        old = scopes.pop("gold_asian", None)
        if old is not None:
            scopes.setdefault("gold_asian_reversal", old)
        scopes.pop("gg_shot", None)
        connection.execute(save, {"key": "telegram", "value": json.dumps(config)})
    op.execute("""INSERT INTO archived_scanner_position
        SELECT * FROM paper_position
        WHERE json_array_length(payload, '$.targets')=4 OR json_extract(payload, '$.portfolio_id')='gg_shot'""")
    op.execute("DELETE FROM paper_position WHERE symbol IN (SELECT symbol FROM archived_scanner_position)")
    op.execute("""UPDATE notification_outbox SET status='cancelled'
        WHERE status='pending' AND (scope='gg_shot' OR id LIKE 'gg_paper_order:%' OR id LIKE 'signal:GG Shot:%')""")
    op.execute("UPDATE notification_outbox SET scope='gold_asian_reversal' WHERE scope='gold_asian'")


def downgrade():
    raise RuntimeError("Restore the pre-upgrade SQLite backup to restore archived strategy settings and positions")
