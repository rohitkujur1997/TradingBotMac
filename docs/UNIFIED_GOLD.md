# Unified Gold implementation report

Unified Gold is available for paper trading and historical replay on BingX `NCCOGOLD2USD-USDT`. It starts paused. The application exposes no Unified Gold live-order route.

## Repository and migration

Before the upgrade, the FastAPI backend ran separate Asian and New York Gold workers using the same public BingX client, WebSocket multiplexer, and `GoldPaper` simulator. The Asian strategy used one-minute bars to observe morning direction, then built a profile for 05:30–05:45 IST. It looked for a sweep and reclaim against the morning move, with a sweep-extreme ATR-buffered stop and a target at the opposite value-area boundary. The New York strategy used 15-minute close transitions outside a frozen 09:30–10:30 New York profile, with a stop at the opposite boundary and a 1.5R target. Its optional previous-session baseline selected the preceding calendar date and could miss the most recent complete session after a gap or closure. Both workers already derived today's date automatically. Manual dates came from the historical research UI.

The new worker uses the existing runtime, Gold paper execution, volume-profile calculation, public feed, research candle cache, local endpoints, notifications and supervisor. The legacy signals and historical accounts remain available. A previously enabled legacy worker with a position can manage that position without taking new entries. A flat legacy worker is retired. No existing ledger is transferred to the new virtual account. Binocular strategy and scanner logic were preserved.

Migration `0010` adds the Unified Gold checkpoint, event ledger and bounded chart cache to the existing SQLite database. Startup uses the existing verified migration backup workflow. The configuration and full paper checkpoint include pending signals, profile state, position costs, cursor and risk lockout. Each reconciled candle, checkpoint and its event batch are committed together. The paper-reset workflow includes the new account in its preview and backup.

| Source | Change |
|---|---|
| `binocular/gold_unified.py` | New session calendar, profile lifecycle, signal confirmation, arbitration and instrument constraints |
| `binocular/gold_research.py` | New reproducible public-data baseline and eight-combination report |
| `binocular/migrations/versions/unified_gold.py` | New additive SQLite migration |
| `binocular/gold_runtime.py`, `binocular/api.py` | Worker lifecycle, exact-contract paper and replay endpoints, local dashboard state and emergency stop |
| `binocular/paper.py`, `binocular/replay.py`, `binocular/portfolio.py` | Shared sizing and position management, chronological replay and closed-trade reporting |
| `binocular/paper_reset.py`, `binocular/notifications.py`, `binocular/macos_notifications.py` | Existing backup/reset and notification integration |
| `desktop/src/GoldSession.tsx`, `Shell.tsx`, `main.tsx`, `TelegramSettings.tsx` | Unified workspace, playback report and existing navigation and alert preferences |
| `tests/test_gold_unified.py`, `tests/test_runtime.py`, `tests/test_vnext.py` | Unified regressions plus expected portfolio and database revision updates |

## Strategy and portfolio decisions

| Window | Local IANA timezone | Default hours |
|---|---|---|
| Sydney | Australia/Sydney | 08:00–17:00 |
| Tokyo | Asia/Tokyo | 09:00–18:00 |
| London | Europe/London | 08:00–17:00 |
| New York | America/New_York | 09:30–16:00 |

These are configurable research windows. They use local weekdays and explicitly configured closed dates. They are separate from exchange availability. The exception list can represent holidays, and the runtime detects missing or stale candles. BingX reports that TradFi Gold can trade around the clock, with possible temporary closures. [BingX TradFi availability](https://bingx.com/en/support/articles/15593776879887/)

- **Profiles.** Each instance has an ID based on the session name and UTC opening timestamp. The opening profile freezes after 60 complete minutes by default. A developing profile updates every 15 minutes. The simulator spreads candle volume uniformly across each high–low range and derives the 70% value area across 40 bins. A complete prior session can serve as either the last same-session reference or the last chronological reference. References use completed windows that ended by the current opening. Entry rules use the opening profile.
- **Breakout.** A completed 15-minute close must establish acceptance beyond VAH for a long or below VAL for a short. The next five-minute close must continue farther in that direction and remain outside the boundary. The protective stop is the broken boundary plus a 0.25 ATR buffer on the adverse side. The default target is 2R from the confirmation price.
- **Reversal.** A 15-minute bar must sweep exactly one boundary without prior acceptance and close back into the value area. The next five-minute close must continue toward the POC and stay inside value. A reversal short uses a stop above the sweep high. A long uses a stop below the sweep low. Both include the same ATR buffer and target the POC.
- **Context and arbitration.** The last completed hour supplies direction and range for the dashboard. It does not gate entries. Opposite-direction candidates across overlapping sessions cancel each other. Same-direction candidates compete on gross reward-to-risk, with configuration order breaking ties. Net reward-to-risk is checked against modeled costs before an entry can pass. One position can be open at a time.
- **Sizing.** The initial virtual balance is 1,000 USDT. Defaults use 0.25% planned trade risk, 1% daily realized loss, a 25% margin cap, 1× virtual leverage with a 3× paper ceiling, 10% realized drawdown, and three entries per UTC day. Daily risk includes fees and observed funding. Size is limited by individual risk, remaining day loss budget and virtual margin, then rounded down to the exchange quantity precision. Exchange minimum quantity and notional are required. The model uses quoted-asset quantity for virtual P&L.
- **Lifecycle.** One-minute closed data drives paper management. When stop and target both fall inside the same bar, the stop wins. Stop gaps fill at the worse of the stop and the open before costs. A failed breakout exits when a completed five-minute bar closes back across its broken boundary. Cost-aware breakeven begins at 1R by default. Partial targets and subsequent ATR trailing are configurable. No additional entries or averaging down are active. The realized daily lockout persists until the next UTC day.
- **Recovery.** While flat, a gap invalidates affected session profiles. An open paper position waits for missing-minute backfill rather than guessing an exit. On restart, the worker loads the checkpoint and resumes from the persisted cursor. Only a fresh confirmation can open a new paper position. A paused worker retains the position and cursor. Its supervisor respects emergency stop.

## BingX verification

Public probes returned the exact `NCCOGOLD2USD-USDT` listing, contract ID 101773, USDT settlement, a listed size of 0.0001, quantity precision of four decimals, price precision of two decimals, minimum quantity of 0.0006, and minimum notional of 2 USDT. The listing reported active API open and close flags. Public quote endpoints returned last, mark and index prices, one-minute history, four-hour funding and historical funding records. The listed size field and precision alone do not establish a live lot multiplier or a guaranteed tick increment. [BingX API documentation](https://bingx-api.github.io/docs/) · [Exact BingX instrument page](https://bingx.com/en/tradfi/perpetual/NCCOGOLD2USD-USDT)

Account-specific leverage tiers, maintenance margin, Cross and Isolated availability, position modes, price tick and lot semantics, support for individual protective order types, partial fills, reduce-only behavior, liquidation distance and signed exchange reconciliation remain unverified. The project still has its separate legacy live adapter. Unified Gold paper flows use public data and local simulated fills.

## Historical research

Reproduce with `.venv/bin/python -m binocular.gold_research` from the repository root. The default run covers November 23, 2026 00:00 UTC through November 30, 2026 00:00 UTC, end exclusive. BingX REST returned all 10,080 expected minutes, with 42 funding records. The NY baseline uses complete 15-minute aggregations. Candle SHA-256 was `32dfe45a62e30da71bfe4067801b221056eeba1f13457717dabbab772b97c379`.

The model applies 5 bps fee, 2 bps slippage and half of a modeled 2 bps spread each way, plus returned funding. Entries use modeled execution at the confirmation close. These costs are assumptions. The replay does not simulate a market order book, queue position, partial exchange fills, or liquidation. Baselines used their preserved defaults, including different risk policies, so the comparison does not isolate the effect of signal rules.

| Run | Closed trades | Net P&L (USDT) | Net expectancy (USDT) | Profit factor | Maximum drawdown (USDT) |
|---|---:|---:|---:|---:|---:|
| Asian reversal baseline | 2 | −1.82 | −0.91 | 0.06 | 1.92 |
| New York opening breakout baseline | 5 | −3.72 | −0.74 | 0.74 | 14.50 |
| Unified, shared Gold portfolio | 6 | +8.35 | +1.39 | 4.12 | 3.37 |
| Sydney breakout, isolated | 2 | +3.21 | +1.60 | Undefined | 1.55 |
| Tokyo breakout, isolated | 2 | +0.86 | +0.43 | 1.34 | 2.89 |
| London breakout, isolated | 1 | +3.87 | +3.87 | Undefined | 2.56 |
| New York breakout, isolated | 3 | +6.31 | +2.10 | 36.44 | 1.49 |
| Sydney reversal, isolated | 0 | 0.00 | Undefined | Undefined | 0.00 |
| Tokyo reversal, isolated | 0 | 0.00 | Undefined | Undefined | 0.00 |
| London reversal, isolated | 0 | 0.00 | Undefined | Undefined | 0.00 |
| New York reversal, isolated | 0 | 0.00 | Undefined | Undefined | 0.00 |

Undefined profit factor indicates zero gross closed-trade losses. Isolated runs use separate capital and their totals do not represent the shared portfolio. The fixed final two UTC days produced zero trades and one candidate below the net reward-to-risk limit. The slice consisted mostly of weekend closures in the strategy calendar. There is no meaningful out-of-sample performance estimate. This sample does not validate profitability, reversal effectiveness or parameter selection.

## Operation and verification

1. Start the backend and desktop using the [README macOS instructions](../README.md#run-on-macos). Open **Unified Gold** and select **Start Gold paper trading**. The dashboard displays IST session times, profiles, confirmation activity, positions and feed status.
2. Select **Unified Gold**, open **Strategy**, enable Advanced controls if needed and review risk. The local settings API supports session definitions, closed dates and manually supplied UTC economic-news blackout intervals. Configuration stays fixed for the current UTC ledger day and any open position. Initial virtual capital applies to a fresh account.
3. Open **Backtesting → Replay** with Unified Gold selected. Enter an IST date range of up to seven days. Use the replay output for cost-adjusted results and chronological windows. Use the command-line report for isolated combinations and legacy baseline comparisons.
4. Close the dashboard freely while the backend runs. To start at login, use the existing `.venv/bin/python -m binocular.service enable` LaunchAgent command. This is user-controlled. Processing stops while the Mac sleeps or is powered off. On return, check **System health** for heartbeat, feed and recovery status.
5. Use **Pause Gold paper trading** to suspend this worker. The global **Emergency stop** suspends paper processing and disables starts until cleared. It does not liquidate paper positions. Manual paper close requires a fresh completed mark and can be performed from the portfolio position view.

Verification included the original 93-test baseline, the Python regression suite, the TypeScript/Vite build, current public BingX metadata and historical data, and a simulated exchange recovery through a reopened SQLite ledger. The regression suite covers DST and overnight windows, profile freezing and data gaps, breakout and reversal confirmation, precision and minimum sizing, daily lockout, and duplicate prevention. End-to-end app interaction in the native window, long-running macOS power-cycle recovery and alert delivery against live providers were outside this verification.

## Outstanding acceptance criteria

Paper operation and deterministic replay are implemented. The full live acceptance criteria remain open. A production deployment still needs authenticated reconciliation, liquidation and margin modeling, independently verified protective orders, pending and partial live fill management, and a verified emergency exit. No real exchange orders were submitted. Any future activation requires those capabilities, passing operational tests and explicit user authorization.

Research still needs a longer representative sample, an out-of-sample range with trades, an independently documented economic calendar feed, trade-level volume validation, tested market regime and volatility rules, and systematic timeframe, parameter and early-exit comparisons. Continuous independent virtual workers for all eight combinations, controlled pyramiding, and mandatory session-end or maximum-duration exits remain pending. The session and economic event exception lists are currently configured inputs. Public API failures and missing candles alone cannot establish the reason for a venue closure.
