import asyncio
from datetime import datetime, timezone
import json

from binocular.macos_notifications import MacOSNotificationTransport, NativePreferences
from binocular.notification_formatters import mac_gold_notification, telegram_gold_text
from binocular.notifications import Notice, NotificationPreferences, notice_allowed, paper_notice
from binocular.telegram_transport import TelegramTransport

STAMP = int(datetime(2026, 11, 30, 17, 32, tzinfo=timezone.utc).timestamp() * 1000)


def test_telegram_html_escapes_all_values_and_formats_each_active_profile():
    row = dict(kind="Connection restored", time=STAMP, symbol="Gold <&>", price_precision=3,
               mode="Paper", signal_family="both", open_positions=0, active_sessions=[
                   dict(name="London", local_date="2026-11-30", status="Finalized",
                        levels=dict(vah=3663.682, poc=3659.734, val=3657.666)),
                   dict(name="New York", local_date="2026-11-30", status="Developing",
                        reference=dict(name="Tokyo", local_date="2026-11-30")),
               ])
    calls = []

    class Transport(TelegramTransport):
        async def request(self, token, method, payload):
            calls.append(payload)

    asyncio.run(Transport(None).send(None, "123", telegram_gold_text(row)))
    payload, = calls
    assert payload["parse_mode"] == "HTML"
    assert "<b>🟢 GOLD | CONNECTION RESTORED</b>" in payload["text"]
    assert "Gold &lt;&amp;&gt;" in payload["text"] and "11:02 PM IST" in payload["text"]
    assert "VAH: <b>3663.682</b>\nPOC: <b>3659.734</b>\nVAL: <b>3657.666</b>" in payload["text"]
    assert "New York" in payload["text"] and "Developing" in payload["text"]
    assert "Reference profile: <b>Tokyo" in payload["text"]
    assert "Active sessions: <b>London, New York</b>" in payload["text"]


def test_native_title_subtitle_and_compact_actual_fills():
    row = dict(id="entry", kind="Entry", session_name="New York", family="reversal", side=-1,
               time=STAMP, mode="Paper", fill=3647.05, stop=3653.93, target=3627.73, execution_policy="LEGACY")
    event = paper_notice("unified_gold_event", row)
    assert event.kind == Notice.SHORT_OPENED
    title, subtitle, body = mac_gold_notification(event.details)
    assert title == "🔴 Gold · Short Opened"
    assert subtitle == "New York · Reversal · Paper"
    assert body == "Entry 3647.05\nSL 3653.93 | TP 3627.73"
    assert "Legacy" not in telegram_gold_text(row)
    messages = []

    class Bridge(MacOSNotificationTransport):
        async def invoke(self, command, body=None):
            messages.append(body)
            return {"status": "accepted"}

    link = dict(pane="Unified Gold", notification_title=title, notification_subtitle=subtitle)
    asyncio.run(Bridge().send(event.id, body, event.scope, False, json.dumps(link)))
    assert messages[0]["title"] == title and messages[0]["subtitle"] == subtitle
    assert json.loads(messages[0]["route"]) == {"pane": "Unified Gold"}
    closed = dict(row, kind="Target", side=1, mode="Live", fill=3700, trade_pnl=2.97)
    assert mac_gold_notification(closed)[1:] == (
        "New York · Reversal · Long · Live", "Net P&L +2.97 USDT\nExit 3700.00\nSL 3653.93 | TP 3627.73")
    assert "Live Trading" in telegram_gold_text(closed)


def test_channel_defaults_and_saved_preferences():
    telegram = NotificationPreferences()
    mac = NativePreferences(enabled=True)
    scope = "gold_unified"
    assert not notice_allowed(telegram, Notice.CANDIDATE, scope)
    assert not mac.allows(Notice.CANDIDATE, scope)
    assert not mac.allows(Notice.REJECTED, scope)
    assert mac.allows(Notice.LONG_OPENED, scope) and mac.allows(Notice.TAKE_PROFIT, scope)
    saved = NativePreferences(enabled=True, events={"entry_rejected": True})
    assert NativePreferences.model_validate_json(saved.model_dump_json()).allows(Notice.REJECTED, scope)
