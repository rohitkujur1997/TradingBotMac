# TradingBotMac architecture, migration and verification

## Pre-change audit and priorities

The local baseline was commit `e6653fb` plus untracked Gold, Telegram, launchd, migration and test files. The public README described a single scanner account, the older strategy selector, and no current partial-exit controls. The working checkout already had an independent Asian Gold ledger, shared BingX WebSockets, bounded REST caching, a Keychain-backed Telegram outbox and an optional LaunchAgent. The local schema was `0005`. [Public repository and README](https://github.com/rohitkujur1997/TradingBotMac)

| Priority | Finding | Change |
| --- | --- | --- |
| P0 | The retired scanner could still calculate GG Shot signals and open orders. Historical approaches shared part of the old scanner ledger. | Removed its calculation, selection, chart overlay, replay dispatch, settings and Telegram routing. Exposed identifiable legacy records in a read-only archive. Preserved the existing scanner cash baseline. |
| P0 | The Gold worker assumed one-minute candles and one Gold ledger. | Added a strategy configuration interface with native interval, local bounds, profile and signal functions. Each Gold worker now uses its own tables and persisted settings. Both use the same paper state machine and chronological replay. |
| P0 | Simulated positions could only leave through automatic rules. | Added an explicitly portfolio-scoped manual close using a fresh completed mark and the expected open entry ID. Fees, spread and slippage apply. |
| P1 | Telegram had account scopes, but only one Gold account. | Mapped existing Asian preferences to the new stable ID, added distinct New York settings, independent opt-in Gold daily summaries and quiet-hour exceptions. Notification I/O stays outside market and execution paths. |
| P1 | Current health and replay were oriented around one Gold session. | Added separate workers, heartbeat displays, trial windows and history. Both continued to use the existing shared bounded REST cache and multiplexed WebSocket. |
| P2 | The dashboard needed distinct strategy entry points and legacy account visibility. | Kept the dark shell, paper portfolio cards, strategy-specific navigation, selectable replay, read-only legacy archive and existing chart and liquidity workspaces. |

There are no exchange order submission routes for these strategies. The pre-existing read-only exchange account view remains separate. The backend still binds to loopback and keeps a single-instance lock per database path.

## Active portfolio mapping

| Stable ID | Account storage | Signal engine |
| --- | --- | --- |
| `binocular` | Existing `paper_position` and `paper_order` | Existing closed-candle Binocular indicator and next-candle follow-through |
| `gold_asian_reversal` | Existing `gold_state`, `gold_event` and `gold_candle` | One-minute morning sweep and close back through VAH or VAL |
| `gold_ny_breakout` | New `ny_gold_state`, `ny_gold_event` and `ny_gold_candle` | Fifteen-minute breakout against a frozen New York opening-range profile |

Each account starts from 1,000 virtual USDT by default. Settings are independent. Existing Gold Asian accounts retain their initialized cash baseline. Both dedicated Gold accounts have one concurrent position each. Binocular has configurable portfolio-wide limits and one position per symbol. These are independent caps, so all three can hold XAUUSDT at the same time. Equity and execution history are separate. The overview aggregates metrics for display.

### New York opening-range interpretation

The defaults are 09:30–16:00 America/New_York with a 09:30–10:30 opening range. Daylight saving is derived from the IANA timezone. Settings accept exchange-aligned 15-minute boundaries. The opening range must have all its required completed candles. Its profile freezes at the final opening candle and excludes every later candle. The first eligible completed candle closing above VAH or below VAL can signal. The opposite boundary is the stop. The target is 1.5 times the initial price risk from the signal close, before modeled execution costs. A new episode requires a completed close back inside the area while flat, and the per-session trade cap still applies. The strategy does not force an exit at the entry cutoff.

The exact video times and repeated-entry rules were unspecified. These are experimental opening-range rules. The Asian default 05:30–05:45 IST profile is also experimental. Both strategies use **OHLCV-estimated** volume profiles. Tests verify known bin, POC and value-area results. They do not measure real trade-by-trade error because a complete corresponding trade feed was not verified. [BingX Gold contract](https://bingx.com/en/tradfi/perpetual/NCCOGOLD2USD-USDT)

## Backup and migration

The pre-change checkpoint is `/tmp/tradingbot-three-strategies.zZGpKa`. It contains a tracked diff, an archive of untracked source and online backups of both SQLite files. Both backup integrity checks passed. SQLite settings retain Telegram's configuration, while Keychain secrets are held separately.

Revision `0006` adds the New York tables and an archive table for identifiable legacy open scanner positions. It leaves historical order rows in place, exposes dedicated historical and identifiable four-target orders through the archive, and excludes those orders from the active history view. The stabilization audit isolated the archived fills from Binocular cash, risk limits and performance without rewriting those order rows. Active legacy positions are removed **from settlement eligibility** and retained in the archive. Existing Asian capital, events, checkpoint and session settings are kept in place. Pending archived strategy notifications are cancelled. A previously selected retired strategy is mapped to Binocular with its worker paused. Restore the backed-up database, with the backend stopped, if application rollback is necessary.

## Startup on macOS

Run from the repository root using Python 3.11+ and Node.js 22+.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
npm ci --prefix desktop
.venv/bin/python -m uvicorn binocular.api:app --host 127.0.0.1 --port 8765
```

In a second terminal run either the browser dashboard or the Tauri development window. Tauri also requires Rust and the Xcode command-line tools.

```sh
npm --prefix desktop run dev
# Or
(cd desktop && npm run tauri -- dev)
```

Open **Paper Portfolios → Accounts** and start the desired strategy. To opt into login startup, stop the foreground backend and use these operations as needed:

```sh
.venv/bin/python -m binocular.service enable
.venv/bin/python -m binocular.service status
.venv/bin/python -m binocular.service stop
.venv/bin/python -m binocular.service start
.venv/bin/python -m binocular.service disable
```

The backend can run with the dashboard closed. macOS retains normal control of system sleep and shutdown. No login agent is installed or enabled automatically.

## Verification and follow-up

Run `.venv/bin/python -m pytest -q` and `npm --prefix desktop run build`. Automated coverage includes the Binocular regression suite, estimated profiles, DST and aligned windows, no-lookahead breakout, replay holdout, independent ledgers, partial exits, costs, stale manual marks, archive migration and restart deduplication, Telegram with mocks and launchd management. The production frontend build is the repository's frontend check.

Permanent missing data pauses settlement at the verified checkpoint. The app has no workflow to reconstruct unobserved prices. The legacy Binocular report preserves its original indicator-driven fills. Replay Lab’s current Binocular paper-rules model shares the running execution engine, including partial exits and trails. Gold runtime and replay share the execution logic. Telegram retries can deliver a duplicate if acceptance occurred before a network timeout. Live extended CPU and memory load, native Tauri UI interaction, and sleep/wake reliability need separate soak testing. No profitability conclusion follows from the test fixtures or short public samples.

### Public-data replay check

The comparison used four complete local session windows, November 24–27, 2026. Asian used 5,760 one-minute candles beginning at local midnight and New York used 384 fifteen-minute candles over the matching New York session dates. Each fetch returned 24 funding records. P&L and drawdown are simulated USDT.

| Strategy and profile | Closed trades | Win rate | Profit factor | Expectancy | Max drawdown | Average hold | Net P&L |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Asian 05:30–05:45 IST | 2 | 50% | 0.056 | −0.91 | 1.92 | 44 min | −1.82 |
| Asian 05:15–05:30 IST | 1 | 0% | 0.000 | −5.00 | 5.00 | 12 min | −5.00 |
| New York 09:30–10:30 ET | 4 | 25% | 0.434 | −2.04 | 14.44 | 491 min | −8.18 |
| New York 09:30–11:00 ET | 4 | 50% | 1.327 | +0.78 | 10.02 | 503 min | +3.13 |

The two New York windows each closed two losing trades in the final two sessions used as the holdout, with net results of −9.44 and −9.46 USDT respectively. Window duration was fixed before replay. This sample provides no basis for choosing a profitable strategy.

A synthetic arm64 warmup processed 24 streams and 11,520 candles in 0.364 seconds with 102.4 MiB peak process RSS. Twenty-four identical concurrent clock reads made one mocked upstream request. These measurements cover warmup and cache deduplication, not sustained Tauri or exchange load.

### Changed areas

- Strategy and runtime code in `binocular/gold.py`, `gold_ny.py`, `gold_runtime.py`, `strategy.py`, `paper.py` and `replay.py`. The obsolete indicator implementation file was removed.
- Portfolio and migration code in `binocular/api.py`, `portfolio.py`, `persistence.py` and `migrations/versions/three_strategies.py`.
- Notification routing in `binocular/notifications.py` and `desktop/src/TelegramSettings.tsx`.
- Dashboard changes in `desktop/src/main.tsx`, `Shell.tsx`, `GoldSession.tsx` and `Portfolios.tsx`.
- Verification in `tests/test_gold.py`, `test_gold_ny.py`, `test_notifications.py`, `test_runtime.py` and `test_strategy.py`.
