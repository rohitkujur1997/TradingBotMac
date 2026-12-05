# Binocular Pro upgrade

The Terminal opens directly to the Trading Desk. Its chart and order-flow panels work with the scanner paused. Bot Engines exposes the existing background workers through one table with controls, configuration links, signal history and diagnostics. Portfolio, Gold Engine, Research and Settings are primary workspaces.

## Market data and charts

One public BingX WebSocket multiplexes scanner, Gold, liquidity and terminal subscriptions. The terminal market hub owns one order book, mark price, 24-hour ticker and bounded recent-trade buffer per visible instrument, plus one forming candle feed per subscribed timeframe. Local EventSource clients share subscriptions by instrument and timeframe. SSE coalesces UI deliveries, while each exchange packet still reaches subscribed backend consumers. Depth packets are authoritative snapshots ordered by timestamp. The latest fresh snapshot supplies the displayed bid, ask and spread. The hub samples the public funding endpoint once a minute per active instrument and sends the exchange-reported last rate through SSE.

A disconnect clears the forming candle, quote, book and mark price. Once a stream reconnects, the chart loads completed exchange history again. Native cumulative OHLCV updates replace their current slot. Synthetic intervals aggregate contiguous native candles, retrieve missing prefixes and withhold incomplete previews. The Trading Desk reconciles completed candles on candle transitions and merges older pages by exchange timestamp. Its viewport is persisted by instrument and interval. Normal appends and forming candles update the chart incrementally. Older pages or corrected history can replace series data while retaining the visible logical range. Indicator series are reused across updates.

The Desk, Gold and Replay Lab share candlestick and volume primitives. The Desk and live Gold chart include horizontal lines, trendlines, rectangles, parallel channels, Fibonacci retracement and price measurement. Drawings use timestamp and price anchors and persist locally by market and timeframe. Gold historical replay has no live market subscription. Existing session bands, indicator overlays, liquidity estimates, signal and trade markers remain available in their respective workspaces.

System Health displays active UI streams and instruments, socket packet count, malformed callbacks, smoothed dispatch time, recent candle latency, worker health and existing CPU and peak memory figures. Candle latency compares the packet timestamp with the backend receive timestamp, so host-clock error influences the reading.

## Gold strategies and research

Existing profile breakout and reversal remain the default. The optional structure families run on closed 15-minute candles. Hourly structure supplies the hybrid regime filter. Pivots publish after the configured number of right-hand candles, and their labels compare them with the preceding confirmed pivot on the same side. Closing through a level consumes it and produces BOS or CHoCH. A wick beyond an unbroken level can produce a sweep once. A market-data gap clears structural context. Session overlaps use the existing signal arbitration.

Structure breakout uses BOS. Structure reversal uses CHoCH. Liquidity sweep uses a wick rejection, with the opposite confirmed pivot as its target when available. Hybrid requires an aligned 15-minute BOS, a new profile breakout in the same direction and an aligned hourly regime. All four use the existing eligible-session and frozen-profile window. Candidates enter the existing follow-through confirmation flow before paper execution. They use the same strategy evaluator in replay and optimization. The optimizer exposes signal family and pivot strength in sampled and exhaustive searches, and the existing presets, consensus and session P&L paths accept these families. Replay uses modeled costs and candle-based fills.

## Files

| Files | Change |
| --- | --- |
| `binocular/bingx.py`, `binocular/market_data.py`, `binocular/api.py` | Shared symbol state, stale and reconnect handling, market diagnostics and Gold API family validation |
| `binocular/market_structure.py`, `binocular/gold_unified.py`, `binocular/gold_runtime.py` | Confirmed structure, opt-in strategies and live structure diagnostics |
| `binocular/replay.py`, `binocular/gold_search.py`, `binocular/gold_consensus.py`, `binocular/gold_research.py` | Family validation, research search axes and results attribution |
| `desktop/src/LiveMarket.tsx`, `desktop/src/MarketHistory.ts` | Shared EventSource, order flow and paginated history reconciliation |
| `desktop/src/CandleChart.ts`, `desktop/src/ChartViewport.ts`, `desktop/src/ChartDrawings.tsx` | Shared chart primitives, viewport persistence and chart annotations |
| `desktop/src/main.tsx`, `desktop/src/Shell.tsx`, `desktop/src/Portfolios.tsx`, `desktop/src/style.css`, `desktop/src/uiModel.ts` | Chart-first terminal, workspaces, engine controls and market health |
| `desktop/src/GoldReplay.tsx`, `desktop/src/ReplayLab.tsx` | Shared candle and volume setup, live Gold drawing tools and stale preview removal |
| `desktop/src/GoldSession.tsx`, `desktop/src/GoldConsensus.tsx`, `desktop/src/GoldPerformance.tsx`, `desktop/src/GoldSearchControls.tsx`, `desktop/src/goldFamilies.ts` | Gold structure controls, analysis and research family support |
| `tests/test_market_data.py`, `tests/test_market_structure.py`, `desktop/tests/chartViewport.test.mjs`, `desktop/tests/uiModel.test.mjs` | Stream sharing, stale and crossed depth, reconnect, non-repainting pivots, Gold confirmation and viewport regressions |

## Verification

- Baseline on December 5, 2026 IST. 254 Python tests and 2 subtests passed, 17 frontend tests passed and the production frontend built.
- Final regression suites. 262 Python tests and 2 subtests passed. 19 frontend tests passed. Python compile check, TypeScript type check and production frontend build passed. Existing Starlette test-client deprecation and Vite main chunk size warnings remain.
- Built and ran the Apple Silicon macOS app. Opened the six primary workspaces. Observed live BTC-USDT price and depth, spread and mark price in the Desk, accessible tabs and drawing controls. Placed and undid a horizontal line. The Trading Desk also rendered candles and volume with the scanner paused.
- On an isolated paper database, observed public BTC-USDT kline, depth, trade, mark, ticker and funding fields on 5m, 10m and 45m. A completed 5-minute candle matched BingX REST on timestamp and OHLCV, and an older request returned 359 strictly earlier candles. Verification used public data and paper mode. SQLite integrity passed with zero foreign-key issues.

## Compatibility and remaining scope

There is no database schema migration. Older Gold settings and presets default to a pivot strength of three. Default profile behavior, paper wallets, existing execution adapters and credentials use their existing storage. The Desk estimates open paper P&L from the selected instrument’s fresh bid or ask and the stored fee rate. This estimate is read-only and uses top-of-book pricing. The terminal only exposes paper execution. Live exchange submission remains disconnected.

The supplied screen recording was unavailable in the workspace, so visual verification used the native app at its default MacBook-sized window. Full visual coverage of all subpages and drawing gestures is pending. The new structure rules have deterministic test coverage, with a live Gold session and optimization run for each new family still pending.

The public UI book uses timestamp-ordered snapshots. Sequence-numbered deltas, trade gap backfills, exchange-pushed funding, and authenticated private account events remain pending. The watchlist and some analytical panels still poll. The chart primitives are shared, while live and replay controllers remain distinct. Drawing tools, viewport persistence and depth differ by workspace. Automatic channel discovery, trendline projection and full zone lifecycle analysis remain pending.

Position arbitration across engines, portfolio-wide quote-driven valuation and a common position manager remain pending. Paper execution, the background supervisor and research job process retain their existing lifecycle and risk logic. Strategy research uses candles when historical ticks are unavailable. Apple Silicon load testing under sustained market traffic, frontend rendering measurements and verification across the full timeframe and workspace matrix remain pending.
