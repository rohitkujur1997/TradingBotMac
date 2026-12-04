"""Platform presentations of Gold notification events."""
from datetime import datetime
from zoneinfo import ZoneInfo

KOLKATA = ZoneInfo("Asia/Kolkata")


def gold_title(row):
    kind = row["kind"]
    side = {-1: "Short", 1: "Long"}.get(row.get("side"), "")
    direction = "🔴" if side == "Short" else "🟢"
    titles = {
        "Entry": (direction, f"{side} Opened".strip()),
        "Confirmed": (direction, f"{side} Confirmed".strip()),
        "Candidate": ("🔎", f"{side} Candidate".strip()),
        "Entry skipped": ("⚠️", "Entry Rejected"),
        "Entry pending": ("⏳", "Entry Pending"),
        "Entry expired": ("⌛", "Entry Expired"),
        "Target": ("🎯", "Take Profit"),
        "Stop": ("🛑", {"Break-even": "Breakeven Exit", "ATR trail": "Trailing Stop Exit"}.get(
            row.get("protection"), "Stop Loss")),
        "Partial": ("🎯", "Partial Exit"),
        "Early exit": ("🏁", "Early Exit"),
        "Manual close": ("🏁", "Position Closed"),
        "Trail": ("🛡️", "Stop Updated"),
        "Session started": ("🌎", "Session Joined" if row.get("joined") else "Session Started"),
        "Session completed": ("🌎", "Session Completed"),
        "Session ended": ("🌎", "Session Ended"),
        "Profile frozen": ("📊", "Profile Ready"),
        "Startup synchronized": ("🟢", "Startup Synchronized"),
        "Connection restored": ("🟢", "Connection Restored"),
    }
    return titles.get(kind, ("⚠️", kind.title()))


def sync_lines(row, precision):
    sessions = row.get("active_sessions", [])
    lines = ["Active sessions: " + (", ".join(session["name"] for session in sessions) or "None")]
    for session in sessions:
        lines.extend(("", f"📊 {session['name']} · {session['local_date']}", f"Profile: {session['status']}"))
        if "execution_enabled" in session:
            lines.append("Execution eligible" if session["execution_enabled"] else "Monitoring only")
        levels = session.get("levels") or {}
        lines.extend(f"{key.upper()}: {levels[key]:.{precision}f}" for key in ("vah", "poc", "val") if key in levels)
        reference = session.get("reference")
        if reference:
            lines.append(f"Reference profile: {reference['name']} · {reference['local_date']}")
        if session.get("levels"):
            for family in ("breakout", "reversal"):
                state = "Monitoring" if row.get("signal_family") in ("both", family) else "Disabled"
                lines.append(f"{family.title()}: {state}")
    if "open_positions" in row:
        lines.append(f"Open positions: {row['open_positions']}")
    return lines


def mac_gold_notification(row):
    icon, heading = gold_title(row)
    kind = row["kind"]
    mode = row.get("mode", "Paper").title()
    session = row.get("session_name") or (row.get("window") or {}).get("name") or row.get("session_id", "").split(":")[0]
    family = (row.get("family") or "").title()
    side = {-1: "Short", 1: "Long"}.get(row.get("side"), "")
    precision = row.get("price_precision", 2)

    def level(label, value):
        return f"{label} {value:.{precision}f}" if value is not None else ""

    def profile_values(profile):
        return " | ".join(filter(None, (level(key.upper(), profile.get(key)) for key in ("vah", "poc", "val"))))

    costs = row.get("diagnostics") or {}
    ratios = " · ".join(f"{label} 1:{costs[key]:.2f}" for label, key in
                           (("Gross R:R", "gross_rr"), ("Net R:R", "net_rr")) if costs.get(key) is not None)
    lines = []
    if kind in ("Startup synchronized", "Connection restored", "Data unavailable") and "active_sessions" in row:
        sessions = row["active_sessions"]
        session = ", ".join(active["name"] for active in sessions)
        for active in sessions:
            prefix = f"{active['name']} · " if len(sessions) > 1 else ""
            profile = profile_values(active.get("levels") or {}) or active["status"]
            eligibility = (" · Execution eligible" if active["execution_enabled"] else " · Monitoring only"
                           ) if "execution_enabled" in active else ""
            lines.append(prefix + profile + eligibility)
        if not lines:
            lines = [row.get("reason", "No active Gold sessions")]
    elif kind == "Entry":
        lines = [level("Entry", row.get("fill")),
                 " | ".join(filter(None, (level("SL", row.get("stop")), level("TP", row.get("target"))))), ratios]
    elif kind in ("Target", "Stop", "Partial", "Early exit", "Manual close"):
        pnl = row.get("pnl") if kind == "Partial" else row.get("trade_pnl", row.get("pnl"))
        lines = [f"Net P&L {pnl:+.2f} USDT" if pnl is not None else "",
                 " | ".join(filter(None, (level("Entry", row.get("entry_fill")), level("Exit", row.get("fill"))))),
                 " | ".join(filter(None, (level("SL", row.get("stop")), level("TP", row.get("target"))))),
                 ratios]
    elif kind == "Profile frozen":
        levels = row.get("levels") or row
        lines = [level("VAH", levels.get("vah")),
                 " | ".join(filter(None, (level("POC", levels.get("poc")), level("VAL", levels.get("val")))))]
    elif kind == "Session started":
        active = next((active for active in row.get("active_sessions", []) if active["name"] == session), {})
        lines = [f"Opening profile {active.get('status', 'Developing').lower()}"]
        reference = (row.get("previous") or {}).get("name")
        if reference:
            lines.append(f"Reference: {reference}")
    else:
        lines = [level("Signal", row.get("price")), row.get("reason", "")]
    if kind in ("Session started", "Profile frozen", "Session completed"):
        current = next((active for active in row.get("active_sessions", []) if active["name"] == session), {})
        eligibility = current.get("execution_enabled", row.get("session_execution_enabled"))
        if eligibility is not None:
            lines.append("Execution eligible" if eligibility else "Monitoring only")
    if kind in ("Entry", "Target", "Stop", "Partial", "Early exit", "Manual close") and row.get("quantity") is not None:
        lines.append(f"Size {row['quantity']:.4f}")
    if kind == "Entry skipped":
        lines.extend(filter(None, (level("Evaluated entry", costs.get("evaluated_entry")),
                                  level("SL", row.get("stop")), level("TP", row.get("target")))))
    subtitle = " · ".join(filter(None, (session, family, side if kind != "Entry" else "", mode)))
    return f"{icon} Gold · {heading}", subtitle, "\n".join(filter(None, lines))


def telegram_gold_text(row):
    """Render the Telegram text before the transport escapes it as HTML."""
    def ist(ms):
        return datetime.fromtimestamp(ms / 1000, KOLKATA).strftime("%d %b %Y, %-I:%M %p IST")

    kind = row["kind"]
    precision = row.get("price_precision", 2)
    mode = row.get("mode", "Paper").title()
    side = {1: "LONG", -1: "SHORT"}.get(row.get("side"), "")
    window = row.get("window") or {}
    session = row.get("session_name") or window.get("name") or row.get("session_id", "").split(":")[0]
    title = gold_title(row)
    lines = [f"{title[0]} GOLD | {title[1].upper()}",
             f"Mode: {mode} Trading", f"Time: {ist(row['time'])}"]
    if session:
        lines.append(f"Session: {session}")
    if window:
        lines.extend((f"Session date: {window['local_date']}", f"Window: {ist(window['start'])} – {ist(window['end'])}"))
    if row.get("family"):
        lines.append(f"Strategy: {row['family'].title()}" + (f" · {side.title()}" if side else ""))
    if row.get("execution_type") and row["execution_type"].lower() != "legacy":
        lines.append(f"Execution: {row['execution_type'].replace('_',' ').title()}")
    if row.get("symbol"):
        lines.append(f"Instrument: {row['symbol']}")
    if kind == "Profile frozen":
        lines.append("Profile: Finalized")
        for family in ("breakout", "reversal"):
            enabled = row.get("signal_family")
            if enabled:
                lines.append(f"{family.title()}: {'Monitoring' if enabled in ('both', family) else 'Disabled'}")
    for source, label in ((row.get("levels") or row, ""), ((row.get("previous") or {}).get("levels") or {}, "Previous ")):
        if all(key in source for key in ("vah", "poc", "val")):
            if label:
                ref = row["previous"]
                lines.append(f"Previous reference profile: {ref['name']} {ref['local_date']}")
            lines.extend(f"{label}{key.upper()}: {source[key]:.{precision}f}" for key in ("vah","poc","val"))
    costs = row.get("diagnostics") or {}
    entry = row.get("fill") if kind == "Entry" else row.get("entry_fill", costs.get("evaluated_entry", costs.get("signal_price", row.get("price") if kind in ("Confirmed","Entry skipped") else None)))
    values = (("Entry",entry,precision), ("Exit",row.get("fill") if kind in ("Target","Stop","Early exit","Manual close","Partial") else None,precision),
              ("Stop Loss",row.get("stop",costs.get("stop")),precision), ("Take Profit",row.get("target",costs.get("target")),precision),
              ("Quantity",row.get("quantity"),4), ("Margin",row.get("margin"),2), ("Leverage",row.get("leverage"),1),
              ("Gross P&L",row.get("gross_pnl"),2), ("Trading costs",row.get("trade_execution_cost"),2),
              ("Net P&L",row.get("pnl") if kind == "Partial" else row.get("trade_pnl", row.get("pnl")),2), ("Wallet equity",row.get("wallet_balance"),2))
    for label, amount, digits in values:
        if amount is not None:
            lines.append(f"{label}: {amount:+.{digits}f} USDT" if label.endswith("P&L")
                         else f"{label}: {amount:.{digits}f}")
    lines.extend(f"{label}: 1:{costs[key]:.2f}" for label,key in (
        ("Gross R:R","gross_rr"),("Net R:R","net_rr"),("Required R:R","min_net_rr")) if costs.get(key) is not None and (key != "min_net_rr" or costs.get("enforce_min_net_rr", True)))
    if kind == "Entry skipped":
        lines.append("⚠️ Entry skipped")
    if kind == "Entry":
        lines.append(f"Status: {mode} position open")
    if kind in ("Target","Stop","Early exit","Manual close"):
        lines.append("Position closed.")
    if row.get("modeled_recovery"):
        lines.append("Estimated recovery fill from completed candle.")
    if row.get("reason"):
        reason = row["reason"]
        if row.get("reason_code") == "NET_RR_BELOW_MINIMUM" and (costs.get("gross_rr") or 0) >= (costs.get("min_net_rr") or 1):
            reason = "Trading costs reduce reward below the required minimum."
        lines.append(f"Reason: {reason}")
    if "session_execution_enabled" in row:
        lines.append("Session execution: eligible" if row["session_execution_enabled"] else "Session execution: monitoring only")
    if "active_sessions" in row:
        lines.extend(sync_lines(row, precision))
    if kind == "Session started" and window:
        current = next((active for active in row.get("active_sessions", []) if active["name"] == session), {})
        status = current.get("status", "Developing")
        if not current:
            lines.append(f"Profile: {status}")
        if status == "Developing" and "freeze" in window:
            lines.append(f"Expected finalization: {ist(window['freeze'])}")
    return "\n".join(lines)


