# Smart paper entry

## Audit

Starting revision was `5178ecb`. Binocular uses its existing indicator and breakout rules, emits a `LONG` or `SHORT` admission event, and can subsequently emit `CONFIRMED` for follow-through. That later event was never a new order instruction. Unified Gold uses the existing frozen profile, 15-minute candidate and five-minute follow-through before arbitration and risk admission.

Both automatic paper ledgers originally used the strategy event price with modeled costs. Neither placed a resting exchange limit. A scanner notification can appear before paper admission fails. Causes include historical or stale signals, missing candles or metadata, another open position, stop or target geometry, net reward-to-risk, size minimums, cooldown, drawdown, daily risk, and portfolio limits. A setup that fails five-minute confirmation is an expired candidate. It never reached entry execution. Identifying the cause of a specific historical incident still requires its event and rejection records.

Binocular already had a paper-rule replay sharing its ledger and a separate historical equity-sizing replay. The latter is preserved for research and retains its original assumptions. Unified Gold paper and replay use the same decision function for the new execution policies.

## Policies and operation

| Policy | Paper behavior |
|---|---|
| `LEGACY` | Preserved immediate fill at strategy event price with modeled costs. |
| `LIMIT` | Simulated fill at the intended price only when the executable side reaches it. Rechecks the setup while the signal is valid. |
| `MARKET` | Uses executable ask for long or bid for short, plus the configured slippage estimate. Rejects an invalid or unacceptably late entry. |
| `SMART_HYBRID` | First attempts the protected market model. For an eligible price or cost rejection, waits for a valid return to the intended price. A waiting intent uses the limit model. |

Select a Binocular paper policy under **Settings → Execution limits → Advanced**. Choose Gold breakout and reversal policies independently in **Unified Gold → Strategy settings → Advanced**. Gold backtests start with the experimental Hybrid selector. Existing and new unattended paper configurations retain the prior execution baseline because the comparison did not support promoting Hybrid. Choose an explicit policy in Gold replay or in Binocular's paper-rule Replay Lab to compare the same period without changing runtime settings.

Experimental defaults cap adverse deviation at 10 bps and half ATR when available, spread at 8 bps, modeled slippage at 5 bps, and quote age at 5 seconds. The default signal lifetime is 120 seconds. Gold retains its configured minimum reward-to-risk. Binocular's experimental execution floor is 0.5 net R. Exact values are configurable in the corresponding paper settings. The shared validator checks the original stop and target. Gold also checks the original breakout or reclaim boundary. Sizing uses the admitted fill and original protective levels through the existing account, loss, exposure, leverage, and contract quantity limits. Displayed top-of-book quantity limits the simulated fill quantity when available.

Pending paper intent is persisted in the existing SQLite database or the Gold checkpoint. Entries still use the existing order identifiers and one-position constraints. Recovered or stale opportunities cannot be treated as fresh fills. Retries occur on the worker's completed-candle cycle. A slow timeframe can offer no second retest opportunity before expiry. Replay models only executable next and subsequent candle opens. OHLC range touches alone do not establish queue position, executable spread or a fill. The historical fill model uses configured spread and slippage, a single conservative fee rate for both order types, and zero extra latency when the next opening timestamp equals confirmation. Gold includes returned historical funding. Binocular paper-rule replay excludes funding to match its existing wallet. There is no empirical maker-versus-taker or partial-fill replay model.

## BingX and live boundary

Public bid, ask, quantity and timestamp probes succeeded on the exact Gold contract and BTC. BingX's runtime response used nested snake-case fields. The parser accepts that shape and the documented camel-case shape and rejects another symbol. The general swap interface documents market and limit orders, IOC on limits, coin-denominated quantity, and protective stops. Gold-specific signed acknowledgements, actual average fills, partial fills, and protective-stop and cancellation behavior were not tested. The existing isolated live adapter remains disabled and is not invoked by these policies. No real exchange orders were placed. Live cancellation and conversion, authoritative fill and exposure reconciliation, and liquidation-distance checks remain outside this upgrade. [Public market reference](https://github.com/BingX-API/api-ai-skills/blob/main/skills/swap-market/api-reference.md) · [Swap trade reference](https://raw.githubusercontent.com/BingX-API/api-ai-skills/main/skills/swap-trade/api-reference.md)

## Comparison

Run `.venv/bin/python -m binocular.entry_research` for November 23–30, 2026 UTC, end exclusive. It used 10,080 Gold one-minute candles, 42 Gold funding records, 672 BTC 15-minute evaluation candles plus 250 warm-up candles, and BTC daily context. Each row used the same strategy settings and period as the other policies for its strategy. Gold used a 1,000 USDT virtual wallet at 1×. BTC used the default 1,000 USDT paper wallet and 2× leverage. Net P&L includes the modeled costs of each ledger.

| Strategy | Policy | Closed | Net P&L (USDT) | Profit factor | Max drawdown (USDT) |
|---|---|---:|---:|---:|---:|
| Binocular BTC | Legacy | 15 | −22.07 | 0.32 | 22.07 |
| Binocular BTC | Limit | 15 | −20.57 | 0.34 | 20.57 |
| Binocular BTC | Market | 15 | −22.07 | 0.32 | 22.07 |
| Binocular BTC | Hybrid | 15 | −22.07 | 0.32 | 22.07 |
| Gold breakout | Legacy | 6 | +8.35 | 4.12 | 3.37 |
| Gold breakout | Limit | 4 | −0.04 | 0.99 | 3.33 |
| Gold breakout | Market | 6 | +8.35 | 4.12 | 3.37 |
| Gold breakout | Hybrid | 7 | +6.93 | 2.69 | 3.37 |
| Gold reversal | All four policies | 0 | 0.00 | — | 0.00 |

Gold breakout produced 31 confirmed events. Legacy, Limit, Market and Hybrid executed 6, 4, 6 and 7 respectively. Limit had 17 expired entries and Hybrid had 14. Hybrid's added entry was in Sydney. Its net expectancy was 0.99 USDT against about 1.39 USDT for Legacy and Market. Gold reversal produced 14 confirmations, with zero executions under every policy. The CLI reports the per-session counts and observed rejections. Expired signals are not counted as hypothetical profits.

Keep Binocular and Gold reversal on the prior paper baseline pending broader evidence. For Gold breakout, keep the prior paper baseline and compare protected Market as an experiment with quote captures. Its modeled result rounded to the same amount in this one week. Hybrid entered more often and earned less. Neither policy has demonstrated improved profitability or long-running paper fill evidence.

## Changes and verification

Added `binocular/entry.py`, `binocular/entry_research.py`, `tests/test_entry.py`, and this report. Updated `api.py`, `bingx.py`, `gold_runtime.py`, `gold_unified.py`, `paper.py`, `paper_reset.py`, `replay.py`, `research.py`, `research_api.py`, and the existing desktop setup, Gold replay, and Replay Lab components. No trading strategy indicators, session rules, or Gold profiles were changed. The experimental entry path records intended price, execution source, execution type, deviation, slippage and delay without adding another workspace.

The regression suite passed 115 tests and 2 subtests, and the desktop production build passed. Coverage includes executable side selection, price protection, failed setup, stale quotes, spreads, slippage, reward-to-risk, persistent pending recovery, duplicate prevention, next-open fills, recalculated risk and real public quote response parsing. The upgrade does not simulate order queue placement or live cancel-and-replace races. Sustained paper comparison and signed trade lifecycle verification remain open.
