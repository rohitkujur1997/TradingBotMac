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
