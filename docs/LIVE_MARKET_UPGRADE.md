# Live market upgrade

## Repository audit and rollout

| Area | Finding | Implementation sequence |
| --- | --- | --- |
| Exchange and candle domain | The scanner, Gold and depth services share a socket. They use separate consumers because each owns a distinct workload. Completed aggregation checks alignment and continuity and is used by paper trading and research. | Keep those consumers and add a bounded read-only chart subscriber. Reuse subscriptions and recover synthetic candle prefixes through REST. |
| Trading Desk and chart primitives | The Desk polled a preview endpoint on a timer. Its chart already had an incremental preview path, while completed updates rebuilt indicator series. Depth overlays have their own sampling and retention rules. | Replace preview polling with streaming. Profile completed-bar rendering and stabilize indicator instances before expanding overlays. |
| Gold runtime and replay | Socket updates wake reconciliation when the minute changes. This is appropriate for entry evaluation, but the Gold workspace previously received only completed candle snapshots. The live Gold chart and replay share display code. | Stream previews directly to the live chart and keep replay on historical rows. Use native exchange history for wider Gold display intervals. |
| Liquidity and market structure | Confirmed pivots, depth sampling and sweep logic already exist. A new engine should build on those confirmation rules and carry point-in-time lifecycle metadata. | Build the reusable multi-timeframe engine once chart verification is complete. Verify prefix invariance before connecting it to strategies. |
| Unified Gold and execution | Session monitoring and eligibility are separate, and the paper engine owns position snapshots and wallet state. The live adapter is a separate boundary. | Add a strategy registry and signal contract around the existing paper engine. Keep quote-based valuation and any simulated intrabar exits separate from entry evaluation. |
| Research, presets and consensus | Existing paths already cover resumable jobs, saved strategy revisions and consensus calculations. | Extend their parameter schema and result breakdowns after deterministic strategy integration. Validate older presets and chronological folds. |
| Terminal and operations | Workspaces have shared theme and dialog components, while features have distinct polling, errors and view state. | Reuse existing primitives, then measure render cost, reconnect latency, cache size and task cleanup on the target Mac. Preserve migrations, Keychain, notifications and emergency stop. |

## First implementation slice

- The SSE endpoint uses the local API's existing Host and Origin restrictions. Clients sharing a market and timeframe share one feed. Each consumes the latest snapshot at a bounded delivery rate, so slow clients never accumulate a tick queue.
- Native kline volume is cumulative. An update replaces its native slot, and synthetic volumes sum distinct contiguous slots. Missing synthetic prefixes suppress the preview until recovery. Exchange history remains authoritative for completed candles.
- Trading Desk and Gold use incremental candle updates for previews. The Gold replay path has no market subscription. Paper and research decision logic is unchanged.
- There are no migrations in this slice. Trade-event normalization, historical trade-tick recovery, viewport persistence across restarts, completed-indicator optimization, and the new strategy phases remain pending.

## Manual verification

1. Start one backend and open Trading Desk and Unified Gold. Check the connection label, bid and ask, spread and update time on a publishing market.
2. Select 1m, 5m, 15m, 30m, 1h, 4h and 1d. Confirm the current candle changes before closing. Test 10m and 45m during an existing bucket.
3. Scroll back during live updates and then use Return to live. Compare a newly completed candle against exchange history. Verify that Gold replay remains fixed while live prices move.
4. Disconnect and reconnect the network. Check the stale/disconnected state, then verify previews recover without duplicate candles or extra volume.
