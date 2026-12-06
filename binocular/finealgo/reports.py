"""Bounded Telegram HTML for private public-scanner summaries."""
from collections import Counter
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .domain import score

IST = ZoneInfo("Asia/Kolkata")
LIMIT = 3800
LABELS = {
    "score_up": "Conditions improving", "score_down": "Conditions declining",
    "condition_passed": "Conditions passed", "condition_failed": "Conditions failed",
    "condition_updated": "Condition text changed",
    "trend_reversed": "Trend reversal", "all_passing": "All conditions passing",
    "running": "Provider reports active trade", "looking": "Returned to LOOKING",
    "bot_paused": "Bot paused", "bot_resumed": "Bot resumed", "regime": "Market regime changed",
    "new_bot": "New bot", "new_symbol": "New symbol", "missing_symbol": "Missing symbol",
    "api_unavailable": "API unavailable", "api_recovered": "API recovered",
}


def h(value, limit=180):
    return escape(str(value)[:limit], quote=False)


def ist(seconds):
    return datetime.fromtimestamp(seconds, IST).strftime("%d %b %Y, %H:%M:%S IST")


def regime(value):
    return "UP" if value is True else "DOWN" if value is False else "Unknown"


def tally(pair):
    return f"{pair['passed'] if pair['passed'] is not None else '—'}/{pair['total'] if pair['total'] is not None else '—'}"


def marker(pair):
    if pair["state"] == "PAUSED":
        return "⏸"
    return {"UP": "🟢", "DOWN": "🔴"}.get(pair["trend"], "🟡" if pair["state"] == "LOOKING" else "⚪")


def units(value):
    return len(value.encode("utf-16-le")) // 2


def split_report(header, sections):
    messages = []
    current = header
    for title, lines in sections:
        section = "\n\n" + title + "\n" + "\n".join(lines)
        if units(current + section) <= LIMIT:
            current += section
            continue
        if current != header:
            messages.append(current)
            current = header
        if units(current + section) <= LIMIT:
            current += section
            continue
        current += "\n\n" + title
        for line in lines:
            if units(current + "\n" + line) > LIMIT:
                messages.append(current)
                current = header + "\n\n" + title + " · continued"
            current += "\n" + line
    return [*messages, current]


def report(scan, events, prefs, *, now, predicate=None, forecast=None):
    if not scan:
        return ["<b>FineAlgo Market Scanner</b>\nNo accepted public snapshot."]
    bots = scan["bots"]
    eligible = [(bot, [pair for pair in bot["pairs"] if prefs.includes(bot["id"], pair["symbol"], score(pair) or 0)
                       and (predicate is None or predicate(bot, pair))])
                for bot in bots.values() if prefs.includes(bot["id"])]
    if predicate is not None:
        eligible = [(bot, pairs) for bot, pairs in eligible if pairs]
    states = Counter(pair["state"] for _, pairs in eligible for pair in pairs)
    next_scan = forecast if forecast is not None else scan["next_scan"]
    next_label = ("— (imported snapshot)" if scan.get("source") == "import" and forecast is None else
                  ist(next_scan) if next_scan > now else "Awaiting provider refresh")
    header = (f"<b>FineAlgo Market Scanner</b>\n{ist(scan['stamp']/1e6)}"
              f"\nEngine {'online' if scan['online'] else 'offline'} · Regime {regime(scan['regime_up'])}"
              f"\n{len(eligible)} bots · {sum(states.values())} setups · Next {next_label}"
              f"\n{states['LOOKING']} looking · {states['PAUSED']} paused · {states['RUNNING']} running")
    touched = {(event.get("bot"), event.get("symbol")) for event in events}
    sections = []
    for bot, pairs in eligible:
        title = f"<b>{h(bot['name'], 75)} · {h(bot['timeframe'], 24)}</b>"
        groups = {}
        for pair in pairs:
            if prefs.changes_only and (bot["id"], pair["symbol"]) not in touched:
                continue
            failed = tuple((check["label"], check["text"]) for check in pair["checks"] if check["ok"] is False)
            key = (pair["state"], pair["trend"], tally(pair), failed, pair["restricted"])
            groups.setdefault(key, []).append(pair)
        lines = []
        for (state, trend, conditions, failed, restricted), rows in groups.items():
            pair = rows[0]
            percent = score(pair)
            progress = "" if percent is None else " " + "▰" * round(percent / 20) + "▱" * (5 - round(percent / 20))
            context = f"{marker(pair)} {state} · {conditions}{progress}" + (f" · Trend {trend}" if trend else "")
            if restricted:
                context += " · 🔒 Member details"
            for index in range(0, len(rows), 4):
                names = ", ".join(h(item["symbol"], 45) + (f" ({h(item['name'], 38)})" if not prefs.compact and item["name"] != item["symbol"] else "")
                                  + (f" {h(item['price'], 24)}" if item["price"] is not None else "")
                                  for item in rows[index:index+4])
                lines.append(f"{names} · {context}")
            if failed:
                lines.append("❌ " + " · ".join(h(label, 40) + (f" ({h(value, 45)})" if value and not prefs.compact else "")
                                               for label, value in failed[:3 if not prefs.compact else 1]))
        sections.append((title, lines or ["No changes" if prefs.changes_only and pairs else "No setups in this view"]))
    summaries = Counter(LABELS.get(event["kind"], event["kind"]) for event in events)
    highlights = {}
    for event in events:
        if event["kind"] in {"running", "looking", "trend_reversed", "score_up", "score_down"}:
            key = (event["name"], event["symbol"])
            highlights.setdefault(key, []).append(LABELS[event["kind"]])
    summary_lines = [" · ".join(f"{label}: {count}" for label, count in summaries.items())
                     if summaries else "No recorded changes."]
    summary_lines.extend(f"{h(bot, 48)} · {h(symbol, 32)} · {', '.join(changes)}"
                         for (bot, symbol), changes in list(highlights.items())[:6])
    sections.append(("<b>Changes since previous scan</b>", summary_lines))
    return split_report(header, sections)


def alert(events, stamp):
    event = events[0]
    title = " · ".join(LABELS[item["kind"]] for item in events)
    header = f"<b>FineAlgo · {h(title)}</b>\n{ist(stamp)}"
    lines = []
    old, new = event.get("before"), event.get("current")
    if event.get("symbol") and isinstance(new, dict):
        lines.extend([
            f"{h(event['name'])} · {h(event['symbol'])} · {h(event['timeframe'])}",
            f"{h(old['state'])} → {h(new['state'])} · Conditions {tally(old)} → {tally(new)}",
            f"{marker(new)} Trend {new['trend'] or 'unknown'} · Price {new['price'] if new['price'] is not None else '—'}",
        ])
        if new["restricted"]:
            lines.append("🔒 Entry and exit plan are member-restricted")
        checks = {check["id"]: check for item in events for check in item["conditions"]}
        lines.extend(f"{'✅' if check['ok'] else '❌'} {h(check['label'], 55)} · {h(check['text'], 60)}"
                     for check in list(checks.values())[:8])
    elif event["kind"] in {"bot_paused", "bot_resumed"}:
        before, after = ("Scanning", "Paused") if event["kind"] == "bot_paused" else ("Paused", "Scanning")
        lines.append(f"{h(event['name'])} · {h(event['timeframe'])} · {before} → {after}")
    elif event["kind"] == "regime":
        lines.append(f"{regime(old)} → {regime(new)}")
    elif event.get("reason"):
        lines.append(h(event["reason"]))
    return split_report(header, [("<b>Observation</b>", lines)]) if lines else [header]
