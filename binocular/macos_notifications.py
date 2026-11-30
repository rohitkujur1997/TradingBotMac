"""Async UserNotifications transport and channel outbox."""
import asyncio
from datetime import time
import json
import os
from pathlib import Path
import sqlite3
import sys

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .notification_formatters import mac_gold_notification
from .persistence import expire_pending_overflow

SUPPORT = Path.home() / "Library/Application Support/BinocularTradingTerminal"
BRIDGE = Path.home() / "Applications/Binocular Notifications.app/Contents/MacOS/BinocularNotificationBridge"
SCOPES = {"system", "binocular", "gold_asian_reversal", "gold_ny_breakout", "gold_unified"}
RESEARCH_KINDS = {"replay_completed", "backtest_completed", "walk_forward_completed", "optimization_failed"}


class NativePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = False
    sound: bool = False
    daily_time: time = time(8)
    events: dict[str, bool] = Field(default_factory=dict)
    scoped_events: dict[str, dict[str, bool]] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def discard_legacy_quiet_hours(cls, data):
        if isinstance(data, dict):
            legacy = {"quiet_start", "quiet_end", "quiet_critical", "quiet_gold"}
            return {key: value for key, value in data.items() if key not in legacy}
        return data

    @model_validator(mode="after")
    def check_scope(self):
        if set(self.scoped_events) - SCOPES or (
            self.daily_time.tzinfo or self.daily_time.second or self.daily_time.microsecond
        ):
            raise ValueError("Use a supported strategy and Asia/Kolkata hours and minutes")
        return self

    def allows(self, kind, scope):
        if kind == "test":
            return True
        events = self.scoped_events.get(scope, {})
        return self.enabled and all(self.events.get(key, key not in {"signal_candidate", "entry_rejected"}) and events.get(key, True) for key in (
            (kind, "closed") if kind in ("stop_loss", "take_profit") else (kind,)))


class NativeError(Exception):
    def __init__(self, message, *, retry=False):
        super().__init__(message)
        self.retry = retry


class MacOSNotificationTransport:
    def __init__(self, executable=None):
        self.executable = Path(executable or os.getenv("BINOCULAR_NOTIFICATION_BRIDGE", BRIDGE))

    async def invoke(self, command, body=None):
        if sys.platform != "darwin" or not self.executable.is_file():
            raise NativeError("Install the Binocular Notifications helper on this Mac")
        try:
            task = await asyncio.create_subprocess_exec(str(self.executable), command,
                        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL)
        except OSError as error:
            raise NativeError("Could not launch the native notification helper", retry=True) from error
        try:
            result, _ = await asyncio.wait_for(task.communicate(
                json.dumps(body).encode() if body else None), 60 if command == "permission" else 6)
        except (TimeoutError, asyncio.CancelledError) as error:
            if task.returncode is None:
                task.kill()
                await task.wait()
            if isinstance(error, asyncio.CancelledError):
                raise
            raise NativeError("Native notification helper timed out", retry=True) from error
        try:
            payload = json.loads(result)
        except (ValueError, UnicodeError) as error:
            raise NativeError("Native notification helper returned an invalid result", retry=True) from error
        if task.returncode:
            raise NativeError(payload.get("error", "Native notification failed"), retry=task.returncode == 1)
        return payload

    async def send(self, identifier, body, scope, sound, route):
        link = json.loads(route)
        title = link.pop("notification_title", "Binocular Trading Terminal")
        subtitle = link.pop("notification_subtitle", "")
        result = await self.invoke("send", dict(id=identifier, title=title, subtitle=subtitle,
                                                body=body, group=scope, sound=sound, route=json.dumps(link)))
        if result.get("status") != "accepted":
            raise NativeError("macOS did not accept the notification", retry=True)


class MacNotificationChannel:
    def __init__(self, scanner, clock, transport=None):
        self.scanner, self.db, self.clock = scanner, scanner.database, clock
        self.transport = transport or MacOSNotificationTransport()
        self.prefs = NativePreferences.model_validate_json(scanner.load("mac_notifications") or "{}")
        self.error = None
        self.permission = {"status": "unchecked"}
        self.prune_at = 0
        self.permission_lock = asyncio.Lock()
        self.navigation_file = SUPPORT / "notification-navigation"
        with self.db:
            self.db.execute("""UPDATE mac_notification SET status='expired',updated=? WHERE status='pending'
                AND (created<=? OR id IN (SELECT id FROM mac_notification WHERE status='pending'
                        ORDER BY critical DESC,created DESC,rowid DESC LIMIT -1 OFFSET 25))""",
                            (int(clock()), int(clock())-900))

    def configure(self, prefs):
        self.scanner.save("mac_notifications", prefs.model_dump_json())
        self.prefs = prefs
        if not prefs.enabled:
            with self.db:
                self.db.execute("UPDATE mac_notification SET status='cancelled',updated=? WHERE status='pending' AND kind!='test'",
                                (int(self.clock()),))

    async def check(self, prompt=False):
        async with self.permission_lock:
            try:
                self.permission = await self.transport.invoke("permission" if prompt else "status")
            except NativeError as error:
                self.permission = {"status": "unavailable", "error": str(error)}

    def snapshot(self):
        columns = ("id", "kind", "scope", "created", "updated", "attempts", "status", "error")
        history = [dict(zip(columns, row)) for row in self.db.execute(
            f"SELECT {','.join(columns)} FROM mac_notification ORDER BY updated DESC,rowid DESC LIMIT 100")]
        return dict(preferences=self.prefs, history=history, permission=self.permission, error=self.error)

    def enqueue(self, event, now):
        if (event.kind == "command" or not self.prefs.allows(event.kind, event.scope)
                or event.stamp < now - 900):
            return False
        route = "Replay" if event.kind in RESEARCH_KINDS else {
            "gold_asian_reversal": "Gold Asian", "gold_ny_breakout": "Gold New York",
            "gold_unified": "Unified Gold", "binocular": "Strategy"}.get(event.scope, "System health")
        if event.kind in ("opened", "closed", "stop_loss", "take_profit", "partial", "trailing"):
            if event.scope == "binocular":
                route = "Order history"
        if event.kind == "service_failure":
            route = "System health"
        if event.kind == "test":
            route = "Notifications"
        link = {"pane": route, "scope": event.scope}
        if event.resource:
            link["resource"] = event.resource
        if event.kind == "connection" and self.db.execute(
                """SELECT 1 FROM mac_notification WHERE kind='connection' AND scope=? AND message=?
                AND created>? LIMIT 1""", (event.scope, event.text, now-120)).fetchone():
            return False
        message = event.text
        if event.details:
            title, subtitle, message = mac_gold_notification(event.details)
            link.update(notification_title=title, notification_subtitle=subtitle)
        result = self.db.execute("""INSERT OR IGNORE INTO mac_notification
                (id,kind,scope,message,route,created,updated,due,critical) VALUES(?,?,?,?,?,?,?,?,?)""",
                (event.id, event.kind, event.scope, message, json.dumps(link), event.stamp, now, now, event.critical))
        if result.rowcount:
            expire_pending_overflow(self.db, "mac_notification", now)
        return result.rowcount == 1

    def navigation(self):
        try:
            with self.navigation_file.open() as handle:
                route = json.loads(handle.read(512))
            self.navigation_file.unlink(missing_ok=True)
        except (OSError, ValueError):
            return None
        if not isinstance(route, dict) or route.get("scope") not in SCOPES:
            return None
        if route.get("pane") not in {"Replay", "Gold Asian", "Gold New York", "Unified Gold", "Strategy",
                                     "System health", "Order history", "Notifications"}:
            return None
        payload = {"pane": route["pane"], "scope": route["scope"]}
        resource = route.get("resource")
        if isinstance(resource, str) and 0 < len(resource) <= 240:
            payload["resource"] = resource
        return payload

    async def deliver_one(self, now):
        with self.db:
            if now >= self.prune_at:
                self.db.execute("DELETE FROM mac_notification WHERE updated<? AND status!='pending'", (now-14*86400,))
                self.prune_at = now + 3600
            row = self.db.execute("""SELECT id,kind,scope,message,route,created,critical,attempts FROM mac_notification
                WHERE status='pending' AND due<=? ORDER BY critical DESC,due,rowid LIMIT 1""", (now,)).fetchone()
        if not row:
            return
        identifier, kind, scope, message, route, created, critical, attempts = row
        error = None
        delay = 0
        if created <= now - 900:
            status = "expired"
        elif not self.prefs.allows(kind, scope):
            status = "cancelled"
        else:
            attempts += 1
            try:
                await self.transport.send(identifier, message, scope, self.prefs.sound, route)
            except NativeError as failure:
                self.error = error = str(failure)
                delay = 2 ** attempts
                status = "pending" if failure.retry and attempts < 4 else "failed"
            else:
                self.error = None
                status = "accepted"
        with self.db:
            finished = int(self.clock())
            self.db.execute("""UPDATE mac_notification SET status=?,attempts=?,updated=?,due=?,error=?
                WHERE id=? AND status='pending'""", (status, attempts, finished, finished+delay, error, identifier))

    async def work(self):
        while True:
            try:
                await self.deliver_one(int(self.clock()))
            except sqlite3.Error:
                self.error = "Native outbox temporarily unavailable"
            await asyncio.sleep(2)
