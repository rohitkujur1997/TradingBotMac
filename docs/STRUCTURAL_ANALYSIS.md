# Structural Analysis

This increment is on the existing dedicated branch `feature/structural-analysis-engine`, based on `330a4ba`. The working tree was clean at the start. It adds structural analysis and two opt-in Gold signal families. The full structural-engine specification remains open.

## Architecture and compatibility

- `binocular/market_structure.py` still owns the confirmed pivot, BOS, CHoCH, and sweep rules. `binocular/structural_analysis.py` builds bounded structural snapshots from completed candles on top of those rules. It scores parallel envelopes by touches on both walls, residual error and close containment, tracks the first confirmed invalidation, checks nesting, clusters horizontal zones and derives conditional scenarios.
- `binocular/api.py` adds `GET /api/structural-analysis/{symbol}` for the seven requested timeframes and extends the existing liquidity structure response. It reuses scanner candles when current and the shared public REST adapter when history needs refreshing. There is no new exchange socket or background engine. The dashboard refreshes while open.
- `binocular/gold_unified.py` adds Channel reversal and Channel + profile reversal. Both require a confirmed 15-minute channel boundary, a nearby confirmed horizontal zone and a rejection candle. They use the existing confirmation window, risk checks, execution engine and paper ledger. The second family also requires a VAH or VAL reclaim and follow-through inside the profile. Opposed channel candidates are discarded. Geometry is evaluated from the checkpoint's previous completed bars before the trigger candle is added. Existing Gold runtime and replay use the same evaluator.
- The new families appear in the existing Gold settings, replay selectors and optimization signal-family axis. The Gold default remains the original profile strategy. No paper engine or live order path was enabled for QA.
- There is no schema migration. The optional bounded structure buffer uses the existing Gold checkpoint payload. Existing saved configurations retain their signal family and configuration revision.
- `desktop/src/features/structure/StructuralAnalysis.tsx`, `GoldSession.tsx` and `app/App.tsx` expose the dashboard. `ChartLiquidity.ts`, `GoldReplay.tsx` and `features/chart/Chart.tsx` render independently selectable channels and zones via the existing chart primitive. Major channels are blue, minor channels are purple, and midpoints are dashed. `goldFamilies.ts` labels the new Gold strategy choices.

## Verification

- Backend regression suite passed 274 tests. `tests/test_structural_analysis.py` covers channel evidence, invalidation, nesting, zone activation and invalidation, discontinuities, confirmation timing and duplicate confirmation protection.
- All 22 frontend tests and the production build passed. Vite still warns about the main bundle size.
- The new backend started with a temporary SQLite database. A public BingX Gold request returned all seven frames in 6.62 seconds on one cold run. A synthetic 150-bar snapshot averaged 4.895 ms across 500 runs. These are individual measurements without a sustained latency or memory profile.
- On the isolated running frontend in Safari, the Gold chart mounted, the channel checkbox could be toggled, and the dashboard displayed all seven real Gold frames. Exact line placement and viewport behavior were not visually verified in the packaged Tauri app.
- A scratch replay covering November 24–26, 2026 UTC returned six completed baseline trades, +5.13 USDT simulated net P&L, and 2.87 profit factor. Both new channel families returned zero completed trades in the same window. This sample does not establish improved profitability.

## Local test

1. Launch the updated backend using a scratch database so existing paper engines and records are isolated. Example from the repository root:

   ```sh
   qa_dir=$(mktemp -d /tmp/binocular-structure.XXXXXX)
   BINOCULAR_DB="$qa_dir/settings.sqlite" .venv/bin/python -m uvicorn binocular.api:app --host 127.0.0.1 --port 8765
   ```

   Use a different port and matching frontend proxy if 8765 is already serving another instance. One process may own a given database.

2. Open **Gold Intelligence → Structural Analysis**. Select each timeframe to inspect its channels, zones, and conditional scenarios. In **Workspace**, use the **Parallel channels** and **Support / resistance zones** checkboxes. In **Terminal**, the dashboard is in the Engine controls pane. Structural chart overlays are in the Liquidity view.
3. In **Research Studio**, run the same historical range with the existing Gold baseline, **Channel reversal** and **Channel + profile reversal**. The optimization signal-family axis also accepts those variants. Review trade counts and execution costs before comparing net return.

## Remaining acceptance work

- Complete the independent structural strategy suite and all six engine operating modes. The two added families run within Gold's existing session and profile warmup. There is no separate structural execution coordinator.
- Add cross-timeframe weighted confluence, live pre-entry watching and approach events, entry and exit policy variants, and full per-factor diagnostics.
- Extend zones to retests, flips, prior session and weekly levels, and independent supply/demand detection.
- Persist dated scenario history and add chart overlays for projected paths, structural events and risk rectangles with independent timeframe selection.
- Add full parity and restart coverage for structural trade execution, larger out-of-sample and walk-forward comparisons, and the requested per-regime/per-timeframe performance breakdowns.
- Validate geometry and drag/viewport interactions in the native packaged app. Existing exhaustive Grid search remains available. Optimizer architecture and the existing sampled-budget limit were not changed.

## Channel rendering and fit correction

The original display requested a 150-bar analysis slice and fed up to 12 recent pivots per side to both channel scales. Both scales used the same low-pair slope calculation and retained up to three candidates each. Its rounded keys compared offsets measured from different anchors, allowing duplicate geometry to survive. The renderer started each boundary at its confirmation time. A channel with long supporting history could therefore look like a short fragment at the latest candles.

The display now uses `channel_geometry.py` to fit separate major and minor scales over configurable completed history. The defaults are 480 and 120 bars. It requires ATR-normalized swing prominence, pivot separation, evidence on both walls, a minimum historical span, and historical close and wick containment. The common slope is refit from supporting highs and lows. The API retains supporting pivot timestamps and prices, original start, confirmation, fit quality and the first invalidating close. Geometry is compared at common timestamps to suppress overlapping duplicates across scales. The default display draws at most one valid channel per scale.

Both charts use `chartCoordinates.ts` to map historical timestamps to bar positions, extending beyond the visible window without rewriting anchors. Projected segments use dashes. The chart offers separate channel, zone, anchor, alternative and conditional scenario controls, including scenario risk and reward bands. **Structural diagnostics and fitting settings** in the analysis dashboard controls both chart views and reports lookbacks, pivot evidence, channel fit and rejection counts. The legacy channel evaluator remains in the existing Gold execution path so this display change does not alter enabled paper strategies or historical replay.

Public BingX sample captured on December 6, 2026 IST:

| Contract | Frame | Candles available / contiguous | Default selection |
| --- | --- | --- | --- |
| BTC-USDT | 15m | 479 / 479 | Descending major, 221 bars to confirmation. Ascending minor, 73 bars. |
| 1000PEPE-USDT | 15m | 479 / 479 | Descending major, 353 bars. |
| 1000PEPE-USDT | 1d | 479 / 479 | Descending major, 412 bars. |
| NCCOGOLD2USD-USDT | 15m | 479 / 479 | Descending minor, 77 bars. |
| NCCOGOLD2USD-USDT | 1h | 479 / 479 | No qualifying channel. |
| NCCOGOLD2USD-USDT | 1d | 396 / 279 | Descending major, 231 bars. |

Fit time for those six snapshots ranged from 8.6 to 29.5 ms, excluding exchange I/O. Isolated Safari QA visually confirmed BTC's blue historical channel, purple minor channel, dashed projection and pivot markers. The referenced image attachments were absent, so there was no side-by-side review. Scenario paths currently cover conditional channel reactions and the opposite boundary. Nested-breakdown and breakout-retest paths, durable scenario history, and packaged-app visual coverage across all test instruments remain open.

## Phase 2 scenario intelligence

The existing channel fitter and paper strategies are preserved. A new analysis service wraps the corrected structural snapshots. It compares major and minor direction, convergence and divergence, and identifies wick tests, recent breaks, retests and reclaims. It calculates nearby forward intersections among channel lines, valid horizontal zones, and a valid frozen Gold profile when available. Independently calculated higher and lower timeframe groups can disagree. The dashboard shows the disagreement and an advisory comparison to fresh existing strategy candidates.

Primary scenarios use a channel rejection. When the minor channel is a countertrend move, the major-channel rejection also needs a completed move beyond the recorded minor boundary. An alternative breakout scenario requires a defensible external target and a later retest. The market price, decision zone, targets, invalidation and supporting anchors are stored when each plan is generated. The chart displays each plan from its recorded origin price. Primary and alternative arrows have separate switches.

A plan becomes a **non-executable shadow signal** only after confirmation. The engine uses completed candles for confirmation and outcome tracking. Retest and rejection follow-through cannot confirm on the initial trigger candle. Outcome evaluation prioritizes invalidation if the same candle touches both stop and target. Gaps defer evaluation until the missing close is available or the horizon expires. Transition reasons, decision-zone and target touches, and favorable and adverse excursions remain queryable after a restart.

### Persistence and operation

- Migration `0013` adds `structural_scenario` and `structural_transition`. Existing rows and settings need no rewrite. Normal startup creates and verifies a migration backup before upgrading an existing database.
- `binocular/structural_scenarios.py` owns geometry interpretation, intersections, scenario creation and lifecycle rules. `binocular/scenario_service.py` owns the journal, close-based cache, background monitoring and chronological replay. The service uses the existing scanner candle cache and public adapter. It opens no additional exchange WebSocket.
- Opening a chart with structural layers or viewing the dashboard registers the evaluated frame for background analysis. Up to 24 recently requested frames are tracked in memory. Persisted active plans resume after startup. Idle frame registration is rebuilt during a new app session.
- Open **Gold Intelligence → Structural Analysis** or **Terminal → Engine controls → Structural Analysis**. The frame detail displays relationships, intersections, current plans, and recorded outcome history. **Replay last 96 candles** evaluates chronological prefixes with the same detector and transition rules and writes no journal rows. The Gold replay continues to validate the existing paper strategy separately.

### Phase 2 verification and limits

- Public BingX scratch QA exercised BTC 5m and 15m, 1000PEPE 5m, 15m and 1d, and Gold 15m, 1h and 1d, plus seven-frame Gold context. BTC 15m identified a minor bullish recovery within a major bearish structure, found a qualifying future intersection, and recorded both plans. In the same sample 1000PEPE 15m reported a break with no active channel. Gold 1h returned no qualifying structure.
- One-symbol chart endpoint samples took approximately 0.42–1.14 seconds including public exchange I/O. Structural geometry is cached per completed close. The research replay uses the existing single research slot and runs off the event loop. Sustained M1 resource measurements remain open.
- Shadow signals do not submit orders or change Gold or scanner decisions. There is no net profitability metric for shadow signals. Strategy mode switching, fee-adjusted execution comparators, out-of-sample and walk-forward reports, supply/demand-specific intersections, and durable channel-version tracking independent of scenario records remain open. Historical scenario replay has no frozen Gold profile feed. Archived scenario arrows are not drawn on the live chart.
- Isolated Safari QA displayed the BTC 15m primary and alternative paths after **Focus scenarios**. The control moves the viewport on request. Background scenario refreshes do not force a viewport change.
- The isolated BTC 15m replay evaluated 96 candles in 0.62 seconds. It generated nine plans, five reached a decision zone, one confirmed, seven finished invalidated, and two were still approaching. No plan reached a final target in that sample. These counts describe scenarios without execution costs or fills.
