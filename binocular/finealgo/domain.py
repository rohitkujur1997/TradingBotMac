"""Normalize only documented anonymous FineAlgo fields and derive observations."""
from collections import Counter
from datetime import datetime, timezone
import math
import re
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Literal

DEFAULT_ENDPOINT = "https://finealgo.com/api/engine"


class ProviderEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    endpoint: str = Field(DEFAULT_ENDPOINT, max_length=240)
    fallback_interval: int = Field(300, ge=300, le=3600)

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value):
        if not re.fullmatch(r"https://finealgo\.com/api/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", value):
            raise ValueError("Use a provider-approved HTTPS API URL on finealgo.com without query parameters.")
        return value


class ProviderApproval(ProviderEndpoint):
    confirmed: Literal[True]
    approval_reference: str = Field(min_length=5, max_length=240)
    enable_monitoring: bool = True


class ProviderConfiguration(ProviderEndpoint):
    approval_reference: str | None = None
    recorded_at: int | None = None

    @property
    def approved(self):
        return bool(self.approval_reference and self.recorded_at is not None)


EVENT_SETTINGS = {
    "trend_reversed": "trend", "score_up": "improving", "all_passing": "improving",
    "score_down": "deteriorating", "condition_passed": "improving",
    "condition_failed": "deteriorating", "running": "running", "looking": "running",
    "bot_paused": "bot_state", "bot_resumed": "bot_state", "regime": "regime", "api_unavailable": "health", "api_recovered": "health",
}


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    reports: bool = True
    frequency: Literal[5, 15, 30, 60] = 5
    compact: bool = False
    changes_only: bool = False
    events: bool = True
    bots: dict[str, bool] = Field(default_factory=dict, max_length=300)
    symbols: dict[str, dict[str, bool]] = Field(default_factory=dict, max_length=300)
    min_score: int = Field(0, ge=0, le=100)
    safety_delay: int = Field(4, ge=2, le=45)
    cooldown: int = Field(15, ge=0, le=1440)
    trend: bool = True
    improving: bool = True
    deteriorating: bool = True
    running: bool = True
    bot_state: bool = True
    regime: bool = True
    health: bool = True

    def includes(self, bot, symbol="", *scores):
        return (self.bots.get(bot, True) and self.symbols.get(bot, {}).get(symbol, True)
                and (not scores or max(scores) >= self.min_score))


def text(value, length=500):
    return value.strip()[:length].encode("utf-8", errors="replace").decode() if isinstance(value, str) else ""


def number(value):
    return value if type(value) in (int, float) and abs(value) <= 10**30 and math.isfinite(value) else None


def count(value, default=None):
    return value if type(value) is int and 0 <= value <= 10**8 else default


def boolean(value):
    return value if type(value) is bool else None


def provider_stamp(value):
    if not isinstance(value, str):
        raise ValueError("Missing FineAlgo scan timestamp")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("FineAlgo scan timestamp has no timezone")
    delta = moment.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def checks_from(rows):
    if not isinstance(rows, list):
        raise ValueError("Invalid FineAlgo conditions")
    seen = Counter()
    checks = []
    for row in rows:
        if not isinstance(row, dict) or not text(row.get("label")):
            raise ValueError("FineAlgo condition lacks a label")
        label = text(row["label"])
        identity = " ".join(normalize("NFKC", label).casefold().split())
        seen[identity] += 1
        checks.append(dict(id=f"{seen[identity]}:{identity}", label=label, key=text(row.get("key")) or None,
                           ok=boolean(row.get("ok")), text=text(row.get("text"))))
    return checks


def explicit_trend(checks):
    trends = {match.upper() for check in checks
              for match in re.findall(r"^trend\s+(UP|DOWN)$", check["text"], re.IGNORECASE)}
    return next(iter(trends)) if len(trends) == 1 else None


def public_statistics(value, fields):
    if not isinstance(value, dict):
        return {}
    return {field: item for field in fields if
            (item := value.get(field)) is None or number(item) is not None
            or isinstance(item, str) and len(item) <= 100}


def public_scan(data, retrieved, *, fallback_interval=300):
    if not isinstance(data, dict) or data.get("member") is not False:
        raise ValueError("FineAlgo response must be explicitly anonymous")
    if type(data.get("online")) is not bool or not isinstance(data.get("bots"), dict) or len(data["bots"]) > 300:
        raise ValueError("Invalid FineAlgo scanner schema")
    stamp = provider_stamp(data.get("last_run"))
    if stamp > (retrieved + 300) * 1_000_000:
        raise ValueError("FineAlgo scan timestamp is ahead of the local clock")
    interval = max(60, count(data.get("interval"), fallback_interval))
    countdown = count(data.get("next_scan_in"), interval)
    bots = {}
    for bot_id, raw in data["bots"].items():
        if not text(bot_id, 80) or text(bot_id, 80) != bot_id or not isinstance(raw, dict) or not isinstance(raw.get("coins"), list):
            raise ValueError("Invalid FineAlgo bot")
        if len(raw["coins"]) > 300:
            raise ValueError("Too many FineAlgo pairs")
        pairs = {}
        for row in raw["coins"]:
            if not isinstance(row, dict) or not text(row.get("symbol"), 80) or not text(row.get("state"), 80):
                raise ValueError("Invalid FineAlgo pair")
            symbol = text(row["symbol"], 80)
            if symbol in pairs:
                raise ValueError("Duplicate FineAlgo pair")
            state = text(row["state"], 80)
            checks = checks_from(row.get("checks", []))
            side = text(row.get("side"), 20)
            pairs[symbol] = dict(symbol=symbol, name=text(row.get("name"), 120) or symbol,
                                 source_state=state, state=state.upper() if state.upper() in {"RUNNING", "LOOKING", "PAUSED"} else "UNKNOWN",
                                 side=side if side.upper() in {"LONG", "SHORT", "BUY", "SELL"} and state.upper() != "RUNNING" else None,
                                 restricted=state.upper() == "RUNNING", trend=explicit_trend(checks),
                                 tp_hit=count(row.get("tp_hit")), price=number(row.get("price")),
                                 chg24=number(row.get("chg24")), passed=count(row.get("passed")),
                                 total=count(row.get("total")), checks=checks)
        bots[bot_id] = dict(id=bot_id, name=text(raw.get("name"), 120) or bot_id,
                           timeframe=text(raw.get("tf"), 24), style=text(raw.get("style"), 48),
                           icon=text(raw.get("icon"), 12), how=text(raw.get("how")),
                           bt=public_statistics(raw.get("bt"), ("y1", "y3", "dd")),
                           live=public_statistics(raw.get("live"), ("closed", "win_rate", "total_r")),
                           running=count(raw.get("running")), checks=count(raw.get("checks")),
                           paused=bool(pairs) and all(pair["state"] == "PAUSED" for pair in pairs.values()),
                           pairs=list(pairs.values()))
    return dict(stamp=stamp, retrieved=retrieved, online=data["online"], countdown=countdown,
                interval=interval, next_scan=retrieved+countdown, regime_up=boolean(data.get("regime_up")),
                feeds=count(data.get("feeds")), candles=count(data.get("candles")), bots=bots)


def score(pair):
    if pair and pair["total"] and pair["passed"] is not None and pair["passed"] <= pair["total"]:
        return pair["passed"] / pair["total"] * 100
    return None


def changes(before, after, previous_pairs, previous_bots):
    events = []

    def add(kind, bot=None, pair=None, old=None, current=None, conditions=None):
        events.append(dict(kind=kind, bot=bot["id"] if bot else "", name=bot["name"] if bot else "FineAlgo",
                           timeframe=bot["timeframe"] if bot else "", symbol=pair or "",
                           before=old, current=current, conditions=conditions or []))

    if before["regime_up"] is not None and after["regime_up"] is not None and before["regime_up"] != after["regime_up"]:
        add("regime", old=before["regime_up"], current=after["regime_up"])

    for bot_id, bot in after["bots"].items():
        old_bot = previous_bots.get(bot_id)
        if not old_bot:
            add("new_bot", bot)
        elif old_bot["pairs"] and bot["pairs"] and old_bot["paused"] != bot["paused"]:
            add("bot_paused" if bot["paused"] else "bot_resumed", bot)
        for current in bot["pairs"]:
            symbol = current["symbol"]
            old = previous_pairs.get((bot_id, symbol))
            if old is None:
                add("new_symbol", bot, symbol, current=current)
                continue
            prior_checks = {item["id"]: item for item in old["checks"]}
            changed = [item for item in current["checks"] if item["id"] in prior_checks
                       and item["ok"] is not None and prior_checks[item["id"]]["ok"] is not None
                       and item["ok"] != prior_checks[item["id"]]["ok"]]
            if any(item["ok"] for item in changed):
                add("condition_passed", bot, symbol, old, current, [item for item in changed if item["ok"]])
            if any(not item["ok"] for item in changed):
                add("condition_failed", bot, symbol, old, current, [item for item in changed if not item["ok"]])
            text_changes = [item for item in current["checks"] if item["id"] in prior_checks
                            and item["ok"] == prior_checks[item["id"]]["ok"]
                            and item["text"] != prior_checks[item["id"]]["text"]]
            if text_changes:
                add("condition_updated", bot, symbol, old, current, text_changes)
            old_score, new_score = score(old), score(current)
            if old_score is not None and new_score is not None and old_score != new_score:
                add("score_up" if new_score > old_score else "score_down", bot, symbol, old, current, changed)
            if new_score == 100 and old_score != 100:
                add("all_passing", bot, symbol, old, current, changed)
            if old["trend"] and current["trend"] and old["trend"] != current["trend"]:
                add("trend_reversed", bot, symbol, old, current, changed)
            state = (old["state"], current["state"])
            if state in {("LOOKING", "RUNNING"), ("RUNNING", "LOOKING")}:
                add(current["state"].lower(), bot, symbol, old, current, changed)
        existing = {item["symbol"] for item in bot["pairs"]}
        for old in before["bots"].get(bot_id, {}).get("pairs", []):
            if old["symbol"] not in existing:
                add("missing_symbol", bot, old["symbol"], old=old)
    for bot_id in before["bots"].keys() - after["bots"].keys():
        for old in before["bots"][bot_id]["pairs"]:
            add("missing_symbol", before["bots"][bot_id], old["symbol"], old=old)
    return events
