# Binocular terminal refactor

## Existing system and baseline

React 19 and TypeScript use Vite and Lightweight Charts 5. Tauri 2 hosts the frontend and the Python service runs independently on loopback. The renderer uses React component state and HTTP polling. FastAPI coordinates the scanner and replay. BingX public REST supplies candle history and exchange time. Separate public WebSockets serve scanner candles and per-symbol liquidity. SQLite is opened through SQLAlchemy, with Alembic provisioning settings and the paper ledger. Authenticated reads use macOS Keychain and signed requests. The live adapter is isolated from application routes.

`domain.py` validates candles and handles complete native-bucket aggregation. `strategy.py` and `gg_shot.py` consume closed bars. `paper.py` applies admission checks, keeps the paper ledger and settles positions. `live.py` is an unwired approval and reconciliation library. `replay.py` uses the same strategy engine with separate slippage, fee and funding assumptions. `liquidity.py` tracks bounded public snapshots, modeled liquidation levels and causal pivot confirmation. `persistence.py` owns database startup and migrations. `account.py` owns Keychain and signed account reads.

The initial suite passed 26 tests and two subtests in 1.01 seconds. The existing local settings and paper database occupied 36 KiB. The baseline production JavaScript bundle measured 447.79 kB raw and 140.98 kB gzipped. There is one scanner socket plus up to two liquidity sockets. Each price refresh recreates the chart and all series. The renderer downloads and stringifies full chart history every four seconds, even in unrelated modules. Scanner REST requests repeat complete historical downloads on each new bucket. Liquidity collection is coupled to a page poll. Flat navigation, a shared monolithic React file and unconstrained form grids cause unnecessary scrolling and clipped tables.

## Implementation sequence

1. Keep the existing desktop stack and application routes. Build a persistent shell and six modules, regrouping existing views under tabs.
2. Consolidate the desk around stable chart instances, scoped requests, scanner tools and a resizable blotter.
3. Share the public WebSocket transport and persist bounded, opt-in background depth with real timestamps. Reuse the existing liquidity analysis.
4. Improve portfolio and risk views and organize strategy configuration and replay. Keep all market context and analytics separate from execution authorization.
5. Run the existing regression suite, focused new tests and build checks. Document changes, measurements and gaps against the requested acceptance criteria.

## Updated architecture

- `desktop/src/Shell.tsx` owns module navigation, reusable tabs, sidebar shortcuts and local preference persistence. The desk has an independently scrolling shell and persisted chart and activity panel sizes.
- `desktop/src/main.tsx` composes the existing market, strategy and portfolio views. The chart keeps its Lightweight Charts instance. Closed history changes update the dataset; the forming bar uses the existing candle series and a small preview endpoint. Request cleanup aborts obsolete chart and desk-depth fetches.
- `binocular/bingx.py` owns the shared public market socket. Candle, depth, mark and trade consumers attach channel sets. Reconnect renews subscriptions. Closed candles still reconcile against exchange-timestamped REST ranges; one new native candle needs one row rather than another full warm-up request.
- `binocular/liquidity.py` separates public snapshots, archived depth and the scenario model. Two opt-in background contracts can record with 1–168 hour retention. Plain timestamps preserve gaps; sparse historical windows remain sparse. The v2 model uses editable leverage weights, assumed maintenance margin and time decay.
- `binocular/risk_quote.py` provides the hypothetical calculator. `paper.py` remains the authority for execution admission. Liquidity overlays and archived-depth experiments never submit or change orders.
- `binocular/replay.py` runs the current strategy with fees, slippage and optional funding. Archived-depth comparisons require a pre-close snapshot for every candidate in the compared cohort. Optimization ranks a bounded, one-parameter grid on training before separate validation and test evaluation.
- The archive is created independently in `settings-depth.sqlite`, with a composite key, timestamp index, compressed payloads and batched transactions. The settings and paper ledger schema was preserved. A consistency-checked private ledger backup was created before deployment.

## Measurements

A 15-request local smoke sample for TAO-USDT 1h measured a 239,547-byte full chart response before and after. Steady-state preview updates now transfer 129 bytes, approximately 99.95% less per preview response. Median full chart response was 14.59 ms directly before and 14.88 ms through the local dashboard proxy after. Median preview was 1.35 ms through the proxy. These transport measurements include local HTTP only and are not frame-time measurements.

Diagnostics reported one connected WebSocket with eight candle subscriptions and live depth. The prior implementation allocated one collector WebSocket per open liquidity symbol in addition to the scanner socket. Its peak configuration was three connections. Chart lifetime now follows the mounted market view and numeric series update in place.

The new depth archive was 12 KiB before opt-in recording. The paper database baseline was 36 KiB. Depth growth is workload-dependent and capped by retention rather than a fixed byte quota. Point-in-time process RSS was 37,360 KiB before and 98,912 KiB shortly after restart, with 51.9% and 66.7% sampled backend CPU. These different warm-up states cannot establish a CPU or memory improvement. Production JavaScript size increased from 447.79 kB raw to 475.93 kB raw with the additional views.

## Verification and remaining acceptance work

Build and start using the commands in the project README. In the running app, verify Desk navigation and panel sizes, open Liquidity Lab, and configure background recording in Settings → Preferences. The browser preview could not attach because the Codex client lacked the network policy required for the local preview tab. The provided references serve as before material. A reproducible after screenshot set and the requested viewport matrix still require visual testing.

The implementation retains known limitations. The liquidation model uses explicitly assumed margin and public trade proxies. Open interest and funding are shown when BingX supplies them. Contract-specific maintenance tiers remain pending. Heatmap time windows only cover recorded samples. Full exchange execution history, advanced sweep filters, exact liquidation sizing, and full desktop CPU and rendering profiling remain pending. Strategy and portfolio controls were regrouped; the existing Binocular and GG Shot signal models and paper risk settings were preserved. Tests use mocked exchange interaction where applicable.

## Modified source

`binocular/api.py`, `binocular/bingx.py`, `binocular/liquidity.py`, `binocular/replay.py`, `binocular/risk_quote.py`, `desktop/src/main.tsx`, `desktop/src/Shell.tsx`, `desktop/src/AnalysisControls.tsx`, `desktop/src/LiquidityMap.tsx`, `desktop/src/style.css`, `tests/test_runtime.py`, `tests/test_liquidity.py`, `README.md`, `TEST_REPORT.md` and this report.

Market ticker field references are documented in the [BingX public market API](https://raw.githubusercontent.com/BingX-API/api-ai-skills/main/skills/swap-market/api-reference.md).
