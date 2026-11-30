# Unified Gold functional audit

Audited clean revision `5be22db` (gold unifiedpush3), including Smart Entry and the earlier cost-diagnostics changes. Read the active local SQLite database in read-only mode. Tests and the public-feed smoke run used isolated databases and mock destinations. No production configuration or balance was changed.

## Defects found and fixed

| Area | Defect | Fix |
|---|---|---|
| `binocular/gold_runtime.py`, `GoldRuntime.reconcile` | A flat restore usually began at UTC midnight once a cursor existed. An overnight window already underway could lose its opening segment. A startup with a caught-up cursor could also return before attaching the market subscription. | Find the earliest relevant configured session start and merge it with the existing cursor. Attach the shared market listener before returning from the caught-up branch. |
| `binocular/gold_unified.py`, `UnifiedGoldConfig.evaluate` | Candidate and arbitration traces were replay-only, so runtime analytics missed setups, unsuccessful follow-through and suppressed candidates. Session starts and incomplete endings had little persisted lifecycle information. | Persist those events on the existing runtime journal. Store session window, local date, actual opening profile, and available previous-session references. Entry arbitration continues to use the existing selection logic. |
| `binocular/gold_runtime.py`, `run`, `on_status`, `publish_sync` | A socket callback could announce restoration before required candles and profiles were recovered. Ordinary recoveries lacked a synchronized state summary. | Publish one state-aware summary after the completed-candle cursor catches up. Label unavailable profiles explicitly. Report a recovery failure once per failure period and publish a fresh summary after recovery. |
| `binocular/notifications.py`, `paper_notice` | The shared dispatcher silently dropped ordinary Gold entry rejections. Pending and expiry records had no routing. | Route structured Gold decisions and session lifecycle events through existing Telegram and macOS queues. Repeated pending updates share a per-signal notification ID. Entry is a separate notification from confirmation. |
| `binocular/paper.py`, `GoldPaper.step` | A quote-based fill can occur inside a minute. Funding earlier in that minute could be booked against the new position. | Require the position's recorded opening timestamp to precede or equal settlement. Persist wallet, quantity, protection and cost fields for notifications. Candle-derived recovery exits are labeled as estimates. |
| `desktop/src/GoldSession.tsx` | The workspace chart displayed confirmation and entry markers, but omitted most exit and rejection markers. Pending and decision state were buried. | Add distinct chart markers, current pending entry and latest rejection, and session activity in the existing workspace. Counts cover the latest returned events, with the scope shown in the UI. |

No trade thresholds, execution defaults, Gold session calendars, quantity units, leverage, capital allocation, position limits, SQLite schema, or Binocular strategy logic were changed.

## Verification matrix

| Requirement | Status and evidence |
|---|---|
| Session selection, timezone and calendar | **PASS** for automatic IANA session selection, DST and overnight boundary fixtures. Runtime overlap handling uses all active configured windows. Historical replay exercised same-direction arbitration. **NOT VERIFIED** for prolonged simultaneous live sessions, every holiday, and venue schedule changes. |
| Exact Gold market and availability | **PASS** for public listing, bid/ask, completed 1m data and funding. The contract was active with API open/close flags true, two price decimals, four quantity decimals, minimum 0.0006 Gold units and 2 USDT, listed size 0.0001, maker 0.02% and taker 0.05%. Funding interval was four hours. Quantity is already expressed in base units, so the listed size is not applied a second time. Signed trading capability is **NOT VERIFIED**. |
| Opening profile initialization and restart | **PASS** for an active-session public-feed cold start, an overnight restart with a persisted cursor, freeze deduplication, and incomplete profile suppression. Volume profiles use OHLCV estimates. |
| Breakout long and short, reversal long and short | **PASS** for all 16 session/family/direction combinations in deterministic fixtures. Each exercises 15m setup, five-minute follow-through or failed confirmation, stop and target geometry, order admission and duplicate prevention. Production signals still use the existing 1h descriptive context and 1m execution. Breakout follow-through is continuation beyond value, not a mandatory price retest. |
| Exposure, guardrails and old cost rejection | **PASS** for virtual sizing, risk and quote admission and single-position enforcement in tests. The observed London short had 3.816 USDT gross reward and −2.04263 USDT net reward per Gold unit with recorded costs. A valid price bracket is necessary but can still fail net reward. |
| Automatic Legacy, Market, Limit and Smart Hybrid paper entries | **PASS** in isolated worker fixtures with quote and contract metadata. Restart and replay use the same paper ledger. Paper Limit is a simulated policy with no exchange queue. **NOT VERIFIED** for a newly approved trade on the real-time feed during this audit. |
| TP, SL and position persistence | **PASS** for exact touch, gap stops, both directions, closed-position persistence, early exit, wallet accounting and stop-first handling when the candle touches both thresholds. Completed 1m OHLC drives paper protection. Exact tick ordering is unavailable. Dedicated tests cover protection movement in existing paths, but a real-time breakeven, trailing or partial exit is **NOT VERIFIED** in this audit. |
| Additional entries, partially filled exchange order recovery, and session-end exit | **NOT VERIFIED**. These capabilities are not implemented as a signed exchange lifecycle by the Gold paper engine. No notification fabricates those events. |
| Recovery and duplicate prevention | **PASS** for isolated position restart, flat overnight recovery and duplicate suppression in SQLite. **NOT VERIFIED** for actual Mac sleep/wake, protected positions during an extended BingX outage, or a real WebSocket reconnection with the updated worker. |
| Automatic Telegram and macOS notifications | **PASS** for queueing, deduplication across restart, and mock delivery of new Gold events. The existing live ledger records successful prior deliveries. **NOT VERIFIED** for an external delivery of the new notification forms. |
| Dashboard and replay | **PASS** for API event shapes, replay prefixes without future candle information, and TypeScript/Vite build. **NOT VERIFIED** for visual inspection in the native window during this audit. |

## Real market observations

The running paper database showed Gold enabled in Paper mode, emergency stop clear, and an advancing position-manager cursor. It held zero Gold positions and no Gold fills. It recorded two frozen profiles, one session completion, one confirmed setup and one entry skip. Gold notification history recorded six Telegram connection sends, one completion, one profile and one confirmation. macOS recorded the analogous accepts. These are delivery status records, not evidence that a phone or desktop displayed each notification. The application data directory contained no service log files. The persisted events established actual execution state.

The upgraded isolated worker queried real BingX REST data, registered the shared `NCCOGOLD2USD-USDT@kline_1m` subscription, and caught up to 30 November 2026 16:05 IST. It froze three profiles, completed two sessions, and identified 13 candidates, three confirmations and three skipped entries during catch-up. The London profile was VAH 3663.682, VAL 3657.666 and POC 3659.734. The mock recorder received one startup synchronization summary with the previous Sydney reference and zero positions. The fixture recorded subscription registration. It did not connect a new WebSocket transport to BingX.

## Historical replay

The existing CLI replay used 10,080 BingX one-minute bars and 42 funding records over November 23–30, 2026 UTC, end exclusive.

| Setup | Legacy | Market | Limit | Smart Hybrid |
|---|---:|---:|---:|---:|
| Breakout closed trades | 6 | 6 | 4 | 7 |
| Breakout net P&L (USDT) | +8.35 | +8.35 | −0.04 | +6.93 |
| Reversal closed trades | 0 | 0 | 0 | 0 |

The experiment did not demonstrate reversal performance or a portfolio-level profitability improvement. The candle model estimates fills and does not reproduce queue priority or actual exchange partial fills.

## Files and commands

Updated `binocular/gold_runtime.py`, `gold_unified.py`, `paper.py`, `notifications.py`, `desktop/src/GoldSession.tsx`, `TelegramSettings.tsx`, and the existing entry, runtime and notification tests. Added `tests/test_gold_runtime_audit.py` and this report. Removed no files.

Ran `.venv/bin/python -m pytest -q`, `npm --prefix desktop run build`, `git diff --check`, and `.venv/bin/python -m binocular.entry_research --cached-db /tmp/tradingbot-cleanup-qa/smoke.sqlite`. Full suite **145 passed, zero failed, and two subtests passed**. The baseline was 122 passed and two subtests passed. An isolated public-BingX REST smoke test used a temporary ledger and a recording-only notification destination.

The app's existing notification preferences control actual delivery. Service startup, reconnection handling and Gold notifications use the existing workers and persistent channel queues. No real order was sent and live trading remains disabled. The running backend was left in place during the audit.

[BingX public contract and market data reference](https://raw.githubusercontent.com/BingX-API/api-ai-skills/main/skills/swap-market/api-reference.md)
