# Verification report

## Backend

Command `.venv/bin/python -m pytest -q`

Result **30 passed** and **2 subtests passed** with Python 3.14 on macOS. Starlette emitted one deprecation warning for its test-client HTTP transport. Automated tests use temporary databases and mock exchange transports.

| Area | Cases exercised |
|---|---|
| Indicators | EMA, ATR, VWAP, RSI, ADX, and prior-day expected move against analytical reference values |
| Signal state | Closed-bar entry, long and short follow-through exactly once, equal-price failure, stop-before-target priority, and cooldown boundary |
| Market data | Gap blocking and backfill, deduplication, complete interval aggregation, incremental advancement, and WebSocket reconnect and heartbeat |
| Paper | Symbol locking across timeframes, stale data, leverage and cash limits, duplicate intents, separate simulated fills, restart, and persisted protective levels |
| Replay | Follow-through comparison and non-overlapping chronological windows |
| Account and live | Read-only signed requests, live disabled by default, approval expiry, ambiguous submission status lookup, partial fill, and restart idempotency with a mock gateway |
| Shared public transport | Subscription deduplication, channel fan-out and heartbeat |
| Liquidity archive | Inactive-page recording, restart persistence and pre-close replay lookups |
| Risk quote | Direction validation, fees and slippage, execution limits kept separate |
| Local API | Origin and content-type enforcement, settings validation, and persistent emergency stop |
| Page data flows | Watchlist, strategy and risk saves, chart, replay, paper fills and positions, and mock account positions through FastAPI |

Full TradingView numerical parity requires a TradingView export with matching candle, session, and contract inputs. No binding to a real account or exchange order submission was tested.

## Frontend

Command `npm --prefix desktop run build`

Result **passed** TypeScript and Vite production builds. After installing Rust and Cargo, `cargo check --manifest-path desktop/src-tauri/Cargo.toml` passed and Tauri built and launched the native development process on Apple Silicon. A distribution bundle was not built or signed.

See [refactor audit and measurements](docs/REFACTOR.md) for the live smoke test and unresolved visual and profiling checks.

## vNext verification

- Backend `pytest -q` passed 75 tests and 2 subtests. Starlette emitted one deprecation warning for its HTTP test client.
- Frontend `npm --prefix desktop test` passed 3 tests. `npm --prefix desktop run build` passed TypeScript and Vite.
- Reset coverage uses temporary databases. No live paper reset was triggered.
- See [vNext audit and operations](docs/VNEXT.md#verification-and-research) for the public BingX comparison and arm64 benchmark.
- A temporary macOS LaunchAgent passed plist validation, started, answered its health API, and unloaded. One idle sample was 0.3% CPU and 88,176 KiB RSS.
- Live database migrated from `0006` to `0007`. SQLite quick-check passed and every checkpoint paper event row was present afterward.

## Replay Lab verification

- Backend covered indexed pagination and cache reuse, missing candles, holdout isolation, embargo boundaries, cooperative experiment cancellation, and replay API separation from paper accounts.
- Frontend covered future-candle hiding, higher-timeframe bucket completion, stop-first ambiguous fills, isolated and cross collateral, reserve limits, and fee and funding accounting.
- See [Replay Lab](docs/REPLAY_LAB.md#public-data-benchmark) for the public historical data smoke test.
- Backend final run passed 79 tests and 2 subtests, with one Starlette test-client deprecation warning.
- Frontend final run passed 8 tests. TypeScript checking and the production Vite build passed.
- Live SQLite migration `0007 → 0008` preserved the checkpoint paper event rows. Two New York replay requests each returned 96/96 visible candles and funding records. The second downloaded zero candles and reused 230 native rows including warm-up.

## Native notification verification

- 81 backend tests and 2 subtests passed. The run emitted one Starlette test-client deprecation warning.
- 8 frontend unit tests passed. TypeScript, the production Vite build, and a debug Tauri .app bundle built successfully.
- The Swift helper compiled and passed strict code-signature verification. macOS reported authorized alerts for `local.binocular.terminal.notifications`.
- A temporary user LaunchAgent submitted a native test with no Tauri process running. macOS accepted the alert on attempt one, and the test unloaded the LaunchAgent afterward.
- With the Tauri process stopped, the real backend also submitted a test that macOS accepted on the first attempt. The user clicked the alert in Notification Center and confirmed that it reopened the built Tauri app on Notifications. The native accessibility tree independently showed the Notifications tab selected and the accepted test row.
- The live SQLite migration to `0009` preserved checkpoint paper event IDs, Telegram outbox IDs, and Telegram settings.

## Backtest workflow verification

- 83 backend tests and 2 subtests passed. 10 frontend tests passed, including IST conversion and full-candle alignment.
- The same public BTC-USDT 15-minute backtest closed seven trades at 1× with either capital setting. Realized P&L was −22.9709 USDT with 1,000 USDT and −45.9418 USDT with 2,000 USDT.

## Local working-tree stabilization · 29 November 2026

The audit included Git-tracked and untracked application sources, tests, migrations and documentation. FastAPI registers 40 direct application routes and the research router. Startup opens the database under an exclusive backend lock, starts liquidity maintenance and the notification collector, sender, command poller and macOS delivery worker, and resumes opted-in paper workers. The public socket starts when a listener attaches. The Tauri entry point opens the webview. The Python process and the native notification helper have separate entry points.

| Feature | Status | Integration and evidence |
|---|---|---|
| Binocular, Gold Asian and Gold New York paper portfolios | Working | `binocular/paper.py` and `binocular/api.py` use three ledgers and independent settings and metrics. `tests/test_gold_ny.py` opens the same contract in all three accounts. `tests/test_runtime.py` covers restart, deduplication, risk, and archival migration. |
| GG Shot retirement | Working | `binocular/migrations/versions/three_strategies.py` archives identifiable open positions. The archive route preserves identifiable historical orders. `tests/test_runtime.py` verifies its execution routes reject the retired strategy and archived P&L has no effect on Binocular cash or drawdown. |
| Migration and paper reset | Working | Nine unique revisions with one head, `0009`. A seeded order survived an upgrade from each revision. `tests/test_vnext.py` verifies failed DDL rollback, retained backup, reset confirmation, missing-backup rejection and restart idempotency. The current database was copied read-only through SQLite and tested on the copy. It was already at head. |
| Gold workspaces and portfolio controls | Working | `desktop/src/main.tsx`, `GoldSession.tsx` and `Portfolios.tsx` mounted in an isolated browser against FastAPI. Backend tests cover strategy settings, enable/stop and scoped manual close. |
| Replay Lab and walk-forward | Working | `desktop/src/ReplayLab.tsx` reached strategy and manual modes in the browser. `tests/test_research.py`, Gold replay tests, and `desktop/tests/replaySimulation.test.mjs` cover chronological replay, holdout/embargo isolation, cache reuse, cancellation and completed-candle fills. |
| Telegram and macOS notification delivery | Partially working | Browser reached both settings tabs, including the portfolio Telegram shortcut. `tests/test_notifications.py` and `tests/test_macos_notifications.py` cover mocked delivery, retries, deduplication, preferences and routing. The Swift bridge type-checks. Real sends, banners and click-through were outside this run. |
| Gold scheduling, BingX socket and restart | Partially working | `binocular/gold_runtime.py`, `sessions.py` and `bingx.py` have fixture coverage for DST, reconnect, shared subscription fan-out, gap recovery, deduplication and post-cutoff backfill. The live exchange and sleep/wake soak remain unverified. Gold can resume open positions across sessions and can finish backfilling a started session on the same local date. |
| LaunchAgent and native frontend | Partially working | `binocular/service.py` has opt-in lifecycle tests. The local agent was disabled. TypeScript, Vite, Cargo check and the Tauri debug build passed. Native window interactions and signed distribution were outside this run. |
| Legacy GG Shot effects and portfolio Telegram shortcut before stabilization | Broken, fixed | Legacy fills contaminated accounting and the shortcut opened an unmapped pane. The archive regression and browser shortcut checks pass after the fixes. |
| Live order adapter | Not connected | `binocular/live.py` is exercised against test doubles. Paper workers have no production submit route or dependency on this adapter. |
| Complete trade-level Gold history and venue holiday feed | Missing | The Gold profiles use OHLCV estimates. `tests/test_gold.py` verifies unavailable trade-level input is rejected. `sessions.py` infers availability from recent completed candles rather than a venue holiday feed. |

Current checks passed with **87 Python tests and 2 subtests**, **10 frontend tests**, TypeScript, Vite production build, offline Cargo check, Tauri debug build without bundling, Swift type-check, and an isolated Chromium page smoke test. The browser exercised Gold navigation, portfolio history rendering, the Telegram shortcut, macOS settings, reset preparation and cancellation, and Replay Lab mode switching. Starlette emitted one HTTP test transport deprecation warning. The running foreground app was left on its existing process. No reset was confirmed against the user's database.

Read-only health checks of the existing foreground process showed the scanner connected to BingX and emergency stop clear. Both Gold workers were enabled and running. Asian was past its session and New York was waiting for its session, with neither Gold listener reporting an active socket. This was a point-in-time check of the existing process.

## Professional readiness audit · 29 November 2026

The audit started from a clean `main` at `3d1a45d`, equal to the local `origin/main` reference, with 98 tracked files and zero untracked files. The six requested documents were reviewed before implementation. The public README showed the three portfolios and Replay Lab, but its navigation and verification notes lagged the working tree. The published page and the local remote-tracking reference were checked separately. [Public repository](https://github.com/rohitkujur1997/TradingBotMac)

| Phase | Findings and changes | Verification | Remaining |
| --- | --- | --- | --- |
| 1. Correctness | `binocular/paper.py` now owns the same settle-before-signal transition used by scanner and Replay Lab. The Binocular scanner honors the reset floor explicitly. Both notification channels reject delayed callbacks from an earlier generation, and Binocular summaries exclude archived GG Shot orders. Replay rejects candles ending after the cutoff, and prior Gold profiles must have closed before use. | `tests/test_research.py` compares runtime and replay fills including partial exit, trailing update and stop, and checks as-of truncation. Existing Gold/DST, restart, three-account isolation, archive and Alembic rollback tests pass. `tests/test_macos_notifications.py` checks generation isolation. | Paper-rule studies replay one contract and timeframe. They use current contract minimums and the running Binocular ledger’s cost model, which excludes funding. Legacy comparison remains available. |
| 2. Automation | `binocular/supervision.py` watches opted-in workers separately, detects stopped/stuck tasks, flags stale scanner data, warns after repeated failures and shows observability in System health. Recovery respects explicit pause, reset and emergency stop. Existing session scheduling, market validation, durable checkpoints and daily/session summaries were reused. | `tests/test_vnext.py` simulates a stuck worker, preserves healthy and disabled workers, and advances 24 hours of healthy checks. Existing network recovery and headless notification tests use fixtures. | A real macOS sleep/wake and live session-boundary soak remains outstanding. Native banners and Telegram delivery were outside this run. |
| 3. Workspace | `desktop/src/Shell.tsx` adds keyboard page search and omits Liquidity Map navigation on Gold pages. `Portfolios.tsx` adds worker health and first-use guidance. `ReplayLab.tsx` adds a persistent same-axis comparison pane with completed higher-timeframe bars and mouse support for simulated stop/target edits. Ticket fields provide a keyboard path. | Isolated Chromium covered command palette selection, Gold navigation, health and account views, notifications, reset preparation and cancellation, and Replay mode selection. A public BTC-USDT replay loaded all 288 five-minute candles for 28 November IST, and the browser rendered the completed higher-timeframe pane. TypeScript and Tauri builds passed. | Free-form multi-symbol layouts and a full visual design-system migration remain open. UI focus and pointer interactions have smoke coverage only where recorded. |
| 4. Research | `binocular/research.py` retains page-level SQLite commits, resumes interrupted ranges, reports missing intervals through `research_api.py`, and reports training selection frequency and holdout delta. The manual simulator updates modeled liquidation for collateral and funding changes, including cross vs. isolated treatment. | Research tests verify cache resume, cancellation, holdout isolation, replay parity and saved leverage caps. Frontend tests cover no future bars, margin shortfalls, funding and open-gap liquidation. | Acquisition resumes when a range is requested again. A scheduled acquisition queue, verified historical mark prices and maintenance tiers, multi-position cross offsets, and verified options data are absent. Liquidation remains a candle-price estimate. |
| 5. Performance | `strategy.py` caches daily move inputs across intraday candles. `persistence.py` bounds pending delivery queues at 250 each and preserves overflow rows as expired. Existing bounded request cache, shared socket, process lock and virtualized ledgers remain in use. | Indicator fixtures and before/after benchmark, notification backlog tests, offline Cargo check, and dashboard observability smoke. | Resource measurements are short, local checks. Sustained M1 memory pressure, real sleep/wake and network fault-injection soak remain outstanding. |
| 6. Quality gates | Added focused tests around shared settlement, future cutoff, interrupted collection, reset generation, worker recovery and margin. The current SQLite snapshot passed integrity checks and was already at migration head `0009`. | All nine seeded revision-to-head upgrades retained the paper order. The rollback fixture verifies the pre-upgrade backup and atomic schema rollback. | Native interaction coverage and signed distribution are outside the current gates. |

### Page review

| Pages | Audit result |
| --- | --- |
| Overview and Paper Portfolios | First-use guidance links to paper accounts and Replay. Execution remains portfolio-scoped. |
| Markets and Charts, Watchlist, Liquidity Map | The Binocular workspace retains its resizable panel and liquidity tools. Returning from Gold restores the Binocular desk. Gold strategy pages hide liquidity navigation. |
| Binocular and both Gold strategy workspaces | Existing settings and session evidence were preserved. Golds retain independent positions and schedules. |
| Positions, order/trade history, archive and risk calculator | Existing virtualized histories and paper-only controls remain. The archive has no execution action. |
| Backtesting and Replay | Shared paper execution is the default. Legacy research model remains selectable. Existing drawings and annotations are retained. |
| System health, Connection, Preferences and System log | Health consolidates worker/data and process signals. Connection remains read-only and the existing preferences and logs remain available. |
| Notifications and Paper reset | Existing settings and credentials were preserved. Reset preparation and cancellation were verified on a disposable database. |

### Measurements and commands

- Synthetic indicator pass, 12,000 minute candles, 513 daily closes, median of five measured runs after warm-up. **445.4 ms → 75.1 ms** on the audit host. This isolates the indicator loop and excludes I/O.
- Empty-database `GET /api/portfolios`, 20 warm-up requests then 200 local TestClient requests. Median **1.212 → 1.261 ms** and p95 **1.406 → 1.322 ms** with additional worker, queue and resource fields. No production traffic was replayed.
- Production Vite output compared with the previous local build. Entry bundle gzip **155.23 → 155.70 kB**, lazy Replay chunk **10.79 → 11.92 kB**.
- `.venv/bin/python -m pytest -q` passed **93 tests and 2 subtests**, with one Starlette test transport deprecation.
- `npm --prefix desktop test` passed **11 tests**. `npm run tauri build -- --debug --no-bundle` from `desktop` ran TypeScript and the production Vite build, then built the debug Tauri binary. `cargo check --locked --offline` from `desktop/src-tauri` passed. `xcrun swiftc -typecheck macos/NotificationBridge.swift` passed with a temporary module cache.
- UI screenshots used a temporary browser profile and isolated backend. User data, login startup and exchange permissions were left in place.
