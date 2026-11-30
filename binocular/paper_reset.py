"""Explicit, backed-up paper-account reset. Exchange credentials are never accessed."""
import asyncio
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from time import time
from uuid import uuid4

from .persistence import backup_sqlite, verify_sqlite_backup

LEDGERS = ("paper_entry_pending", "paper_position", "paper_order", "gold_state", "gold_event", "gold_candle",
           "ny_gold_state", "ny_gold_event", "ny_gold_candle", "unified_gold_state", "unified_gold_event", "unified_gold_candle", "gg_paper_position",
           "gg_paper_order", "archived_scanner_position")
ORDER_TABLES = ("paper_order", "gold_event", "ny_gold_event", "unified_gold_event", "gg_paper_order")


def snapshot_database(path: Path, ticket: str):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = path.parent / "paper-backups" / f"{stamp}-{ticket}"
    directory.mkdir(mode=0o700, parents=True)
    backup_sqlite(path, directory / path.name)
    depth = path.with_name(path.stem + "-depth.sqlite")
    if depth.is_file():
        backup_sqlite(depth, directory / depth.name)
    return str(directory)


class PaperReset:
    def __init__(self, path, scanner, workers, notifier):
        self.path, self.scanner, self.workers, self.notifier = path, scanner, workers, notifier
        self.db = scanner.database
        self.lock = asyncio.Lock()
        self.pending = None
        self.preparing = False

    @property
    def blocked(self):
        return self.preparing or self.pending is not None

    def status(self):
        row = self.db.execute("""SELECT generation, stamp, backup FROM paper_reset_receipt
                               ORDER BY rowid DESC LIMIT 1""").fetchone()
        last = dict(zip(("generation","stamp","backup"), row)) if row else None
        return dict(prepared=self.pending, last_reset=last)

    async def prepare(self):
        async with self.lock:
            if self.pending:
                return self.status()
            self.preparing = True
            self.notifier.generation += 1
            try:
                await self.notifier.close()
                await self.scanner.pause()
                for worker in self.workers:
                    await worker.close()
                ticket = uuid4().hex
                backup = await asyncio.to_thread(snapshot_database, self.path, ticket)
                self.scanner.save("scanner_enabled", "false")
                for worker in self.workers:
                    worker.apply(worker.config, False)
                counts = {name:self.db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                          for name in LEDGERS}
                self.pending = dict(ticket=ticket, backup=backup, counts=counts)
                return self.status()
            finally:
                self.preparing = False
                if not self.pending:
                    self.notifier.start()

    async def cancel(self):
        async with self.lock:
            if self.pending:
                self.pending = None
                self.notifier.start()
            return self.status()

    async def confirm(self, ticket, phrase):
        async with self.lock:
            row = self.db.execute("""SELECT generation,stamp,backup FROM paper_reset_receipt
                                   WHERE ticket=?""", (ticket,)).fetchone()
            if row:
                return dict(zip(("generation","stamp","backup"), row))
            if not self.pending or ticket != self.pending["ticket"] or phrase != "RESET PAPER":
                raise ValueError("Prepare a backup and type RESET PAPER to confirm")
            try:
                await asyncio.to_thread(verify_sqlite_backup, Path(self.pending["backup"]) / self.path.name)
            except (OSError, ValueError, sqlite3.Error) as error:
                raise ValueError("The prepared SQLite backup could not be verified. Cancel and prepare a new backup.") from error
            now = int(time() * 1000)
            generation = uuid4().hex
            risk = replace(self.scanner.paper.risk, starting_balance=1000)
            configs = [worker.config.model_copy(update={"starting_balance":1000}) for worker in self.workers]
            receipt = dict(generation=generation, stamp=now, backup=self.pending["backup"])
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                for table in LEDGERS:
                    self.db.execute(f"DELETE FROM {table}")
                self.db.executemany("DELETE FROM notification_cursor WHERE key=?", ((key,) for key in ORDER_TABLES))
                self.db.execute("""UPDATE notification_outbox SET status='cancelled', updated=?
                               WHERE status='pending' AND
                               (scope IN ('binocular','gold_asian_reversal','gold_ny_breakout','gold_unified','gg_shot')
                                OR id LIKE 'paper_order:%' OR id LIKE 'gold_event:%' OR id LIKE 'ny_gold_event:%')""",
                                (now // 1000,))
                self.db.execute("""UPDATE mac_notification SET status='cancelled',updated=?
                    WHERE status='pending' AND scope IN ('binocular','gold_asian_reversal','gold_ny_breakout','gold_unified')""",
                                (now // 1000,))
                settings = [("paper_generation", generation), ("paper_reset_floor", str(now)),
                            ("risk", json.dumps(asdict(risk))), ("scanner_enabled","false")]
                for worker, config in zip(self.workers, configs):
                    settings.extend(((worker.settings_key, config.model_dump_json()), (worker.enabled_key,"false")))
                self.db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)", settings)
                self.db.execute("INSERT INTO paper_reset_receipt VALUES (?,?,?,?)",
                                (ticket, generation, now, receipt["backup"]))
            self.scanner.generation = self.scanner.paper.generation = generation
            self.scanner.reset_floor = now
            self.scanner.last_data = None
            self.scanner.paper.risk = risk
            self.scanner.paper.metrics_cache = None
            for cache in (self.scanner.data, self.scanner.engines, self.scanner.watermark,
                          self.scanner.previews, self.scanner.retry_after,self.scanner.rejections):
                cache.clear()
            for worker, config in zip(self.workers, configs):
                worker.generation, worker.reset_floor = generation, now
                worker.config, worker.checkpoint = config, {}
                worker.chart.clear()
                worker.paper.metrics_cache = None
                worker.last_data = worker.heartbeat = worker.error = worker.last_exchange = None
            self.pending = None
            self.notifier.start()
            return receipt
