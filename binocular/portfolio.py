"""Portfolio identifiers and common cash-equity reporting."""
from collections import defaultdict

BINOCULAR = "binocular"
GOLD_ASIAN = "gold_asian_reversal"
GOLD_NY = "gold_ny_breakout"
GOLD_UNIFIED = "gold_unified"


def performance(events, balance, *, gold=False):
    """Calculate realized drawdown and closed-trade statistics from committed fills."""
    ledger_equity = peak = balance
    drawdown = 0.
    closed = []
    pending = defaultdict(float)
    for row in events:
        pnl = row.get("pnl", 0.)
        ledger_equity += pnl
        peak = max(peak, ledger_equity)
        drawdown = max(drawdown, peak - ledger_equity)
        if gold:
            if row["kind"] in ("Stop", "Target", "Manual close", "Early exit"):
                closed.append(row["trade_pnl"])
        elif ("exit_fill" in row and len(row.get("targets", ())) != 4
              and row.get("portfolio_id") != "gg_shot"):
            trade = row.get("entry_id", row["id"])
            pending[trade] += pnl
            if row["state"] != "PARTIAL EXIT":
                closed.append(pending.pop(trade))
    losses = -sum(value for value in closed if value < 0)
    return dict(closed_trades=len(closed), win_rate=sum(value > 0 for value in closed) / len(closed) if closed else None,
                profit_factor=sum(value for value in closed if value > 0) / losses if losses else None,
                realized_drawdown=drawdown)
