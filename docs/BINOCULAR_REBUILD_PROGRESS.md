# Binocular Pro rebuild progress

Branch `rebuild/binocular-pro` starts at the clean Git checkpoint `b3672e4`. This delivery is a partial rebuild. Native shell, Terminal, watchlist and candle work are integrated. The full acceptance checklist remains open.

## Recovery and compatibility

Online SQLite backups of settings and depth are in `/var/folders/mk/02mzn9x9577_1crwdz07xdzm0000gn/T/binocular-rebuild-backup-qzjvi8iy`. Both passed SQLite `quick_check`. The directory is temporary and private to the local account. This build has no new database migration. The integration backend used a fresh database under `/tmp`. The native QA bundle used the existing Vite development server and the existing running backend for visual verification. API smoke tests used the isolated rebuilt backend. The application's real-execution configuration was left disabled.

## Repository inventory and preservation

| Module | Existing responsibility and rebuild disposition |
| --- | --- |
| `bingx.py` | Shared WebSocket transport, heartbeat, channel union, REST caching and contract resolution. Reused for watchlist streaming. |
| `market_data.py` | Forming candles, ticker, depth, quote and trade snapshots. Added bounded trade-price reconciliation and a single watchlist stream. |
| `market_structure.py` | Confirmed swing tracking for existing strategy state. Preserve timing and no-look-ahead behavior. Added chart-facing regime and evidence-based trendline summaries to the existing structure response. Full regime and channel analysis remains open. |
| `gold.py` | Asian Gold profile and reversal rules. Keep legacy ledger and replay compatibility. |
| `gold_ny.py` | New York opening range breakout. Keep legacy ledger and replay compatibility. |
| `gold_runtime.py` | Gold reconciliation, recovery, paper state and integration. Preserve restart and stale-confirmation protections. |
| `gold_unified.py` | Timezone-aware four-session calendar, profile-based signals, filters and session strategy plans. Preserve original rules and session overlaps. |
| `gold_consensus.py` | Consensus research, proposal and replay support. Preserve the existing research workflow. |
| `gold_optimization.py` | Background jobs, checkpoints, results and lifecycle. Preserve cancellation, resume and stored results. |
| `gold_research.py` | Historical Gold research metrics and replay. Preserve reproducibility. |
| `gold_search.py` | Quick, sampled and exhaustive search manifests. Exhaustive Grid has a large-job confirmation path. Advanced sampling still caps the budget at 512. |
| `gold_presets.py` | Versioned presets and validation. Preserve revision, archive and explicit apply workflows. |
| `liquidity.py` | Depth snapshots, liquidity estimates and chart structure zones. Reused through the existing liquidity views. |
| `strategy.py` | Scanner indicators and deterministic strategy signal evaluation. Runs on the existing confirmed-candle path. |
| `entry.py` | Paper entry qualification, order policies and aging controls. Preserve historical protection and executable-side validation. |
| `entry_research.py` | Research variants for entry behavior. Preserve the existing API. |
| `paper.py` | Scanner and Gold simulated execution, ledgers and protective exit models. Preserve account separation and transaction history. |
| `portfolio.py` | Paper performance, combined balances and reporting helpers. Preserve metrics and account isolation. |
| `risk_quote.py` | Paper risk calculation. Preserved under Settings. |
| `replay.py` | Chronological historical simulation and equity metrics. Reused through Research Studio. |
| `research.py` | Research adapters and trade studies. Preserve existing historical assumptions. |
| `research_api.py` | Cancellable research endpoint. Preserve the existing API. |
| `sessions.py` | Calendar and evidence-based market availability helpers. Keep market availability and strategy session windows separate. |
| `supervision.py` | UI-independent worker recovery and resource counters. Added explicit lifecycle reporting for the engine table. |
| `notifications.py` | Persistent notification outboxes and scheduling. Preserve local settings and delivery rules. |
| `macos_notifications.py` | Native notification delivery, permission and navigation. Existing settings remain available. |
| `telegram_transport.py` | Telegram delivery integration. Existing settings and Keychain credentials remain available. |
| `persistence.py` | SQLite migration, startup locks and backups. Existing schema and stored records remain compatible. |
| `account.py` | Read-only authenticated BingX account transport. Preserve separation from paper balances. |
| `live.py` | Isolated live execution boundary, disabled by default. No live execution route or enablement added. |

The frontend inventory includes watchlist groups and favorites, scanner analysis, shot overlays, liquidity, chart drawings and viewport persistence, Gold configuration and activity, optimization and presets, replay, portfolio and archive views, read-only exchange account, paper reset, notifications and diagnostics. The new shell routes into those existing workflows. The first-pass refactor extracted the shell and Terminal chart from the original entry file. Gold and replay still have their historical chart implementations. Scanner, Gold and research controllers still include legacy forms and styling.

## Implementation status

| Phase | Integrated work | Remaining |
| --- | --- | --- |
| 1. Baseline | Branch, module and workflow inventory, online backup and baseline regression runs | Baseline native frame-rate and memory soak measurements |
| 2. Shell | Horizontal navigation, global instrument selector, command palette, IST clock and emergency stop, dark workspace tokens | Full design-system migration, session indicator and notification inbox |
| 3. Market state | Watchlist ticker SSE on the existing socket, scoped chart and flow subscriptions, stale market handling | Typed application event bus, private account events, depth incrementals and cross-engine streaming valuation |
| 4. Chart | Extracted reusable Terminal chart, incremental forming OHLC, chart-only mode, weekly candles, persisted price scale and indicator settings, configurable SMA/EMA, selectable and movable drawings | All chart modes, all requested indicators and overlays, drag editing, layouts and cross-workspace chart consolidation |
| 5. Terminal | Persistent watchlist, chart, order flow, engine controls and activity panels | Manual paper execution panel, unified paper positions and protective controls |
| 6. Engines | Existing independent workers retained, lifecycle, heartbeat, last data and performance in engine table | Bulk operations, stronger monitoring of sleep and reconnects, full diagnostics |
| 7. Gold | Existing Gold profile, sessions, consensus, presets and analysis reachable under the new shell. Terminal Liquidity insights also shows confirmed structure and trendline quality | Multi-timeframe structure workspace and requested hybrid strategy expansion |
| 8. Execution | Existing paper protections and separation preserved | Common cross-engine arbitration, idempotent coordinator, tick-level protective orders and full valuation |
| 9. Portfolio | Existing paper-ledger views routed through the new shell | Streamed valuation, filters across ledgers, and additional performance reporting |
| 10. Research | Existing replay, optimization and presets remain reachable under Research Studio | Dedicated resizable research layout, flexible sampled budget and full new metrics |
| 11. Settings | Existing settings, notification preferences and diagnostics reachable | Notification inbox, unified diagnostic events and structured rejection expansion |
| 12. Verification | Backend and frontend suites, production frontend build, public BingX smoke tests and native workspace walkthrough | Recording, comparison against the two reference recordings, full workflow coverage and sustained performance profiling |

Trade messages can update the current candle's high, low and close while exchange klines remain authoritative for volume. A trade that arrives before the initial kline for a bucket cannot produce a complete preview. Weekly chart history aggregates complete daily bars into Monday UTC buckets. Weekly support is chart-only. Order flow displays full top-level depth snapshots rather than assuming an incremental sequence can be recovered from the snapshot channel. TradingView's public terms did not establish eligibility for this local app. The implementation retains Lightweight Charts with its attribution. [TradingView charting libraries](https://www.tradingview.com/free-charting-libraries/) · [BingX public swap WebSocket reference](https://github.com/BingX-API/api-ai-skills/blob/main/skills/swap-ws-market/api-reference.md)

## Files and verification

- `desktop/src/main.tsx` and `desktop/src/app/` contain the entry point, navigation and preserved application controller. `desktop/src/layouts/` owns Terminal placement, market header and watchlist rendering. `desktop/src/design-system/terminal.css` owns the shell and Terminal layout styles. Obsolete sidebar and desk-grid rules were removed from `style.css` and `researchTheme.css`.
- `desktop/src/features/chart/`, `desktop/src/CandleChart.ts`, and `desktop/src/ChartDrawings.tsx` contain the Terminal chart, moving averages and drawing interactions. `desktop/src/LiveMarket.tsx`, `binocular/market_data.py`, `binocular/api.py` and `binocular/domain.py` contain the live chart and watchlist feed changes.
- `binocular/supervision.py` and `desktop/src/Portfolios.tsx` surface worker lifecycle and metrics. Regression coverage was added to `tests/test_market_data.py`, `tests/test_market_structure.py`, `tests/test_vnext.py` and `desktop/tests/chartIndicators.test.mjs`.
- Baseline passed 262 backend tests and 19 frontend tests. After the rebuild, 267 backend tests and 20 frontend tests passed. The existing Starlette test-client deprecation warning remains. The offline Tauri Rust check passes. The frontend Vite build passes and flags the entry bundle above its 500 kB threshold.
- The isolated public-feed smoke test measured 51 weekly BTC candles in 0.26 s, the first nonempty watchlist snapshot in 1.00 s, and a current BTC hourly candle plus order book in 0.85 s. These are single-request timings. No 60 FPS or sustained memory claim is supported by them.
- Gold replay returned a baseline in 10.59 s for a two-day historical range. The scratch optimization finished all 8 scheduled combinations. Native research workflow recording and optimization cancellation and resume during live QA remain outstanding.
- Native Tauri verification on the MacBook Air reached all six workspaces. The Terminal capture was 2,760 × 1,612 pixels at Retina scale and showed the navigation, chart, live depth and bottom activity panel. Instrument and timeframe switching, chart-only mode, the Recent trades tab and adding a configurable SMA worked in that window. The Trendline tool became selectable, but placing and moving its anchors were not verified. The screenshot is in the task transcript. UI QA did not place orders, modify engine settings or reset data. The recording attachment contained text only, so there was no direct screen-recording comparison.

To reproduce local QA, start the backend against an empty scratch database and launch the native dev window from the repository root. Use the existing services if ports 8765 and 1420 are occupied, or stop those services explicitly before starting the isolated pair.

```sh
qa_dir=$(mktemp -d /tmp/binocular-qa.XXXXXX)
BINOCULAR_DB="$qa_dir/settings.sqlite" .venv/bin/python -m uvicorn binocular.api:app --host 127.0.0.1 --port 8765
```

In a second terminal, use Node 22 or newer, Rust and the macOS command-line tools.

```sh
cd desktop
npm run tauri -- dev
```

In Terminal, switch contracts and compare live 1h, 1d and 1w candles with the exchange. Inspect historical candles while ticks arrive, then use Return to live. Create a trendline, select an anchor, move it with Drawing options, and reopen the same chart to check persistence. Add a moving average, resize and collapse the panels, and move through the six workspaces. For a complete acceptance run, enable only scratch paper engines, then inspect positions, run a backtest and cancel and resume an optimization. Record each interaction and capture frame and memory profiles during the same run.
