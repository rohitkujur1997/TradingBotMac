# Replay Lab

Open **Backtesting → Replay**. The Lab is above the existing backtest. Choose a strategy, select a historical UTC range aligned to the candle interval, and load it. All three strategies run through their existing chronological engines. Binocular keeps its next-candle follow-through and historical daily price inputs. The Gold workspaces use the saved strategy configuration. The experiment uses private copies of configuration.

## Audit and design

The existing replay endpoints return whole-run strategy and P&L results. Binocular's timeline already supported a cursor, but historical downloads were capped to a single request-sized window and the old walk-forward comparison kept fixed settings. Gold had separate replay and session research endpoints. The manual simulator and candle cache use separate research state. The migrated database adds indexed `research_candle` and `research_contract` tables, with the latter capturing current public contract metadata as observed each UTC day. These snapshots do not establish historical leverage or maintenance terms for earlier dates.

- `binocular/research.py` handles durable native OHLCV pagination, gap reporting, strategy events and training-only optimization.
- `binocular/research_api.py` exposes the public-data research route and a bounded experiment worker. Disconnect cancellation is cooperative between folds.
- `binocular/replay.py` and `binocular/paper.py` add optional Gold profile audit events for the Lab.
- `desktop/src/ReplayLab.tsx` contains playback, synchronized price and volume panes, annotations and drawings, the manual ticket, the execution timeline, and scenario comparison.
- `desktop/src/replaySimulation.ts` contains simulation and higher-timeframe aggregation. Playback state saves one session per browser or Tauri webview.

## Execution and margin assumptions

Market orders enter at the next available contiguous candle open. Limit and stop orders require a touched price. An ambiguous intrabar fill favors the protective stop, and an entry candle does not award a same-candle target. A liquidation threshold breached at the open is classified as modeled liquidation. Break-even and trailing updates apply to subsequent bars. Stop edits can tighten protection only. Manual exits fill on the visible close with modeled costs.

A manual account holds one position. The default ticket risks 0.5% of equity, reserves 70%, constrains total planned and daily loss to 1% and blocks fresh risk after 5% drawdown. Public BingX metadata can provide leverage caps and minimums. Maintenance margin is a user-entered flat assumption, and price thresholds use replay candle prices. Isolated margin uses allocated collateral. Cross uses the simulated account collateral, including the displayed reserve. Venue tiers, mark-price liquidation history, multi-position margin offsets, ADL, and option contract data are unavailable in this model. No leverage recommendation is justified by the available evidence. [BingX public API documentation](https://bingx-api.github.io/docs/)

Walk-forward evaluates fixed documented candidate grids, rolling or expanding training, test windows, an optional embargo, and an untouched final holdout. Candidate ranking uses training P&L and deterministic tie-breaks. Fold results start independent accounts, and their sum represents independent fold P&L. A short training window can miss a full Gold session. Increase the training and test windows to include multiple complete sessions. The CSV scenario comparison reruns recorded manual actions through the visible cursor. It does not represent account survival probabilities or strategy-specific multi-position leverage optimizations.

## Public data benchmark

The arm64 smoke run used public BingX OHLCV between 2026-11-24 and 2026-11-28 UTC and a temporary SQLite file. Peak Python RSS was 137.1 MiB. The timing includes connector rate limits on a cold cache. The smoke run omitted funding and the separate Binocular daily fetch. Its outputs verify data and research paths and are too short to establish profitability.

| Strategy | Complete candles | Cold | Warm | Fold P&L | Holdout P&L |
|---|---:|---:|---:|---:|---:|
| Binocular, BTC-USDT 15m | 384/384 | 0.299 s | 0.004 s | −637.45 | 0.00 |
| Gold Asian Reversal, 1m | 5,760/5,760 | 11.837 s | 0.193 s | 0.00 | 0.00 |
| Gold New York Breakout, 15m | 384/384 | 0.401 s | 0.005 s | −0.50 | −5.00 |

Still open are trade-level history, venue-specific historical closure and maintenance calendars, tiered and multi-position margin, statistically grounded ruin estimates, full indicator/session panels, and native Tauri browser automation.

## Strategy backtest and manual practice

Strategy backtests open on the final result. Enter dates in IST and use **Play from start** to inspect the chart. Only complete exchange candle intervals inside the selected range are evaluated. Binocular accepts listed BingX USDT contracts. The Gold strategies use their dedicated gold instrument and fixed signal intervals.

The default **Binocular paper limits** model uses the same candle settlement, risk guards, quantity rounding, fees, spread, slippage, partial exits, break-even and trailing rules as the running paper worker. It uses a disposable ledger for one symbol and timeframe. Starting capital and leverage are explicit scenario inputs and leverage must respect the saved paper cap. The model uses currently observed exchange order minimums and precision, so historical contract terms may differ. Funding is excluded to match the running Binocular paper ledger. **Historical equity sizing** retains the previous research model. The legacy follow-through report still uses one unit per trade.

Paper-rule replay, manual fills and walk-forward require contiguous evaluation candles. A coverage report gives the missing-range count and up to twelve UTC ranges in the API. Candle pages commit independently. A later request for the same range reuses committed rows after interruption. Walk-forward results report model selection frequency across development folds and the final holdout difference against the configured baseline.

Advanced mode can show base and completed higher-timeframe candles on the same time axis. Chart height, aggregation and comparison layout are saved locally. In manual practice, drag a stop or target on the base pane or edit it in the ticket. A stop may only tighten. Manual liquidation remains an estimate using candle prices and a flat maintenance input. Cross uses the simulated account balance. Isolated uses assigned margin plus funding credited or debited while the position is open. Verified historical mark candles and historical venue margin tiers are needed for venue-accurate results.
