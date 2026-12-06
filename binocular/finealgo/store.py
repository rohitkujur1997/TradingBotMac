"""SQLite storage and the read-only FineAlgo history interface."""
import json

from .domain import Preferences, ProviderConfiguration, changes


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Store:
    def __init__(self, db):
        self.db = db

    def read(self, key, default=None):
        row = self.db.execute("SELECT value FROM finealgo_checkpoint WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def write(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO finealgo_checkpoint VALUES (?,?)", (key, encode(value)))

    def preferences(self):
        return Preferences.model_validate(self.read("preferences", {}))

    def provider(self):
        return ProviderConfiguration.model_validate(self.read("provider_configuration", {}))

    def snapshot(self, stamp=None):
        if stamp is None:
            row = self.db.execute("SELECT stamp,payload FROM finealgo_scan ORDER BY stamp DESC LIMIT 1").fetchone()
        else:
            row = self.db.execute("SELECT stamp,payload FROM finealgo_scan WHERE stamp=?", (stamp,)).fetchone()
        if row is None:
            return None
        stamp, data = row
        result = json.loads(data)
        bots = {key: dict(json.loads(payload), pairs=[]) for key, payload in self.db.execute(
            "SELECT bot,payload FROM finealgo_bot WHERE stamp=? ORDER BY rowid", (stamp,))}
        for bot, pair in self.pairs_at(stamp):
            bots[bot]["pairs"].append(pair)
        return dict(result, bots=bots)

    def pairs_at(self, stamp):
        checks = {}
        for bot, symbol, payload in self.db.execute(
            "SELECT bot,symbol,payload FROM finealgo_condition WHERE stamp=? ORDER BY ordinal", (stamp,)
        ):
            checks.setdefault((bot, symbol), []).append(json.loads(payload))
        for bot, symbol, payload in self.db.execute(
            "SELECT bot,symbol,payload FROM finealgo_pair WHERE stamp=? ORDER BY rowid", (stamp,)
        ):
            yield bot, dict(json.loads(payload), checks=checks.get((bot, symbol), []))

    def last_pair(self, bot, symbol, before, *, online_only=True):
        row = self.db.execute(
            """SELECT p.stamp,p.payload,s.retrieved FROM finealgo_pair p JOIN finealgo_scan s ON s.stamp=p.stamp
               WHERE p.bot=? AND p.symbol=? AND p.stamp<? AND (NOT ? OR json_extract(s.payload,'$.online')=1)
               ORDER BY p.stamp DESC LIMIT 1""", (bot, symbol, before, online_only)).fetchone()
        return self.pair_row(bot, symbol, row) if row else None

    def pair_row(self, bot, symbol, row):
        stamp, data, retrieved = row
        checks = self.db.execute(
            """SELECT payload FROM finealgo_condition WHERE stamp=? AND bot=? AND symbol=? ORDER BY ordinal""",
            (stamp, bot, symbol))
        return dict(json.loads(data), stamp=stamp, retrieved=retrieved, checks=[json.loads(item[0]) for item in checks])

    def history(self, bot, symbol, start, end, limit=300):
        rows = self.db.execute(
            """SELECT p.stamp,p.payload,s.retrieved FROM finealgo_pair p JOIN finealgo_scan s ON s.stamp=p.stamp
               WHERE p.bot=? AND p.symbol=? AND p.stamp BETWEEN ? AND ?
               ORDER BY p.stamp DESC LIMIT ?""", (bot, symbol, start, end, limit))
        return [self.pair_row(bot, symbol, row) for row in rows]

    def history_page(self, bot, symbol, start, end, before, limit):
        if before is not None:
            end = min(end, before - 1)
        rows = self.history(bot, symbol, start, end, limit + 1)
        has_more = len(rows) > limit
        visible = rows[:limit]
        return dict(
            rows=visible,
            next_before=visible[-1]["stamp"] if has_more else None,
            preceding=(rows[-1] if has_more else
                       self.last_pair(bot, symbol, visible[-1]["stamp"], online_only=False) if visible else None),
            previous=(visible[1] if len(visible) > 1 else
                      self.last_pair(bot, symbol, visible[0]["stamp"], online_only=False) if visible else None),
        )

    def universe(self):
        rows = self.db.execute("""SELECT bot,symbol FROM finealgo_pair GROUP BY bot,symbol ORDER BY bot,symbol""")
        result = {bot: [] for bot, in self.db.execute("SELECT DISTINCT bot FROM finealgo_bot ORDER BY bot")}
        for bot, symbol in rows:
            result[bot].append(symbol)
        return result

    def record_event(self, event, stamp, observed):
        row = self.db.execute(
            "INSERT INTO finealgo_event(scan,observed,kind,bot,symbol,payload) VALUES (?,?,?,?,?,?)",
            (stamp, observed, event["kind"], event.get("bot", ""), event.get("symbol", ""), encode(event)))
        return dict(event, id=row.lastrowid, stamp=stamp, observed=observed)

    def events(self, start=0, end=10**16, *, scan=None, limit=200):
        rows = self.db.execute(
            """SELECT id,scan,observed,payload FROM finealgo_event WHERE COALESCE(scan,observed*1000000) BETWEEN ? AND ?
               AND (? IS NULL OR scan=?) ORDER BY COALESCE(scan,observed*1000000) DESC,id DESC LIMIT ?""", (start, end, scan, scan, limit))
        return [dict(json.loads(payload), id=id_, stamp=stamp, observed=observed)
                for id_, stamp, observed, payload in rows]

    def insert(self, scan):
        stamp = scan["stamp"]
        previous = self.read("last_valid")
        if self.db.execute("SELECT 1 FROM finealgo_scan WHERE stamp=?", (stamp,)).fetchone():
            return None
        before = None
        if scan["online"] and previous is not None:
            prior = previous
            if stamp <= prior:
                prior = self.db.execute(
                    """SELECT MAX(stamp) FROM finealgo_scan WHERE stamp<?
                       AND json_extract(payload,'$.online')=1""", (stamp,)).fetchone()[0]
            if prior is not None:
                before = self.snapshot(prior)
        events = []
        if before:
            previous_pairs = {(bot["id"], pair["symbol"]): old for bot in scan["bots"].values()
                              for pair in bot["pairs"]
                              if (old := self.last_pair(bot["id"], pair["symbol"], stamp)) is not None}
            previous_bots = dict(before["bots"])
            for bot in scan["bots"].keys() - previous_bots.keys():
                row = self.db.execute(
                    """SELECT b.payload FROM finealgo_bot b JOIN finealgo_scan s ON s.stamp=b.stamp
                       WHERE b.bot=? AND b.stamp<? AND json_extract(s.payload,'$.online')=1
                       ORDER BY b.stamp DESC LIMIT 1""", (bot, stamp)).fetchone()
                if row:
                    previous_bots[bot] = dict(json.loads(row[0]), pairs=[True])
            events = changes(before, scan, previous_pairs, previous_bots)
        self.db.execute("INSERT INTO finealgo_scan VALUES (?,?,?)",
                        (stamp, scan["retrieved"], encode({k: v for k, v in scan.items() if k != "bots"})))
        for bot_id, bot in scan["bots"].items():
            self.db.execute("INSERT INTO finealgo_bot VALUES (?,?,?,?)",
                            (stamp, bot_id, bot["timeframe"], encode({k: v for k, v in bot.items() if k != "pairs"})))
            for pair in bot["pairs"]:
                key = stamp, bot_id, pair["symbol"]
                self.db.execute("INSERT INTO finealgo_pair VALUES (?,?,?,?)",
                                (*key, encode({k: v for k, v in pair.items() if k != "checks"})))
                self.db.executemany("INSERT INTO finealgo_condition VALUES (?,?,?,?,?,?)",
                                    [(*key, check["id"], index, encode(check))
                                     for index, check in enumerate(pair["checks"])])
        if scan["online"] and (previous is None or stamp > previous):
            self.write("last_valid", stamp)
        return [self.record_event(event, stamp, scan["retrieved"]) for event in events]
