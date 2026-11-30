# Gold execution and overlap follow-up

Audited clean revision `5f58e05`. The live SQLite ledger was read-only. The Gold worker was enabled in Paper mode with emergency stop clear. Its Gold balance was 1,000 USDT and it had no persisted Gold entry. Each reported confirmation has a matching rejection. The saved Gold configuration did not specify either execution policy. The schema default and effective runtime checkpoint both selected Legacy. There was no evidence of a failed order write or an exchange order that failed to fill.

## November 30 decisions

All amounts in the table are USDT per Gold base unit. The Legacy model estimates the opening fill at signal price ±3 bps and the closing fill at stop or target ∓3 bps, with adverse direction on each leg. The 3 bps per leg comprises 2 bps modeled slippage and half of the 2 bps full spread. The ledger uses 5 bps (0.0005) of each leg's own notional. Net risk is the modeled loss at the stop including both fees. Net reward is modeled profit at the target minus both fees.

| IST / side / setup | Gross risk | Gross reward | Evaluated entry | Target exit | Entry fee | Exit fee | Total target costs | Net risk | Net reward | Net R:R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 15:05 short, London reversal | 2.50679 | 3.81600 | 3662.45094 | 3660.83192 | 1.83123 | 1.83042 | 5.85863 | 8.37047 | −2.04263 | −0.24403 |
| 16:20 long, London breakout | 3.80621 | 7.61243 | 3668.25014 | 3673.66000 | 1.83413 | 1.83683 | 5.87353 | 9.67061 | 1.73890 | 0.17981 |
| 17:50 short, London breakout | 8.28261 | 16.56521 | 3648.93499 | 3634.55483 | 1.82447 | 1.81728 | 5.82679 | 14.12928 | 10.73842 | 0.76001 |
| 21:35 short, New York reversal | 6.88482 | 19.32475 | 3645.95589 | 3628.81357 | 1.82298 | 1.81441 | 5.81982 | 12.72561 | 13.50493 | 1.06124 |

The first trade had nonpositive net reward. The other three had positive modeled reward below the configured **1.25** net R floor. The 21:35 short was legitimately rejected. Its gross R was 2.80686. There is no evidence of double-charged costs. Spread and slippage affect the estimated prices and are recorded for attribution. The wallet uses the adjusted price difference plus fees and any settled funding. The historical Legacy decisions have no contemporaneous quote. The public quote probe in this audit returned **3640.84 bid / 3640.85 ask**, which cannot substitute for those earlier quotes.

The exact contract's previously verified public metadata reported two price decimals, four quantity decimals, maker 0.02%, taker 0.05%, minimum quantity 0.0006, minimum notional 2 USDT, listed size 0.0001 and a four-hour funding interval. Gold quantities are already in base-asset units. Price × quantity gives USDT notional. The listed size must not be applied a second time. Paper retained its configured 5 bps for both simulated legs, including limits, since passive exchange fills and maker status are unverified. Funding is applied only to a held simulated position at known settlement timestamps. [BingX public market specifications](https://raw.githubusercontent.com/BingX-API/api-ai-skills/main/skills/swap-market/api-reference.md)

## Changes

- **Smart Hybrid.** Kept the existing policy and saved choices. An eligible market rejection may now lead to a tick-rounded protective limit whose original stop, target, structural boundary and net R are still valid. The limit requires a later eligible executable quote and the original age, risk, deviation and liquidity checks. An infeasible limit gets a structured rejection. For the 21:35 short, **3647.05** is theoretically cost-viable under the modeled passive entry assumption. No order was retroactively created. Workspace settings distinguish saved and effective policies. Policies apply at the next eligible UTC day boundary after an open position closes.
- **Chart and history.** Unified Gold stopped reading the single summary profile for chart lines. All active sessions is the default, with independent teal Sydney, amber Tokyo, blue London and purple New York overlays. Lines use their availability time, with styled POC, developing and prior references. Attached signal profiles are immutable. Earlier records can link to a recorded same-session freeze only when it preceded the signal. Date and setup filters plus keyset pagination expose saved runtime events beyond the recent preview. The workspace chart supports 1m, 5m, 15m, 30m and 1h display and pages older candles when panned left. Chart and replay share session colors, bucket aggregation and the execution detail component. Old records without session linkage or historical candles remain visibly incomplete.
- **Schedule.** Active session names, next opening, next active close, next freeze and next eligible evaluation are separate readouts. At 22:22 IST, London and New York overlapped. Sydney's next opening was a future event, which can coexist with both monitored sessions. The chart's original issue was frontend binding. Strategy evaluation already used the originating window's own frozen levels.
- **Synchronization.** The outbox matched the reported failure notices at 21:07:11, 21:07:31, 21:18:45, 21:23:00 and 21:33:10 IST. Those rows contain generic messages. No corresponding service log was available in the application data directory and no authoritative exception cause can be assigned retrospectively. Gold now logs each REST reconciliation failure, retries in its existing worker using bounded exponential delay with jitter, and alerts only after sustained failures (30 seconds by default). A resolved announced disruption gets one synchronized summary. Shared socket reconnect also has bounded jitter.
- **Notifications.** Unified Gold now uses a shared plain-text formatter with escaped Telegram HTML rendered at delivery. It omits raw IDs and codes from user-facing text and suppresses a duplicate confirmation when its immediate rejection is already persisted. Real entry and exit messages still come from committed events. The inspector separates estimated round-trip cost per unit from recorded simulated trade cost.

### Example notification

Before, the messages used an inline technical format such as *PAPER · Unified Gold · NCCOGOLD2USD-USDT SHORT · entry rejected · Net reward-to-risk below configured minimum*, with diagnostics and IDs appended.

After, the 21:35 record is presented as:

> 🔴 GOLD | SHORT SIGNAL  
> Mode: Paper  
> Session: New York  
> Strategy: Reversal · Short  
> Entry: 3647.05  
> Stop Loss: 3653.93  
> Take Profit: 3627.73  
> Gross R:R: 1:2.81  
> Net R:R: 1:1.06  
> Required R:R: 1:1.25  
> ⚠️ Entry skipped  
> Reason: Trading costs reduce reward below the required minimum.

## Replay and verification

Used 10,080 actual BingX minute candles and 42 settled funding records, November 23–30 2026 UTC, end exclusive. Each policy used the same strategy parameters, cost assumptions and range.

| Setup / policy | Candidates | Confirmed | Executed | Rejected | Expired entry | Win rate | Net P&L | Profit factor | Drawdown | Expectancy | Modeled costs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Breakout Legacy | 68 | 31 | 6 | 25 | 0 | 66.67% | +8.35 | 4.12 | 3.37 | 1.39 | 2.23 |
| Breakout Smart Hybrid | 68 | 31 | 8 | 15 | 8 | 37.50% | +4.84 | 1.79 | 5.43 | 0.60 | 2.80 |
| Reversal Legacy | 46 | 14 | 0 | 14 | 0 | — | 0.00 | — | 0.00 | — | 0.00 |
| Reversal Smart Hybrid | 46 | 14 | 0 | 14 | 0 | — | 0.00 | — | 0.00 | — | 0.00 |

Breakout Legacy session entry counts and net USDT were Sydney **2 / +3.23**, Tokyo **1 / −2.50**, London **1 / +3.86**, New York **2 / +3.76**. Hybrid gave Sydney **3 / +0.65**, Tokyo **1 / −2.50**, London **2 / +2.94**, New York **2 / +3.74**. Legacy breakout rejected for below-minimum net R (13), open position (6), nonpositive reward (4) and arbitration (2). Hybrid rejected for open position (6), no viable limit (6), arbitration (2) and cooldown (1). Reversal Legacy rejected for nonpositive reward (6), below-minimum R (5), and invalid target after estimated fill (3). Hybrid had no viable limit for all 14. The comparison gives no reason to promote Hybrid to the saved runtime default.

Changed `binocular/api.py`, `bingx.py`, `entry.py`, `entry_research.py`, `gold_runtime.py`, `gold_unified.py`, `notifications.py`, `paper.py`, `telegram_transport.py`, `desktop/src/EntryDiagnostics.tsx`, `GoldReplay.tsx`, `GoldSession.tsx`, `Portfolios.tsx`, and the related regression tests. No files, databases or records were removed. No schema migration is required.

Executed `.venv/bin/python -m pytest -q`, Node 22 `npm --prefix desktop run build`, `git diff --check`, and the existing `.venv/bin/python -m binocular.entry_research` against the cached Gold candles and public funding endpoint. Tests cover the four recorded decisions, passive limit feasibility, all session/direction fixtures already in the suite, overlap, multi-page history and restart persistence. Final checks passed **151 tests and two subtests**, with zero test failures and a successful desktop build. A headless browser loaded an isolated fixture of the persisted 22:22 IST overlap and rendered both labeled profiles on one chart. A new natural runtime paper fill and delivery of the redesigned alerts to real destinations were not observed. The running backend and its saved policies were left in place. No real orders were submitted and live trading remains disabled.
