"""Local event routing, durable delivery, and read-only Telegram commands."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from enum import StrEnum
import json
import logging
import sqlite3
from time import time as epoch
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .macos_notifications import MacNotificationChannel, RESEARCH_KINDS
from .account import KeychainCredentialError
from .telegram_transport import TelegramError
from .paper import ACTIVE_SCANNER_ORDER
from .persistence import expire_pending_overflow
from .notification_formatters import telegram_gold_text
from .portfolio import GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED

KOLKATA = ZoneInfo("Asia/Kolkata")
MAX_AGE = 2 * 3600
MAX_ATTEMPTS = 5
TRADE_AGE = 15 * 60
log = logging.getLogger(__name__)


class Notice(StrEnum):
    STARTUP = "startup"
    CONNECTION_LOST = "connection_lost"
    CONNECTION_RESTORED = "connection_restored"
    CANDIDATE = "signal_candidate"
    CONFIRMED = "signal_confirmed"
    REJECTED = "entry_rejected"
    PENDING = "entry_pending"
    ENTRY_EXPIRED = "entry_expired"
    LONG_OPENED = "long_opened"
    SHORT_OPENED = "short_opened"
    EARLY_EXIT = "early_exit"
    BREAKEVEN = "breakeven"
    TRAILING_EXIT = "trailing_exit"
    SCANNER = "scanner"
    CONNECTION = "connection"
    SIGNAL = "signal"
    OPENED = "opened"
    CLOSED = "closed"
    STOP_LOSS = "stop_loss"
    TAKE_PROFIT = "take_profit"
    PARTIAL = "partial"
    TRAILING = "trailing"
    DAILY = "daily_summary"
    RISK = "risk"
    MISSING = "missing_data"
    GOLD_SWEEP = "gold_sweep"
    SERVICE = "service_failure"
    GOLD_STARTED = "gold_started"
    GOLD_PROFILE = "gold_profile"
    GOLD_COMPLETED = "gold_completed"
    MARGIN = "margin_warning"
    REPLAY = "replay_completed"
    BACKTEST = "backtest_completed"
    WALK_FORWARD = "walk_forward_completed"
    OPTIMIZATION_FAILED = "optimization_failed"
    TEST = "test"
    COMMAND = "command"
    FINEALGO = "finealgo"


TOGGLES = tuple(kind for kind in Notice if kind not in (Notice.TEST, Notice.COMMAND, Notice.FINEALGO))


@dataclass(frozen=True, slots=True)
class NotificationEvent:
    id: str
    kind: Notice
    text: str
    stamp: int
    critical: bool = False
    scope: str = "system"
    resource: str | None = None
    details: dict | None = None


class NotificationPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = False
    chat_id: str = Field("", pattern=r"^(?:-?[1-9][0-9]{0,15})?$")
    commands_enabled: bool = False
    daily_time: time = time(8)
    scoped_events: dict[str, dict[Notice, bool]] = Field(default_factory=dict)
    events: dict[Notice, bool] = Field(default_factory=lambda: {kind: kind not in RESEARCH_KINDS and kind != Notice.CANDIDATE for kind in TOGGLES})

    @model_validator(mode="before")
    @classmethod
    def discard_legacy_quiet_hours(cls, data):
        if isinstance(data, dict):
            legacy = {"quiet_start", "quiet_end", "quiet_critical", "quiet_gold"}
            return {key: value for key, value in data.items() if key not in legacy}
        return data

    @model_validator(mode="after")
    def validate_preferences(self):
        if (self.enabled and not self.chat_id) or (self.chat_id and abs(int(self.chat_id)) >= 2**52):
            raise ValueError("Enter a valid numeric Telegram chat ID")
        if (self.daily_time.tzinfo or self.daily_time.second or self.daily_time.microsecond):
            raise ValueError("Use local hours and minutes")
        if (not set(self.events).issubset(TOGGLES)
                or not set(self.scoped_events).issubset({"binocular", GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED, "system"})
                or any(not set(group).issubset(TOGGLES) for group in self.scoped_events.values())):
            raise ValueError("Unknown event preference")
        return self


class NotificationOutbox:
    def __init__(self, db):
        self.db = db

    def cursor(self, key):
        row = self.db.execute("SELECT value FROM notification_cursor WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def checkpoint(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO notification_cursor VALUES (?,?)", (key, value))

    def enqueue(self, event, chat, now):
        result = self.db.execute(
            """INSERT OR IGNORE INTO notification_outbox VALUES (?,?,?,?,?,?,?,?,0,'pending',NULL,?)""",
            (event.id, event.kind, telegram_gold_text(event.details) if event.details else event.text, chat, event.stamp, now, now, event.critical, event.scope))
        if result.rowcount:
            expire_pending_overflow(self.db, "notification_outbox", now)
        return result.rowcount == 1

    def due(self, now):
        self.db.execute("""UPDATE notification_outbox SET status='expired', updated=?
                        WHERE status='pending' AND created<?""", (now, now - MAX_AGE))
        return self.db.execute(
            """SELECT id,kind,message,chat_id,created,critical,attempts,scope FROM notification_outbox
               WHERE status='pending' AND due<=? ORDER BY due,rowid LIMIT 1""",
            (now,)).fetchone()

    def update(self, identifier, status, attempts, now, *, delay=0, error=None):
        self.db.execute("""UPDATE notification_outbox SET status=?, attempts=?, updated=?, due=?, error=?
                          WHERE id=? AND status='pending'""",
                        (status, attempts, now, now + delay, error, identifier))

    def cancel_pending(self, now, *, include_tests=True):
        self.db.execute("""UPDATE notification_outbox SET status='cancelled', updated=?
                        WHERE status='pending' AND (? OR kind!='test')""", (now, include_tests))

    def recent(self):
        columns = ("id", "kind", "created", "updated", "attempts", "status", "error", "scope")
        rows = self.db.execute(f"SELECT {','.join(columns)} FROM notification_outbox ORDER BY updated DESC,rowid DESC LIMIT 100")
        return [dict(zip(columns, row)) for row in rows]


def notice_allowed(prefs, kind, scope):
    scoped = prefs.scoped_events.get(scope, {})
    switches = (kind, Notice.CLOSED) if kind in (Notice.STOP_LOSS, Notice.TAKE_PROFIT) else (kind,)
    if kind == Notice.RISK and not prefs.scoped_events.get("system", {}).get(Notice.RISK, True):
        return False
    return all(prefs.events.get(key, key not in RESEARCH_KINDS and key != Notice.CANDIDATE) and scoped.get(key, True) for key in switches)


PAPER_GUARDS = {
    "Daily loss limit reached", "Daily trade limit reached", "Paper drawdown limit reached",
    "Session risk limit", "Daily loss lockout", "Loss cooldown active", "Leverage exceeds the paper limit",
}


def paper_guard(reason, scope, stamp, *, generation="", session=None):
    """Alert once per portfolio guard and ledger day or Gold session."""
    if reason not in PAPER_GUARDS:
        return None
    kind = Notice.MARGIN if reason == "Leverage exceeds the paper limit" else Notice.RISK
    period = session or stamp // 86400
    return kind, f"paper-guard:{generation}:{scope}:{period}:{reason}"


class NotificationService:
    def __init__(self, scanner, gold, transport, keychain, clock=epoch, *, ny=None, mac_transport=None):
        self.scanner, self.gold, self.ny = scanner, gold, ny
        self.outbox = NotificationOutbox(scanner.database)
        self.mac = MacNotificationChannel(scanner, clock, mac_transport)
        self.transport, self.keychain, self.clock = transport, keychain, clock
        self.preferences = NotificationPreferences.model_validate_json(scanner.load("telegram") or "{}")
        self.generation = 0
        self.token = None
        self.token_saved = scanner.load("telegram_token_saved") == "true"
        self.error = None
        self.command_error = None
        self.command_due = 0
        self.started = int(clock())
        self.prune_at = 0
        self.tasks = []
        self.wake = asyncio.Event()
        self.update_lock = asyncio.Lock()
        self.finealgo = None
        with self.outbox.db:
            self.seed_ledgers(only_new=True)
            for table in ("notification_outbox", "mac_notification"):
                self.outbox.db.execute(
                    f"""UPDATE {table} SET status='cancelled',updated=? WHERE status='pending'
                        AND kind IN ('risk','margin_warning') AND message LIKE '% entry blocked · %'
                        AND id NOT LIKE 'paper-guard:%'""", (self.started,))
            self.outbox.db.execute(
                """UPDATE notification_outbox SET status='expired', updated=? WHERE status='pending' AND
                   (created<? OR id IN (SELECT id FROM notification_outbox WHERE status='pending'
                   ORDER BY critical DESC, created DESC, rowid DESC LIMIT -1 OFFSET 25))""",
                (self.started, self.started - TRADE_AGE))

    def seed_ledgers(self, *, only_new=False):
        for table in ("paper_order", "gold_event", "ny_gold_event", "unified_gold_event"):
            if not only_new or self.outbox.cursor(table) is None:
                latest = self.outbox.db.execute(f"SELECT COALESCE(MAX(rowid),0) FROM {table}").fetchone()[0]
                self.outbox.checkpoint(table, latest)

    def snapshot(self):
        return dict(preferences=self.preferences, token_configured=self.token_saved or self.token is not None,
                    error=self.error, command_error=self.command_error, history=self.outbox.recent(),
                    pending=self.outbox.db.execute(
                        "SELECT COUNT(*) FROM notification_outbox WHERE status='pending'").fetchone()[0])

    async def configure(self, preferences, token=None):
        async with self.update_lock:
            if token is not None:
                await self.keychain.write(token)
            now = int(self.clock())
            previous = self.preferences
            with self.outbox.db:
                if token is not None or previous.chat_id != preferences.chat_id:
                    self.outbox.cancel_pending(now)
                    self.outbox.checkpoint("telegram_rate_until", 0)
                elif not preferences.enabled:
                    self.outbox.cancel_pending(now, include_tests=False)
                if not self.mac.prefs.enabled and preferences.enabled and (not previous.enabled or previous.chat_id != preferences.chat_id):
                    self.seed_ledgers()
                if token is not None:
                    self.outbox.checkpoint("telegram_updates", 0)
                    self.outbox.db.execute("INSERT OR REPLACE INTO settings VALUES ('telegram_token_saved','true')")
                if (token is not None or previous.chat_id != preferences.chat_id
                        or not previous.commands_enabled or not previous.enabled):
                    self.outbox.checkpoint("telegram_commands_since", now)
                self.outbox.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                                       ("telegram", preferences.model_dump_json()))
            self.preferences = preferences
            self.token = token or self.token
            self.token_saved |= token is not None
            self.generation += 1
            self.error = self.command_error = None
            self.command_due = 0
            self.wake.set()

    async def credential(self):
        if self.token:
            return self.token
        generation = self.generation
        token = await self.keychain.read()
        if not token:
            raise KeychainCredentialError("Save a Telegram bot token in macOS Keychain")
        if generation == self.generation:
            self.token = token
        return token

    def route(self, event, now):
        native = event.kind != Notice.TEST and self.mac.enqueue(event, now)
        return self.route_telegram(event, now) or native

    def route_telegram(self, event, now):
        prefs = self.preferences
        age_limit = MAX_AGE if event.kind in (Notice.DAILY, Notice.GOLD_STARTED,
                                              Notice.GOLD_PROFILE, Notice.GOLD_COMPLETED) else TRADE_AGE
        if not prefs.chat_id or now - event.stamp >= age_limit:
            return False
        if event.kind != Notice.TEST:
            if not prefs.enabled:
                return False
            if event.kind != Notice.COMMAND and not notice_allowed(prefs, event.kind, event.scope):
                return False
        if event.kind == Notice.CONNECTION and self.outbox.db.execute(
            """SELECT 1 FROM notification_outbox WHERE kind='connection' AND scope=?
               AND message=? AND chat_id=? AND created>? LIMIT 1""",
            (event.scope, event.text, prefs.chat_id, now - 120),
        ).fetchone():
            return False
        return self.outbox.enqueue(event, prefs.chat_id, now)

    def publish(self, kind, text, identifier=None, *, stamp=None, critical=False, scope="system", details=None):
        if not (self.preferences.enabled or self.mac.prefs.enabled):
            return
        now = int(self.clock())
        event = NotificationEvent(identifier or uuid4().hex, kind, text, stamp if stamp is not None else now, critical, scope, details=details)
        # This callback is shared with scanner tasks. Delivery and SQLite writes
        # happen on later event-loop turns and errors never escape to the caller.
        asyncio.get_running_loop().call_soon(self._publish, event, self.generation)

    def _publish(self, event, generation):
        if generation != self.generation:
            return
        try:
            with self.outbox.db:
                now = int(self.clock())
                queued = self.mac.enqueue(event, now)
                queued = self.route_telegram(event, now) or queued
                if queued:
                    self.wake.set()
        except sqlite3.Error:
            log.warning("Could not record a notification event")

    def route_finealgo(self, scope, identifier, texts, now):
        """Route generated HTML through the same durable Telegram outbox."""
        prefs = self.preferences
        if not prefs.enabled or not prefs.chat_id or int(prefs.chat_id) <= 0:
            return False
        queued = False
        for index, text in enumerate(texts):
            kind = Notice.COMMAND if scope == "finealgo_command" else Notice.FINEALGO
            event = NotificationEvent(f"finealgo:{identifier}:{index}", kind, text, now,
                                      scope != "finealgo_report", scope)
            queued = self.outbox.enqueue(event, prefs.chat_id, now) or queued
        if queued:
            self.wake.set()
        return queued

    def test_notification(self, *, text="Binocular Trading Terminal · Telegram test", scope="system", private=False):
        if not self.preferences.chat_id:
            raise ValueError("Save the Telegram chat ID first")
        if private and int(self.preferences.chat_id) <= 0:
            raise ValueError("FineAlgo notifications require a private Telegram chat.")
        now = int(self.clock())
        with self.outbox.db:
            last = self.outbox.cursor("telegram_last_test")
            if last is not None and now < last + 10:
                raise ValueError("Wait ten seconds before queuing another test")
            self.outbox.checkpoint("telegram_last_test", now)
            self.route(NotificationEvent(uuid4().hex, Notice.TEST,
                                         text, now, True, scope), now)
        self.wake.set()

    def start(self):
        self.tasks = [asyncio.create_task(loop()) for loop in (self.collect, self.work, self.poll_commands, self.mac.work)]

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()

    async def collect(self):
        while True:
            try:
                if self.preferences.enabled or self.mac.prefs.enabled:
                    self.capture(int(self.clock()))
            except (sqlite3.Error, ValueError, KeyError, TypeError):
                log.warning("Notification event collection failed")
            await asyncio.sleep(2)

    def capture(self, now):
        with self.outbox.db:
            for table in ("paper_order", "gold_event", "ny_gold_event", "unified_gold_event"):
                previous_cursor = after = self.outbox.cursor(table) or 0
                rows = self.outbox.db.execute(
                    f"SELECT rowid,payload FROM {table} WHERE rowid>? ORDER BY rowid LIMIT 100", (after,))
                for sequence, raw in rows:
                    row = json.loads(raw)
                    if table == "unified_gold_event" and row["kind"] == "Confirmed" and row.get("signal_id"):
                        immediate = self.outbox.db.execute("""SELECT 1 FROM unified_gold_event WHERE stamp=?
                            AND json_extract(payload,'$.signal_id')=?
                            AND json_extract(payload,'$.kind')='Entry skipped' LIMIT 1""",
                            (row["time"], row["signal_id"])).fetchone()
                        if immediate:
                            after = sequence
                            continue
                    event = paper_notice(table, row)
                    if event:
                        self.route(event, now)
                    after = sequence
                if after != previous_cursor:
                    self.outbox.checkpoint(table, after)
            self.gold_session(now, self.gold)
            if self.ny is not None:
                self.gold_session(now, self.ny)
            local = datetime.fromtimestamp(now, KOLKATA)
            scheduled = int(datetime.combine(local.date(), self.preferences.daily_time, KOLKATA).timestamp())
            if self.preferences.enabled and scheduled <= now < scheduled + MAX_AGE and self.preferences.events.get(Notice.DAILY, True):
                previous = local.date() - timedelta(days=1)
                for scope in ("binocular", GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED):
                    if scope != "binocular" and not self.preferences.scoped_events.get(scope, {}).get(Notice.DAILY):
                        continue
                    if not notice_allowed(self.preferences, Notice.DAILY, scope):
                        continue
                    identifier = (f"daily:{local.date()}" if scope == "binocular"
                                  else f"daily:{scope}:{local.date()}")
                    if not self.outbox.db.execute("SELECT 1 FROM notification_outbox WHERE id=?",
                                                  (identifier,)).fetchone():
                        self.route_telegram(NotificationEvent(identifier, Notice.DAILY,
                                                              self.summary(previous, portfolio=scope), scheduled,
                                                              scope=scope), now)
            native_time = int(datetime.combine(local.date(), self.mac.prefs.daily_time, KOLKATA).timestamp())
            if self.mac.prefs.enabled and native_time <= now < native_time + TRADE_AGE:
                for scope in ("binocular", GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED):
                    identifier = f"daily:{scope}:{local.date()}"
                    if self.mac.prefs.allows(Notice.DAILY, scope) and not self.outbox.db.execute(
                        "SELECT 1 FROM mac_notification WHERE id=?", (identifier,)
                    ).fetchone():
                        self.mac.enqueue(NotificationEvent(identifier, Notice.DAILY,
                            self.summary(local.date() - timedelta(days=1), portfolio=scope), native_time, scope=scope), now)
        self.wake.set()

    def gold_session(self, now, gold):
        if not gold.enabled or self.scanner.stop:
            return
        config = gold.effective_config(now * 1000)
        day = config.local(now * 1000).date()
        portfolio = getattr(gold, "portfolio", GOLD_ASIAN)
        label = getattr(gold, "label", "Gold Asian")
        scope = f"{portfolio}:{config.symbol}:{day}"
        checkpoint = gold.checkpoint
        current = checkpoint.get("session") == day.isoformat()
        try:
            bounds = config.bounds(day)
            start, _, _, end = (stamp // 1000 for stamp in bounds)
            profile_end = config.evaluation_start(bounds) // 1000
        except ValueError:
            self.route(NotificationEvent(f"{scope}:skipped", Notice.MISSING,
                                         f"PAPER · {label} session {day} skipped because a local boundary falls in a DST transition.",
                                         now, scope=portfolio), now)
            return
        if start <= now < end and start >= self.started - MAX_AGE:
            self.route(NotificationEvent(f"{scope}:start", Notice.GOLD_STARTED,
                                         f"PAPER · {label} session started for {day} ({config.timezone}).",
                                         start, scope=portfolio), now)
        if current and checkpoint.get("levels") and now >= profile_end:
            levels = checkpoint["levels"]
            text = (f"PAPER · {label} OHLCV-estimated profile finalized\n"
                    f"VAH {levels['vah']:g} · VAL {levels['val']:g} · POC {levels['poc']:g}")
            self.route(NotificationEvent(f"{scope}:profile", Notice.GOLD_PROFILE, text, profile_end, scope=portfolio), now)
        if end + 75 <= now < end + MAX_AGE:
            complete = current and checkpoint.get("levels") and checkpoint["cursor"] >= end * 1000
            kind = Notice.GOLD_COMPLETED if complete else Notice.MISSING
            message = "completed" if complete else "ended with incomplete market data or an unavailable profile"
            text = f"PAPER · {label} session {day} {message}."
            if complete:
                text += f" Trades {checkpoint.get('trades', 0)} · realized {checkpoint.get('daily', 0):+.2f} USDT"
            self.route(NotificationEvent(f"{scope}:{kind}", kind, text, end, scope=portfolio), now)
        if getattr(gold, "error", None) and "missing completed" in gold.error:
            self.route(NotificationEvent(f"{scope}:gap", Notice.MISSING,
                                         f"PAPER · {label} is waiting for a missing completed candle.", now, scope=portfolio), now)

    def summary(self, day=None, *, portfolio=None):
        if day is None:
            label, condition, bounds = "Cumulative performance", "1=1", ()
        else:
            start = int(datetime.combine(day, time(), KOLKATA).timestamp() * 1000)
            end = int(datetime.combine(day + timedelta(days=1), time(), KOLKATA).timestamp() * 1000)
            condition, bounds = "CAST(json_extract(payload,'$.time') AS INTEGER)>=? AND CAST(json_extract(payload,'$.time') AS INTEGER)<?", (start, end)
            label = f"Trading summary {day} (Asia/Kolkata)"
        db = self.outbox.db
        accounts = (("binocular", "Binocular", "paper_order", "pnl"),
                    (GOLD_ASIAN, "Gold Asian", "gold_event", "json_extract(payload,'$.pnl')"),
                    (GOLD_NY, "Gold New York", "ny_gold_event", "json_extract(payload,'$.pnl')"),
                    (GOLD_UNIFIED, "Unified Gold", "unified_gold_event", "json_extract(payload,'$.pnl')"))
        rows = [f"PAPER · {label}"]
        for scope, name, table, amount in accounts:
            if portfolio is None or scope == portfolio:
                where = f"({condition})"
                if scope == "binocular":
                    where += f" AND {ACTIVE_SCANNER_ORDER}"
                realized = db.execute(f"SELECT COALESCE(SUM({amount}),0) FROM {table} WHERE {where}",
                                      bounds).fetchone()[0]
                rows.append(f"{name} realized {realized:+.2f} USDT")
        return "\n".join(rows)

    def command_reply(self, command):
        if command == "/help":
            base = "Read-only commands\n/status /positions /today /performance /help"
            if self.finealgo and int(self.preferences.chat_id or 0) > 0:
                base += "\nFineAlgo\n/finealgo /bots /gold /btc /crypto /running /changes /health /mute /unmute"
            return base
        if command == "/status":
            status = [f"Scanner: {self.scanner.status} ({self.scanner.mode})"]
            for name, runtime in (("Gold Asian", self.gold), ("Gold New York", self.ny)):
                if runtime:
                    status.append(f"{name} PAPER worker: {'enabled' if runtime.enabled else 'paused'}")
            return "\n".join(status)
        if command == "/positions":
            rows = [f"{row['symbol']} {row['interval']} {'LONG' if row['side'] == 1 else 'SHORT'} · {row['quantity']:g}"
                    for row in self.scanner.paper.positions()]
            for name, runtime in (("Gold Asian", self.gold), ("Gold New York", self.ny)):
                gold = runtime.checkpoint.get("position") if runtime else None
                if gold:
                    rows.append(f"{name} {'LONG' if gold['side'] == 1 else 'SHORT'} · {gold['quantity']:g}")
            return "PAPER · Positions\n" + ("\n".join(rows) if rows else "No open positions")
        if command == "/today":
            return self.summary(datetime.fromtimestamp(self.clock(), KOLKATA).date())
        if command == "/performance":
            return self.summary()
        return None

    def accept_updates(self, updates, now):
        prefs = self.preferences
        if not (prefs.enabled and prefs.commands_enabled):
            return
        with self.outbox.db:
            offset = self.outbox.cursor("telegram_updates") or 0
            since = max(self.outbox.cursor("telegram_commands_since") or 0, now - 120)
            for update in sorted((row for row in updates if isinstance(row, dict)
                                  and type(row.get("update_id")) is int), key=lambda row: row["update_id"]):
                identifier = update["update_id"]
                if identifier < offset:
                    continue
                offset = identifier + 1
                message = update.get("message")
                if not isinstance(message, dict) or type(message.get("date")) is not int:
                    continue
                chat = message.get("chat")
                if not isinstance(chat, dict) or str(chat.get("id")) != prefs.chat_id or message["date"] < since:
                    continue
                text = message.get("text")
                command = text.strip() if isinstance(text, str) else ""
                if self.finealgo and int(prefs.chat_id) > 0:
                    parts = self.finealgo.command(command.lower(), now)
                    if parts is not None:
                        self.route_finealgo("finealgo_command", f"command:{prefs.chat_id}:{identifier}", parts, now)
                        continue
                reply = self.command_reply(command)
                if reply:
                    self.route(NotificationEvent(f"command:{prefs.chat_id}:{identifier}", Notice.COMMAND,
                                                 reply, now, True), now)
            self.outbox.checkpoint("telegram_updates", offset)
        self.wake.set()

    async def poll_commands(self):
        while True:
            now = int(self.clock())
            prefs = self.preferences
            if (prefs.enabled and prefs.commands_enabled and now >= self.command_due
                    and now >= (self.outbox.cursor("telegram_rate_until") or 0)):
                generation = self.generation
                try:
                    token = await self.credential()
                    if generation != self.generation:
                        continue
                    updates = await self.transport.updates(token, self.outbox.cursor("telegram_updates") or 0)
                    if generation == self.generation:
                        self.accept_updates(updates, int(self.clock()))
                        self.command_error = None
                except (TelegramError, KeychainCredentialError) as error:
                    if generation == self.generation:
                        self.command_error = str(error)
                        self.command_due = now + max(30, getattr(error, "retry_after", 0))
                        if getattr(error, "retry_after", 0):
                            with self.outbox.db:
                                self.rate_pause(now + error.retry_after)
                except sqlite3.Error:
                    log.warning("Could not process Telegram command updates")
            await asyncio.sleep(5)

    def rate_pause(self, until):
        self.outbox.checkpoint("telegram_rate_until", max(until, self.outbox.cursor("telegram_rate_until") or 0))

    async def deliver_one(self, now):
        with self.outbox.db:
            if now >= self.prune_at:
                self.outbox.db.execute("DELETE FROM notification_outbox WHERE updated<? AND status!='pending'",
                                       (now - 14 * 86400,))
                self.prune_at = now + 3600
            if now < (self.outbox.cursor("telegram_rate_until") or 0):
                return
            row = self.outbox.due(now)
        if not row:
            return
        identifier, kind, body, chat, created, critical, count, scope = row
        prefs = self.preferences
        generation = self.generation
        if (chat != prefs.chat_id or (kind != Notice.TEST and not prefs.enabled)
                or (kind == Notice.COMMAND and not prefs.commands_enabled)
                or (kind == Notice.FINEALGO and
                    (self.finealgo is None or not self.finealgo.delivery_allowed(scope, now)))
                or (kind in TOGGLES and not notice_allowed(prefs, kind, scope))):
            with self.outbox.db:
                self.outbox.update(identifier, "cancelled", count, now)
            return
        age_limit = MAX_AGE if kind in (Notice.DAILY, Notice.GOLD_STARTED,
                                      Notice.GOLD_PROFILE, Notice.GOLD_COMPLETED) else TRADE_AGE
        if now >= created + age_limit:
            with self.outbox.db:
                self.outbox.update(identifier, "expired", count, now)
            return
        attempts = count + 1
        try:
            token = await self.credential()
            if generation != self.generation:
                return
            if kind == Notice.FINEALGO and not self.finealgo.delivery_allowed(scope, int(self.clock())):
                return
            if scope in {"finealgo_report", "finealgo_event", "finealgo_command"}:
                await self.transport.send_html(token, chat, body)
            else:
                await self.transport.send(token, chat, body)
        except (TelegramError, KeychainCredentialError) as error:
            if generation != self.generation:
                return
            finished = int(self.clock())
            self.error = str(error)
            retry_after = getattr(error, "retry_after", 0)
            delay = max(2 ** attempts, retry_after)
            retry = getattr(error, "retry", False) and attempts < MAX_ATTEMPTS and finished + delay < created + age_limit
            with self.outbox.db:
                if retry_after:
                    self.rate_pause(finished + retry_after)
                self.outbox.update(identifier, "pending" if retry else "failed", attempts, finished,
                                   delay=delay, error=self.error)
        else:
            with self.outbox.db:
                self.outbox.update(identifier, "sent", attempts, int(self.clock()))
            if generation == self.generation:
                self.error = None

    async def work(self):
        while True:
            self.wake.clear()
            try:
                await self.deliver_one(int(self.clock()))
            except sqlite3.Error:
                log.warning("Notification outbox temporarily unavailable")
            # One dispatch per second also keeps a single chat below Bot API burst limits.
            await asyncio.sleep(1)
            try:
                await asyncio.wait_for(self.wake.wait(), 2)
            except TimeoutError:
                pass


def paper_notice(table, row):
    if table == "unified_gold_event" and row.get("execution_eligible") is False:
        return None
    gold = table in ("gold_event", "ny_gold_event", "unified_gold_event")
    if not gold and (len(row.get("targets", ())) == 4 or row.get("portfolio_id") == "gg_shot"):
        return None
    symbol = row.get("symbol", "Gold Asian Session") if gold else f"{row['symbol']} {row['interval']}"
    direction = {1: " LONG", -1: " SHORT"}.get(row.get("side"), "")
    kind = row["kind"] if gold else row["state"]
    price = row.get("fill") if gold else row.get("exit_fill", row.get("fill_price"))
    text = f"PAPER · {symbol}{direction}"
    critical = False
    identifier = f"{table}:{row['id']}"
    scope = {"ny_gold_event": GOLD_NY, "unified_gold_event": GOLD_UNIFIED,
             "gold_event": GOLD_ASIAN}.get(table, "binocular")
    if kind in ("Entry", "LONG", "SHORT"):
        notice, text = Notice.OPENED, f"{text} opened at {price:g}"
    elif kind in ("Stop", "Target", "STOP LOSS", "TARGET HIT", "EARLY EXIT", "Early exit", "REVERSAL"):
        label = {"Stop": "Stop-loss", "STOP LOSS": "Stop-loss", "Target": "Take-profit",
                 "TARGET HIT": "Take-profit", "EARLY EXIT": "Early exit", "Early exit": "Early exit", "REVERSAL": "Reversal"}[kind]
        critical = kind in ("Stop", "STOP LOSS")
        notice = Notice.STOP_LOSS if critical else Notice.TAKE_PROFIT if kind in ("Target", "TARGET HIT") else Notice.CLOSED
        if kind == "Stop" and row.get("protection"):
            label = f"{row['protection']} stop hit"
        text = f"{text} · {label} at {price:g} · realized {row['pnl']:+.2f} USDT"
    elif kind in ("Manual close", "MANUAL CLOSE"):
        notice, text = Notice.CLOSED, f"{text} · manual exit at {price:g} · realized {row['pnl']:+.2f} USDT"
    elif kind in ("Partial", "PARTIAL EXIT"):
        notice, text = Notice.PARTIAL, f"{text} · partial exit at {price:g} · realized {row['pnl']:+.2f} USDT"
    elif kind in ("Trail", "TRAIL STOP"):
        notice, text = Notice.TRAILING, f"{text} · trailing stop updated to {row['stop']:g}"
    elif kind == "Sweep":
        notice, text = Notice.GOLD_SWEEP, f"{text} liquidity sweep at {row['price']:g}"
    elif scope == GOLD_UNIFIED and kind == "Candidate":
        notice = Notice.CANDIDATE
    elif kind == "Confirmed":
        notice, text = Notice.SIGNAL, f"{text} signal confirmed at {row['price']:g}"
    elif scope == GOLD_UNIFIED and kind in ("Entry pending", "Entry expired"):
        notice, text = Notice.SIGNAL, f"{text} · {kind}"
        if kind == "Entry pending" and row.get("signal_id"):
            identifier = f"{scope}:pending:{row['signal_id']}"
        if row.get("reason"):
            text += f" · {row['reason']}"
    elif scope == GOLD_UNIFIED and kind == "Session started":
        notice = Notice.GOLD_STARTED
        action = "joined session" if row.get("joined") else "session started · building opening profile"
        text = f"{text} · {action}"
    elif scope == GOLD_UNIFIED and kind == "Session ended":
        notice, text = Notice.GOLD_COMPLETED, f"{text} · session ended · {row['reason']}"
    elif scope == GOLD_UNIFIED and kind == "Profile invalidated":
        notice, text = Notice.MISSING, f"{text} · profile invalidated · {row['reason']}"
    elif kind == "Entry skipped":
        guard = paper_guard(row.get("reason"), scope, row["time"] // 1000, session=row.get("session"))
        if guard is None:
            if scope != GOLD_UNIFIED or not row.get("reason_code"):
                return None
            notice, text = Notice.SIGNAL, f"{text} · entry rejected · {row['reason']}"
        else:
            notice, identifier = guard
            critical, text = True, f"{text} · paper entries paused · {row['reason']}"
    elif kind == "Daily loss lockout":
        notice, identifier = paper_guard(kind, scope, row["time"] // 1000, session=row["session"])
        critical, text = True, f"{text} · daily loss lockout active"
    elif kind == "Profile frozen":
        if scope != GOLD_UNIFIED:
            return None
        notice, text = Notice.GOLD_PROFILE, f"{text} · {row['session_id'].split(':')[0]} profile frozen"
    elif kind == "Session completed":
        notice, text = Notice.GOLD_COMPLETED, f"{text} · {row['session_id'].split(':')[0]} session completed"
    elif kind == "Profile unavailable":
        notice, text = Notice.MISSING, f"{text} · profile unavailable · {row['reason']}"
    else:
        return None
    if scope == GOLD_UNIFIED:
        notice = {
            "Candidate": Notice.CANDIDATE, "Confirmed": Notice.CONFIRMED,
            "Entry pending": Notice.PENDING, "Entry expired": Notice.ENTRY_EXPIRED,
            "Entry": Notice.LONG_OPENED if row.get("side") == 1 else Notice.SHORT_OPENED,
            "Early exit": Notice.EARLY_EXIT,
        }.get(kind, notice)
        if kind == "Entry skipped" and notice == Notice.SIGNAL:
            notice = Notice.REJECTED
        if kind == "Stop":
            notice = {"Break-even": Notice.BREAKEVEN, "ATR trail": Notice.TRAILING_EXIT}.get(row.get("protection"), notice)
    elif gold:
        label = {GOLD_UNIFIED: "Unified Gold", GOLD_NY: "Gold New York", GOLD_ASIAN: "Gold Asian"}[scope]
        text = text.replace("PAPER · ", f"PAPER · {label} · ", 1)
    return NotificationEvent(identifier, notice, text, row["time"] // 1000, critical, scope, str(row["id"]), row if scope == GOLD_UNIFIED else None)
