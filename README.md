# Binocular Trading Terminal

Local macOS scanner and paper-trading workspace for BingX USDT-M perpetuals. New installations start paused in Paper mode. Select **Start scanner** to connect to public market data, or **Switch to scanner** to use analysis mode. Existing installations keep their saved mode. The account starts with a simulated 1,000 USDT.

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

- The backend and desktop frontend are development builds. The native Tauri window and macOS installer have not been verified. The Python service launches separately.
- Paper execution uses completed candles and synthetic fills. It lacks partial fills, protective order lifecycle, and explicit manual closing. Restart exit recovery is limited to available replay history. Emergency stop pauses the scanner and freezes simulated order processing until cleared and restarted.
- The isolated live adapter can be tested against a mock gateway. It is unconnected to the terminal and lacks a production account validator, exchange protective-order verification and lifecycle management, and account-stream reconciliation. The terminal exposes no exchange order submission routes.
- History and outage recovery are bounded per request. Strategy state updates incrementally within a scanner session and is rebuilt after process restart. Scalable historical pagination, durable candle storage and production market-data load validation are pending.
- Replay offers a final 30% holdout, expanding warm-up walk-forward windows with fixed strategy settings, follow-through comparisons and historical funding when returned by BingX. Parameter fitting and full funding history validation are pending. Metrics use closed trades. The table includes per-trade Sharpe and annualized Sharpe on daily realized returns.

## GG Shot indicator

Use the **Indicator** dropdown in Workspace to switch between **Binocular** and **GG Shot**. The selection is saved locally and used by the scanner, chart and replay. Switching rebuilds the scanner from loaded exchange history. Close existing paper positions before switching.

GG Shot uses the supplied Pine script’s Dev Mode Bollinger-band trailing-line reversal, RSI gate, and four ATR or percentage target levels. Sensitivity, offset, direction, level type and the simulated full-exit target are configurable under **Strategy**. The Binocular next-candle follow-through check applies only to Binocular.

The GG Shot profile is an adaptation, and TradingView parity has not been verified. It uses the terminal’s single full-exit simulation and conservative stop-first ordering. The Pine script’s four partial exits, same-bar position flips, named instrument presets, secondary timeframe tables and external alert integrations are outside this adaptation.

## Liquidity Map

Open **Market → Liquidity map** and select a watchlist contract. The three layers are independently toggleable. Hover over the chart to inspect the price, time and nearby visible depth. Use a short time window when examining the depth history.

- Order book uses public BingX 50-level snapshots. The map samples depth every two seconds and retains up to 120 snapshots per tracked contract in memory. Temporary feeds park when the page stops polling. Enable up to two contracts in Settings → Preferences to continue background recording. Visible bid and ask shares cover the published levels.
- Estimated liquidations are hypothetical 10×, 25×, 50× and 100× scenarios based on recent public trades and an assumed 0.5% maintenance margin. These are activity-weighted price projections. BingX public trades do not disclose a trader’s actual leverage, position entry or margin.
- Market structure uses closed BingX candles. Pivots require three candles on each side. A sweep is recorded when a later candle trades through a confirmed level and closes back inside it.

The map provides market context for manual analysis and is independent of strategy and paper execution. Configured background depth is archived locally with configurable retention. Missing intervals remain blank.
