# Binocular Trading Terminal

Local macOS scanner and paper-trading workspace for BingX USDT-M perpetuals. New installations start paused in Paper mode. Open **Markets → Trading Desk** and select **Start scanner** to connect to public market data, or **Switch to scanner** to use analysis mode. Existing installations keep their saved mode. Each paper account starts with a configurable 1,000 virtual USDT. [Architecture audit and upgrade notes](docs/ARCHITECTURE_AUDIT.md)

## Run on macOS

Install Python 3.11 or newer and Node.js 22. For the Tauri window, also install Xcode command-line tools and Rust stable. From the project root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
npm ci --prefix desktop
.venv/bin/python -m uvicorn binocular.api:app --host 127.0.0.1 --port 8765
```

Run the web interface in a second terminal:

```sh
npm --prefix desktop run dev
```

Open http://127.0.0.1:1420. For the native development window, install Rust and Cargo with [rustup](https://rustup.rs/) if `cargo --version` fails. Load the toolchain into your current shell and launch Tauri from the project root:

```sh
. "$HOME/.cargo/env"
cargo --version
cd desktop
npm run tauri -- dev
```

Tauri starts Vite on port 1420. If this project's Vite server is already running, reuse it by running this from `desktop`:

```sh
npm run tauri -- dev --config '{"build":{"beforeDevCommand":null}}'
```

For an experimental macOS bundle, run `npm run tauri -- build` from `desktop`. The backend must remain running in both modes and while using the bundle. The default SQLite path is `~/Library/Application Support/BinocularTradingTerminal/settings.sqlite`. Set `BINOCULAR_DB` before launching uvicorn to use a different file. Keep the backend bound to loopback and run a single backend process per database.

## Read-only BingX account

Use Keychain Access to create two password items in your login keychain. Set the item name to `BinocularTradingTerminal` for both. Use account `bingx-read-key` for the API key and `bingx-read-secret` for its secret. Use an exchange key with read access only. In the desktop **Connection** view, select **Read account snapshot**. Account credential validation was tested with a mock exchange rather than a real key.

You can also create or update the two items using the macOS password prompts. Run one command at a time and enter the corresponding value when prompted:

```sh
/usr/bin/security add-generic-password -U -s BinocularTradingTerminal -a bingx-read-key -w
/usr/bin/security add-generic-password -U -s BinocularTradingTerminal -a bingx-read-secret -w
```

Choose **Positions → Refresh BingX positions** to request only open BingX positions.

## FineAlgo Analyst Intelligence

Open **Analyst Intelligence** to view recorded scanner snapshots, compare checks, and inspect condition history. The local import endpoint remains available for offline testing and queues no Telegram messages. Normal monitoring uses the backend worker. The first valid snapshot establishes the baseline. Archived timestamps are UTC and the app displays IST. Pair History, Activity Timeline and Historical Analytics default to a rolling 24-hour window.

FineAlgo’s robots.txt requests that automated clients avoid `/api/`. After FineAlgo explicitly approves polling a public endpoint, open **Analyst Intelligence → Provider setup**. Enter the approved HTTPS endpoint and a nonsecret approval reference, confirm the approval, and leave **Start monitoring on save** selected. The worker reloads settings immediately from SQLite. Approval persists across restarts in both development and packaged mode. The fallback interval applies when the provider omits its scan interval. Replacing an approval requires confirming the new endpoint and reference again. Removing approval stops polling and cancels pending FineAlgo reports and alerts.

The anonymous public adapter sends no credentials or session cookies. Once permitted, it waits at least 300 seconds between requests and also honors later provider publication times and Retry-After deadlines. The 300-second floor is Binocular’s polling cadence. The worker stops on HTTP access denial. After the provider resolves a denial, record the renewed approval with its new reference. **FineAlgo request diagnostics** separates the local approval check from actual HTTP responses. Older environment-only approvals are not imported automatically. Use `.venv/bin/python -m binocular.service update` once to refresh an existing LaunchAgent and remove its obsolete override. Use `restart` to reload the installed agent definition. The configured database path is preserved.

Reports and commands share the existing Telegram delivery queue and saved private chat. The default report cadence is every new scan. Use **Send FineAlgo Telegram test** to test the saved destination. Enable Telegram chat commands for `/finealgo`, `/bots`, `/gold`, `/btc`, `/crypto`, `/running`, `/changes` and `/health`. `/mute` pauses FineAlgo reports and event alerts for one hour. `/unmute` resumes them. Pair History supports preset and custom date ranges, cursor-based pages, and condition and price charts for the displayed page. The delivery view shows the latest 100 FineAlgo delivery statuses.

FineAlgo stores snapshots under migration `0014`. If the desktop reports that the route is missing, restart the loopback backend from the updated source. A desktop refresh alone cannot register new backend routes or apply migrations. `GET /api/finealgo/overview`, `/history` and `/activity` expose the local data for research. The worker does not call BingX or any trading engine. Member-only entries, directions, stops and targets are outside the public model.

## Architecture

| Layer | Responsibility |
|---|---|
| `domain.py` | OHLCV validation, deduplication and complete bucket aggregation |
| `bingx.py` | Async public contract, candle and clock requests, compressed WebSocket subscriptions, heartbeat and reconnect |
| `strategy.py` | Exchange-independent incremental indicators and closed-bar trade state machine |
| `replay.py` | Historical event replay, separate simulated execution prices, costs and performance metrics |
| `account.py` | macOS Keychain reads and signed, read-only balance, positions, order and mode queries |
| `live.py` | Isolated one-way entry adapter with expiring intent approval and durable read-after-timeout reconciliation. Development app does not load this adapter |
| `persistence.py` | SQLAlchemy engine and Alembic migration runner for local SQLite |
| `paper.py` | Local simulated execution, SQLite position and order ledger, cash and portfolio limits |
| `api.py` | Watchlists, scanner orchestration, persistent settings, FastAPI and local origin checks |
| `desktop/` | React and TypeScript workspace, Lightweight Charts and Tauri shell |

During a WebSocket session, the frontend can display a native interval's unfinished candle. A new bucket triggers verified REST recovery and evaluation. The strategy checks the authoritative exchange time against each bar end. Gaps block evaluation until the requested history is contiguous. Unsupported 10m and 45m intervals use complete 5m and 15m buckets respectively.

The scanner initializes through BingX REST. If its WebSocket disconnects while REST remains available, it shows **REST polling** and continues retrieving completed candles while the socket reconnects. Connection errors appear in **System log**. Both transports use the macOS certificate trust store.

Paper follows a one-position-per-symbol policy. The first accepted timeframe locks the symbol until exit. Position records retain both the original signal close and simulated entry fill. The paper risk calculator is illustrative. The ledger uses the editable paper execution limits and applies modeled fees and slippage to realized results.

## Attribution and source review

The supplied Pine v6 reference and the derived Python strategy retain original attribution to **Jib1979** and the independent F&O modification notice. The two files are covered by MPL 2.0. [Pine source](references/binocular-pro-v2.pine) · [Mozilla Public License 2.0](references/MPL-2.0.txt)

The legacy integration was reviewed at commit `ac52b58271e2bafe7404441c349db613332641cc`. Its public endpoint references and synchronous per-operation layout informed the review. The new application uses independent async public requests and does not incorporate its credential, Telegram session, or execution code. [Legacy source](https://github.com/rohitkujur1997/TelegramChannelMediaFetcher2/tree/ac52b58271e2bafe7404441c349db613332641cc) · [BingX API documentation](https://bingx-api.github.io/docs/)

## Verification

```sh
.venv/bin/python -m pytest -q
npm --prefix desktop run build
```

Tests use synthetic candles, mock WebSocket frames and temporary SQLite files. The indicator fixture checks independently calculated reference values. A TradingView-exported fixture is still required to establish numerical parity across real data and edge cases. No profitability conclusion is drawn from synthetic tests.

The current verification run covered the strategy event rules, indicator fixture, daily lookahead, duplicate and missing candles, chronological replay, paper limits and restart, mocked account signatures, WebSocket reconnect, and local API controls. See [test report](TEST_REPORT.md).

## Known limitations

- The Python backend launches separately. The debug Tauri binary builds. The signed installer and native window interactions are outside the current verification run.
- Binocular paper execution uses completed candles and synthetic fills. Partial exits, trailing stops and manual paper closes are supported. Restart recovery depends on available exchange candles. Restart exit recovery is limited to available replay history. Emergency stop pauses the scanner and freezes simulated order processing until cleared and restarted.
- The isolated live adapter can be tested against a mock gateway. It is unconnected to the terminal and lacks a production account validator, exchange protective-order verification and lifecycle management, and account-stream reconciliation. The terminal exposes no exchange order submission routes.
- History and outage recovery are bounded per request. Binocular strategy state updates incrementally within a scanner session and is rebuilt after process restart. Scalable historical pagination, durable candle storage and production market-data load validation are pending.
- Replay offers a final 30% holdout, expanding warm-up walk-forward windows with fixed strategy settings, follow-through comparisons and historical funding when returned by BingX. Parameter fitting and full funding history validation are pending. Metrics use closed trades. The table includes per-trade Sharpe and annualized Sharpe on daily realized returns.

## Unified Gold

Open **Gold Engine → Start Gold paper trading**. Sydney, Tokyo, London and New York are evaluated automatically. The workspace displays session times in IST and uses the exact BingX `NCCOGOLD2USD-USDT` contract. The Gold paper account is separate from Binocular, and its worker can run while the dashboard is closed.

Use **Strategy** with Unified Gold selected to review risk settings and **Backtesting → Replay** to run a historical range. The legacy Asian Reversal and New York Breakout remain available for research and historical account review. [Implementation report and operating guide](docs/UNIFIED_GOLD.md)

## Telegram notifications

Open **Settings → Notifications → Telegram**. Create a bot with [BotFather](https://t.me/BotFather), open a private chat with your bot, and send it `/start`. Enter the bot token and the numeric ID of that chat, then save. The token is written to macOS Keychain. Select **Send test notification** and check **Delivery history**. Enable automatic messages after the test succeeds.

Telegram and its read-only commands start disabled. If you enable commands, the bot answers `/status`, `/positions`, `/today`, `/performance`, and `/help` only in the exact saved chat. Use a private chat for account information. A bot already used by a webhook or another polling client may reject command polling. Command replies show paper account data.

The scheduled Binocular summary covers the previous Asia/Kolkata calendar day. Each Gold strategy has session summaries and can opt into its own daily summary. The default delivery time is 08:00. Enabled event alerts can be delivered at any time.

The notification worker runs with the backend, including when it is managed by the LaunchAgent. Migration `0003` adds the notification queue and checkpoints. The queue deduplicates locally, honors Telegram rate limits, and backlogs are limited on restart. Telegram can accept a message just before a connection timeout. A retry after that ambiguous result can produce a duplicate in the chat. Paper execution and market-data processing continue independently. [Telegram Bot API](https://core.telegram.org/bots/api)

## Strategy selection and paper portfolios

**Binocular** and **Unified Gold** have independent paper accounts. Use **Overview** to start and pause them. Legacy Gold balances and events remain available for review. An existing enabled legacy Gold worker can finish managing its open paper position and then retires. Historical GG Shot positions and orders remain under **Positions & History → Legacy archive**.

## SQLite backup and recovery

Startup takes a verified SQLite snapshot in `migration-backups/` beside the configured database before upgrading an existing schema. A failed migration rolls back its schema and data changes. Paper reset creates a separate `paper-backups/` directory and checks the paper database snapshot again on confirmation.

To recover, stop the foreground backend or LaunchAgent. Open the chosen snapshot separately and run `PRAGMA integrity_check`, then check `SELECT version_num FROM alembic_version` and the expected paper records. Keep copies of the current database and its associated `-wal` and `-shm` files together. Move those files out of the active directory before copying the verified snapshot to the configured SQLite filename. Use an app checkout compatible with the restored revision. If restoring the depth snapshot too, follow the same process for the separate depth database. Start the backend and check the portfolio views against the snapshot before starting paper workers. Keychain credentials remain in macOS Keychain.

## Replay Lab

Open **Backtesting → Replay** for historical candle playback, a simulated futures ticket, and Advanced-mode walk-forward research. Binocular defaults to saved paper limits, with the historical equity-sizing model available in the execution-model selector. In Advanced mode, choose a higher timeframe and enable **Compare timeframes** to share the replay cursor and time axis across chart panes. In manual practice, drag the simulated stop or target on the base chart or use the ticket fields. The existing strategy backtests remain available on the same page. [Replay Lab guide and benchmark](docs/REPLAY_LAB.md) · [Unified Gold visual replay and portfolio consolidation](docs/VISUAL_REPLAY_UPGRADE.md)

## Native macOS notifications

Open **Settings → Notifications** for Mac and Telegram preferences. [Install the macOS helper and set permissions](docs/MAC_NOTIFICATIONS.md).

## Automation and workspace navigation

Open **Settings → System health** for worker heartbeats, last data, restart counts, WebSocket reconnects, backend CPU and peak RAM, and pending notifications. Only explicitly enabled paper workers are supervised. The supervisor monitors them independently and respects emergency stop and paper-reset preparation. Press **⌘K** on macOS or **Ctrl+K** to search pages.
