import asyncio
from datetime import datetime, timezone
import json

from binocular.macos_notifications import NativeError, NativePreferences
from binocular.notifications import Notice, NotificationEvent, NotificationService
from binocular.persistence import database_session


class Scanner:
    def __init__(self, database):
        self.database = database

    def load(self, key):
        row = self.database.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def save(self, key, value):
        with self.database:
            self.database.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))


class Bridge:
    def __init__(self, failures=0):
        self.failures = failures
        self.sends = []

    async def invoke(self, command):
        return {"status": "authorized", "identity": "local.binocular.terminal.notifications"}

    async def send(self, *args):
        self.sends.append(args)
        if self.failures:
            self.failures -= 1
            raise NativeError("Temporary bridge failure", retry=True)


def test_channel_preferences_dedup_permissions_and_click(tmp_path):
    now = int(datetime(2026, 11, 28, 12, tzinfo=timezone.utc).timestamp())
    with database_session(tmp_path / "data.sqlite") as connection:
        db = connection.driver_connection
        bridge = Bridge()
        service = NotificationService(Scanner(db), None, None, None, lambda: now, mac_transport=bridge)
        service.mac.configure(NativePreferences(enabled=True, sound=True, scoped_events={
            "gold_asian_reversal": {"signal": False},
        }))
        accepted = NotificationEvent("confirmed", Notice.SIGNAL, "PAPER · Gold New York", now,
                                     scope="gold_ny_breakout")
        filtered = NotificationEvent("filtered", Notice.SIGNAL, "PAPER · Gold Asian", now,
                                     scope="gold_asian_reversal")
        with db:
            assert service.route(accepted, now)
            assert not service.route(accepted, now)
            assert not service.route(filtered, now)
        asyncio.run(service.mac.check())
        asyncio.run(service.mac.deliver_one(now))
        result = service.mac.snapshot()
        assert result["permission"]["identity"] == "local.binocular.terminal.notifications"
        assert result["history"][0]["status"] == "accepted"
        assert service.snapshot()["history"] == []
        assert bridge.sends[0][:4] == ("confirmed", "PAPER · Gold New York", "gold_ny_breakout", True)
        service.mac.navigation_file = tmp_path / "navigation"
        service.mac.navigation_file.write_text(bridge.sends[0][-1])
        assert service.mac.navigation() == {"pane": "Gold New York", "scope": "gold_ny_breakout"}
        assert service.mac.navigation() is None
        service.mac.navigation_file.write_text(json.dumps({"pane": "external", "scope": "system"}))
        assert service.mac.navigation() is None


def test_overnight_delivery_retries_restart_and_connection_grouping(tmp_path):
    now = int(datetime(2026, 11, 28, 20, tzinfo=timezone.utc).timestamp())
    with database_session(tmp_path / "data.sqlite") as connection:
        db = connection.driver_connection
        bridge = Bridge()
        scanner = Scanner(db)
        service = NotificationService(scanner, None, None, None, lambda: now, mac_transport=bridge)
        service.mac.configure(NativePreferences(enabled=True))
        with db:
            assert service.route(NotificationEvent("quiet", Notice.SIGNAL, "PAPER · Signal", now), now)
        asyncio.run(service.mac.deliver_one(now))
        bridge.failures = 1
        with db:
            first = NotificationEvent("connection", Notice.CONNECTION, "BingX lost", now, True)
            assert service.route(first, now)
            assert not service.route(NotificationEvent("another", first.kind, first.text, now, True), now)
        asyncio.run(service.mac.deliver_one(now))
        now += 2
        service = NotificationService(scanner, None, None, None, lambda: now, mac_transport=bridge)
        asyncio.run(service.mac.deliver_one(now))
        history = {row["id"]: row for row in service.mac.snapshot()["history"]}
        assert history["quiet"]["status"] == "accepted"
        assert history["connection"]["status"] == "accepted"
        assert history["connection"]["attempts"] == 2
        with db:
            assert not service.route(NotificationEvent("stale", Notice.OPENED, "PAPER · Entry", now-901), now)


def test_delayed_native_notification_cannot_cross_reset_generation(tmp_path):
    with database_session(tmp_path / "data.sqlite") as connection:
        db = connection.driver_connection
        service = NotificationService(Scanner(db), None, None, None, lambda: 1000, mac_transport=Bridge())
        service.mac.configure(NativePreferences(enabled=True))

        async def scenario():
            service.publish(Notice.SIGNAL, "Old paper signal", "old-generation")
            service.generation += 1
            await asyncio.sleep(0)
            assert not db.execute("SELECT id FROM mac_notification WHERE id='old-generation'").fetchone()
            service.publish(Notice.SIGNAL, "New paper signal", "new-generation")
            await asyncio.sleep(0)
            assert db.execute("SELECT id FROM mac_notification WHERE id='new-generation'").fetchone()

        asyncio.run(scenario())


def test_legacy_quiet_hours_do_not_suppress_overnight_alerts_after_restart(tmp_path):
    now = int(datetime(2026, 11, 28, 20, tzinfo=timezone.utc).timestamp())
    with database_session(tmp_path / "data.sqlite") as connection:
        db = connection.driver_connection
        bridge = Bridge()
        scanner = Scanner(db)
        service = NotificationService(scanner, None, None, None, lambda: now, mac_transport=bridge)
        scanner.save("mac_notifications", json.dumps({"enabled": True, "quiet_start": "22:00", "quiet_end": "07:00"}))
        service = NotificationService(scanner, None, None, None, lambda: now, mac_transport=bridge)
        with db:
            for scope in ("gold_unified", "binocular"):
                assert service.route(NotificationEvent(scope, Notice.SIGNAL, scope, now, scope=scope), now)
        service = NotificationService(scanner, None, None, None, lambda: now, mac_transport=bridge)

        async def deliver():
            await service.mac.deliver_one(now)
            await service.mac.deliver_one(now)

        asyncio.run(deliver())
        history = {row["id"]: row["status"] for row in service.mac.snapshot()["history"]}
        assert history == {"gold_unified": "accepted", "binocular": "accepted"}
        assert {send[0] for send in bridge.sends} == {"gold_unified", "binocular"}


def test_notification_backlogs_are_bounded_and_keep_critical_alerts(tmp_path):
    with database_session(tmp_path / "data.sqlite") as connection:
        db = connection.driver_connection
        service = NotificationService(Scanner(db), None, None, None, lambda: 1000, mac_transport=Bridge())
        service.mac.configure(NativePreferences(enabled=True))
        with db:
            for index in range(260):
                event = NotificationEvent(str(index), Notice.SIGNAL, "Signal", 1000, critical=index == 0)
                service.mac.enqueue(event, 1000)
                service.outbox.enqueue(event, "1234", 1000)
        for table in ("mac_notification", "notification_outbox"):
            assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE status='pending'").fetchone()[0] == 250
            assert db.execute(f"SELECT status FROM {table} WHERE id='0'").fetchone()[0] == "pending"
            assert db.execute(f"SELECT status FROM {table} WHERE id='1'").fetchone()[0] == "expired"
