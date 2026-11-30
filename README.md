# Binocular Trading Terminal

Local macOS scanner and paper-trading workspace for BingX USDT-M perpetuals. New installations start paused in Paper mode. Open **Markets and Charts → Trading Desk** and select **Start scanner** to connect to public market data, or **Switch to scanner** to use analysis mode. Existing installations keep their saved mode. Each paper account starts with a configurable 1,000 virtual USDT. [Architecture audit and upgrade notes](docs/ARCHITECTURE_AUDIT.md)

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

## Gold Asian Reversal

Select **Gold Asian Reversal** in the Strategy dropdown. Open **Strategy** to edit the session and paper-risk defaults, then open **Workspace** and select **Start Gold paper trading**. Gold uses its own virtual account and can run alongside the existing scanner. The Python backend can stay running when the dashboard closes.

See the [Gold strategy and LaunchAgent guide](docs/GOLD_ASIAN_SESSION.md) for the setup, exchange symbol, historical comparison, and verification results.

## Telegram notifications

Open **Telegram and Settings → Notifications → Telegram**. Create a bot with [BotFather](https://t.me/BotFather), open a private chat with your bot, and send it `/start`. Enter the bot token and the numeric ID of that chat, then save. The token is written to macOS Keychain. Select **Send test notification** and check **Delivery history**. Enable automatic messages after the test succeeds.

Telegram and its read-only commands start disabled. If you enable commands, the bot answers `/status`, `/positions`, `/today`, `/performance`, and `/help` only in the exact saved chat. Use a private chat for account information. A bot already used by a webhook or another polling client may reject command polling. Command replies show paper account data.

The scheduled Binocular summary covers the previous Asia/Kolkata calendar day. Each Gold strategy has session summaries and can opt into its own daily summary. The default delivery time is 08:00. Quiet hours suppress noncritical alerts, and equal start and end times turn quiet hours off. Tests, read-only command replies, emergency stops, connection losses, stop-loss exits, and risk alerts can pass through quiet hours.

The notification worker runs with the backend, including when it is managed by the LaunchAgent. Migration `0003` adds the notification queue and checkpoints. The queue deduplicates locally, honors Telegram rate limits, and backlogs are limited on restart. Telegram can accept a message just before a connection timeout. A retry after that ambiguous result can produce a duplicate in the chat. Paper execution and market-data processing continue independently. [Telegram Bot API](https://core.telegram.org/bots/api)

## Strategy selection and paper portfolios

**Binocular**, **Gold Asian Reversal**, and **Gold New York Breakout** have independent paper accounts. Start or pause each in **Paper Portfolios → Accounts**. Historical GG Shot positions and orders are available in **Positions and History → Legacy archive**. The archived portfolio has no execution controls.

New York defaults to a completed 09:30–10:30 opening-range profile and a 16:00 entry cutoff, all in America/New_York. Breakouts are evaluated on completed 15-minute candles. Both Gold strategies label their OHLCV-based profiles as estimates. [Architecture, migration and verification](docs/ARCHITECTURE_AUDIT.md)

For the current calendar, previous-session profile, staged paper reset, and audit results, see [vNext audit and operations](docs/VNEXT.md).

## SQLite backup and recovery

Startup takes a verified SQLite snapshot in `migration-backups/` beside the configured database before upgrading an existing schema. A failed migration rolls back its schema and data changes. Paper reset creates a separate `paper-backups/` directory and checks the paper database snapshot again on confirmation.

To recover, stop the foreground backend or LaunchAgent. Open the chosen snapshot separately and run `PRAGMA integrity_check`, then check `SELECT version_num FROM alembic_version` and the expected paper records. Keep copies of the current database and its associated `-wal` and `-shm` files together. Move those files out of the active directory before copying the verified snapshot to the configured SQLite filename. Use an app checkout compatible with the restored revision. If restoring the depth snapshot too, follow the same process for the separate depth database. Start the backend and check the portfolio views against the snapshot before starting paper workers. Keychain credentials remain in macOS Keychain.

## Replay Lab

Open **Backtesting → Replay** for historical candle playback, a simulated futures ticket, and Advanced-mode walk-forward research. Binocular defaults to saved paper limits, with the historical equity-sizing model available in the execution-model selector. In Advanced mode, choose a higher timeframe and enable **Compare timeframes** to share the replay cursor and time axis across chart panes. In manual practice, drag the simulated stop or target on the base chart or use the ticket fields. The existing strategy backtests remain available on the same page. [Replay Lab guide and benchmark](docs/REPLAY_LAB.md)

## Native macOS notifications

Open **Telegram and Settings → Notifications** for Mac and Telegram preferences. [Install the macOS helper and set permissions](docs/MAC_NOTIFICATIONS.md).

## Automation and workspace navigation

Open **Telegram and Settings → System health** for worker heartbeats, last data, restart counts, WebSocket reconnects, backend CPU and peak RAM, and pending notifications. Only explicitly enabled paper workers are supervised. The supervisor monitors them independently and respects emergency stop and paper-reset preparation. Press **⌘K** on macOS or **Ctrl+K** to search pages.
