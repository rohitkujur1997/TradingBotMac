import asyncio
from datetime import datetime
import json
import logging
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
import pytest

from binocular.api import Scanner, app
from binocular.notifications import KOLKATA, Notice, NotificationEvent, NotificationPreferences, NotificationService
from binocular.persistence import database_session
from binocular.telegram_transport import TelegramError, TelegramTransport

TOKEN = "1234:synthetic-Test"
CHAT = "555"
NOW = int(datetime(2026, 11, 25, 12, tzinfo=KOLKATA).timestamp())


class Keychain:
    def __init__(self):
        self.token = None

    async def write(self, token):
        self.token = token

    async def read(self):
        return self.token


def service(db, transport, keychain, clock=lambda: NOW):
    scanner = Scanner(None, db)
    gold = SimpleNamespace(enabled=False, checkpoint={})
    return NotificationService(scanner, gold, transport, keychain, clock)


def preferences(**values):
    return NotificationPreferences(**{"enabled": True, "chat_id": CHAT, **values})


def events(notifier):
    return {item["id"]: item for item in notifier.outbox.recent()}


@pytest.mark.parametrize(
    ("status", "body", "headers", "retry", "delay", "description"),
    [(200, {"ok": True, "result": {"message_id": 1}}, {}, None, 0, ""),
     (429, {"ok": False, "parameters": {"retry_after": 19}}, {"Retry-After": "25"}, True, 25, "rate limit"),
     (200, {"ok": False, "error_code": 429, "parameters": {"retry_after": 3}}, {}, True, 3, "rate limit"),
     (401, {"ok": False, "description": TOKEN}, {}, False, 0, "rejected the bot token"),
     (403, {"ok": False, "description": TOKEN}, {}, False, 0, "chat ID"),
     (502, {}, {}, True, 0, "unavailable")],
)
def test_transport_sanitizes_responses(caplog, status, body, headers, retry, delay, description):
    caplog.set_level(logging.INFO, logger="httpx")

    def respond(request):
        assert request.url.path.endswith("/sendMessage")
        assert json.loads(request.content)["chat_id"] == int(CHAT)
        return httpx.Response(status, json=body, headers=headers)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            transport = TelegramTransport(client)
            if retry is None:
                await transport.send(TOKEN, CHAT, "test")
            else:
                with pytest.raises(TelegramError) as error:
                    await transport.send(TOKEN, CHAT, "test")
                assert error.value.retry is retry
                assert error.value.retry_after == delay
                assert description in str(error.value)
                assert TOKEN not in str(error.value)

    asyncio.run(run())
    assert TOKEN not in caplog.text


def test_retry_restart_rate_limits_and_dedup(tmp_path):
    path = tmp_path / "settings.sqlite"
    now = NOW
    calls = []
    keychain = Keychain()

    def respond(request):
        calls.append(json.loads(request.content)["text"])
        if len(calls) == 1:
            raise httpx.ReadTimeout(f"simulated timeout for {request.url}", request=request)
        if len(calls) == 2:
            return httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 20}})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    async def run():
        nonlocal now
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            transport = TelegramTransport(client)
            with database_session(path) as database:
                notify = service(database.driver_connection, transport, keychain, lambda: now)
                await notify.configure(preferences(), TOKEN)
                event = NotificationEvent("one", Notice.OPENED, "PAPER · first", now)
                with notify.outbox.db:
                    assert notify.route(event, now)
                    assert not notify.route(event, now)
                await notify.deliver_one(now)
                assert events(notify)["one"]["status"] == "pending"
                assert events(notify)["one"]["error"] == "Telegram request timed out"
            now += 2
            with database_session(path) as database:
                notify = service(database.driver_connection, transport, keychain, lambda: now)
                assert notify.snapshot()["token_configured"]
                await notify.deliver_one(now)
                assert events(notify)["one"]["attempts"] == 2
                with notify.outbox.db:
                    assert notify.route(NotificationEvent("two", Notice.CLOSED, "PAPER · second", now), now)
                await notify.deliver_one(now)
                assert len(calls) == 2
                now += 20
                await notify.deliver_one(now)
                await notify.deliver_one(now)
                assert all(row["status"] == "sent" for row in events(notify).values())
                assert events(notify)["one"]["attempts"] == 3
                assert TOKEN not in str(notify.snapshot())
                assert TOKEN not in str(list(notify.outbox.db.execute("SELECT * FROM settings")))

    asyncio.run(run())


def test_legacy_quiet_hours_do_not_suppress_alerts_and_stale_events_expire(tmp_path):
    path = tmp_path / "settings.sqlite"
    now = NOW
    sent = []

    class Transport:
        async def send(self, token, chat, text):
            sent.append(text)

    async def run():
        nonlocal now
        with database_session(path) as database:
            notify = service(database.driver_connection, Transport(), Keychain(), lambda: now)
            await notify.configure(preferences(quiet_start="11:00", quiet_end="13:00", events={Notice.SIGNAL: False}), TOKEN)
            with notify.outbox.db:
                assert not notify.route(NotificationEvent("off", Notice.SIGNAL, "signal", now), now)
                assert notify.route(NotificationEvent("quiet", Notice.OPENED, "opened", now), now)
                assert notify.route(NotificationEvent("critical", Notice.RISK, "risk", now, True), now)
                assert notify.route(NotificationEvent("restart", Notice.TEST, "old test", now + 1, True), now + 1)
            await notify.deliver_one(now)
            await notify.deliver_one(now)
            assert sent == ["opened", "risk"]
            assert events(notify)["quiet"]["status"] == "sent"
        now += 1000
        with database_session(path) as database:
            notify = service(database.driver_connection, Transport(), Keychain(), lambda: now)
            assert events(notify)["restart"]["status"] == "expired"

    asyncio.run(run())


def test_invalid_credentials_are_terminal(tmp_path):
    class Transport:
        async def send(self, token, chat, text):
            raise TelegramError("Telegram rejected the bot token")

    async def run():
        with database_session(tmp_path / "settings.sqlite") as database:
            notify = service(database.driver_connection, Transport(), Keychain())
            await notify.configure(preferences(), TOKEN)
            notify.test_notification()
            await notify.deliver_one(NOW)
            row = next(iter(events(notify).values()))
            assert row["status"] == "failed" and row["attempts"] == 1
            assert "rejected" in notify.snapshot()["error"]

    asyncio.run(run())


def test_commands_require_exact_chat_and_are_read_only(tmp_path):
    def update(identifier, chat, text, stamp=NOW):
        return {"update_id": identifier, "message": {"date": stamp, "chat": {"id": chat}, "text": text}}

    async def run():
        with database_session(tmp_path / "settings.sqlite") as database:
            notify = service(database.driver_connection, None, Keychain())
            await notify.configure(preferences(), TOKEN)
            notify.accept_updates([update(1, int(CHAT), "/help")], NOW)
            assert not events(notify)
            await notify.configure(preferences(commands_enabled=True))
            batch = [update(10, int(CHAT) + 1, "/positions"), update(11, int(CHAT), "/pause"),
                     update(12, int(CHAT), "/performance", NOW - 121), update(13, int(CHAT), "/positions")]
            notify.accept_updates(batch, NOW)
            notify.accept_updates(batch, NOW)
            assert set(events(notify)) == {f"command:{CHAT}:13"}
            assert notify.outbox.cursor("telegram_updates") == 14
            assert notify.scanner.status == "Paused"
            await notify.configure(preferences(chat_id="777", commands_enabled=True))
            assert events(notify)[f"command:{CHAT}:13"]["status"] == "cancelled"

    asyncio.run(run())


def test_gold_and_legacy_ledger_delivery_source_checkpoint(tmp_path):
    async def run():
        with database_session(tmp_path / "settings.sqlite") as database:
            notify = service(database.driver_connection, None, Keychain())
            await notify.configure(preferences(), TOKEN)
            legacy = dict(id="legacy", state="LONG", side=1, fill_price=2100, time=NOW * 1000,
                          symbol="XAU-USDT", interval="5m")
            kinds = {
                "Confirmed": {"price": 2000}, "Entry": {"fill": 1999},
                "Stop": {"fill": 1980, "pnl": -4}, "Target": {"fill": 2010, "pnl": 3},
                "Partial": {"fill": 2020, "pnl": 2}, "Trail": {"stop": 1990},
                "Entry skipped": {"reason": "Session risk limit"},
                "Profile unavailable": {"reason": "Incomplete volume profile"},
            }
            with notify.outbox.db:
                notify.outbox.db.execute("INSERT INTO paper_order VALUES (?,?,?,?)",
                                         ("legacy", 1, 0, json.dumps(legacy)))
                for kind, fields in kinds.items():
                    row = dict(id=kind, kind=kind, time=NOW * 1000, **fields)
                    notify.outbox.db.execute("INSERT INTO gold_event VALUES (?,?,?,?)",
                                             (kind, "session", NOW * 1000, json.dumps(row)))
            notify.capture(NOW)
            notify.capture(NOW)
            assert len(events(notify)) == 9
            assert {row["kind"] for row in events(notify).values()} == {
                Notice.OPENED, Notice.SIGNAL, Notice.STOP_LOSS, Notice.TAKE_PROFIT, Notice.PARTIAL,
                Notice.TRAILING, Notice.RISK, Notice.MISSING,
            }
            assert all(text.startswith("PAPER") for text, in notify.outbox.db.execute(
                "SELECT message FROM notification_outbox"))

    asyncio.run(run())


def test_api_validates_secrets_without_echoing_and_starts_disabled(tmp_path, monkeypatch):
    from binocular import api

    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "settings.sqlite"))
    monkeypatch.setattr(api, "TelegramKeychain", Keychain)
    with TestClient(app, base_url="http://localhost") as client:
        settings = client.get("/api/telegram").json()
        assert settings["preferences"]["enabled"] is False
        assert not settings["preferences"]["commands_enabled"]
        invalid = client.put("/api/telegram", json={"token": "secret invalid input", "preferences": {}})
        assert invalid.status_code == 422 and "secret invalid input" not in invalid.text
        saved = client.put("/api/telegram", json={"token": TOKEN, "preferences": {"chat_id": CHAT}})
        assert saved.is_success and saved.json()["token_configured"]
        assert TOKEN not in saved.text
        assert client.post("/api/telegram/test", json={}, headers={"Origin": "https://example.com"}).status_code == 403


def test_gold_session_lifecycle_and_once_daily_summary(tmp_path):
    from binocular.gold import GoldConfig

    cfg = GoldConfig()
    start, _, profile_end, end = [stamp // 1000 for stamp in cfg.bounds(datetime.fromtimestamp(NOW, KOLKATA).date())]

    async def run():
        with database_session(tmp_path / "settings.sqlite") as database:
            notify = service(database.driver_connection, None, Keychain(), lambda: start)
            await notify.configure(preferences(quiet_start="00:00", quiet_end="00:00"), TOKEN)
            notify.gold.enabled = True
            notify.gold.effective_config = lambda _: cfg
            notify.capture(start + 1)
            notify.gold.checkpoint = dict(session="2026-11-25", levels={"vah": 2100, "val": 2000, "poc": 2050},
                                          cursor=profile_end * 1000)
            notify.capture(profile_end)
            notify.capture(profile_end + 1)
            daily = int(datetime(2026, 11, 25, 8, tzinfo=KOLKATA).timestamp())
            notify.capture(daily)
            notify.capture(daily + 1)
            notify.gold.checkpoint["cursor"] = end * 1000
            notify.capture(end + 90)
            assert sorted(row["kind"] for row in events(notify).values()) == sorted((
                Notice.GOLD_STARTED, Notice.GOLD_PROFILE, Notice.GOLD_COMPLETED, Notice.DAILY,
            ))

    asyncio.run(run())


def test_scoped_preferences_preserve_event_priority(tmp_path):
    async def run():
        with database_session(tmp_path / "scope.sqlite") as database:
            notify = service(database.driver_connection, None, Keychain())
            await notify.configure(preferences(scoped_events={"binocular":{"signal":False}}), TOKEN)
            with notify.outbox.db:
                assert not notify.route(NotificationEvent("legacy", Notice.SIGNAL, "legacy", NOW,
                                                          scope="binocular"), NOW)
                assert notify.route(NotificationEvent("gold", Notice.SIGNAL, "gold", NOW,
                                                      scope="gold_asian_reversal"), NOW)
            assert notify.outbox.db.execute(
                "SELECT scope,critical FROM notification_outbox WHERE id='gold'").fetchone() == ("gold_asian_reversal", 0)

    asyncio.run(run())


def test_routine_entry_skips_are_local_but_portfolio_guards_deduplicate():
    from binocular.notifications import paper_guard, paper_notice

    row = dict(id="one", time=200_000_000, session="2026-11-29", kind="Entry skipped", symbol="XAU-USDT")
    for reason in ("Position already open for this symbol",
                   "Position size is below the minimum within paper exposure and risk limits",
                   "Invalid stop or nonpositive net reward"):
        assert paper_guard(reason, "binocular", 200_000) is None
        assert paper_notice("ny_gold_event", {**row, "reason": reason}) is None

    first = paper_notice("ny_gold_event", {**row, "reason": "Session risk limit"})
    second = paper_notice("ny_gold_event", {**row, "id": "two", "time": 200_060_000, "reason": "Session risk limit"})
    assert first.id == second.id and first.critical
    assert paper_guard("Daily loss limit reached", "binocular", 200_000) != paper_guard(
        "Daily loss limit reached", "binocular", 300_000)


def test_unified_gold_rejections_and_pending_notifications_are_persistently_deduplicated(tmp_path):
    from binocular.macos_notifications import NativePreferences

    class MockTransport:
        async def send(self, *args):
            return None

    async def run():
        with database_session(tmp_path / "settings.sqlite") as database:
            db = database.driver_connection
            keychain = Keychain()
            notify = service(db, MockTransport(), keychain)
            notify.mac.transport = MockTransport()
            await notify.configure(preferences(), TOKEN)
            notify.mac.configure(NativePreferences(enabled=True))
            stamp = NOW * 1000
            with db:
                for index, (kind, reason) in enumerate((
                    ("Entry pending", "Waiting for valid retest"), ("Entry pending", "Waiting for valid retest"),
                    ("Entry skipped", "The target leaves no positive reward after modeled trading costs"),
                )):
                    row = dict(id=f"audit:{index}", kind=kind, time=stamp, session="2026-11-25",
                               session_name="London", family="reversal", side=-1, signal_id="london-reversal",
                               symbol="NCCOGOLD2USD-USDT", reason=reason,
                               reason_code="NONPOSITIVE_NET_REWARD" if kind=="Entry skipped" else "WAITING_FOR_RETEST")
                    db.execute("INSERT INTO unified_gold_event VALUES (?,?,?,?)",
                               (row["id"], row["session"], stamp, json.dumps(row)))
            notify.capture(NOW)
            await notify.deliver_one(NOW)
            await notify.mac.deliver_one(NOW)
            assert db.execute("SELECT count(*) FROM notification_outbox WHERE status='sent'").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM mac_notification WHERE status='accepted'").fetchone()[0] == 1
            reopened = service(db, None, keychain)
            reopened.capture(NOW)
            for table in ("notification_outbox", "mac_notification"):
                messages = db.execute(f"SELECT message FROM {table} WHERE scope='gold_unified'").fetchall()
                assert len(messages) == (2 if table == "notification_outbox" else 1)
                if table == "notification_outbox":
                    assert any("no positive reward" in text and "London" in text for text, in messages)
                assert all("NONPOSITIVE_NET_REWARD" not in text for text, in messages)
                assert all("opened" not in text for text, in messages)

    asyncio.run(run())
