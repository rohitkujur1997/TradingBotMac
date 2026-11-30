# vNext audit and operations

## Findings

The public README centered on one Binocular paper ledger. The local checkout already had a three-portfolio migration, separate Gold workers, a durable Telegram outbox, and a user-managed LaunchAgent. GG Shot was already excluded from active selection and execution. Its historical rows remained available in the Legacy archive. The two Gold strategies shared the public BingX client and retained separate positions, risk settings, balances, and execution tables. Binocular evaluated incrementally and used bounded histories. The two Gold workers still do some separate history and state reconstruction, and shared REST caching does not make all WebSocket subscriptions shared.

The main gaps were an ad hoc session clock, a single New York research interpretation, no guided paper reset, no break-even or losing-streak cooldown, and large history tables rendered without windowing. Priorities for subsequent work are venue maintenance and holiday evidence, durable/shared candle ingestion for long outages, evaluation on a larger untouched holdout, and a native macOS soak test with sleep and reconnect cycles.

## Checkpoint and migration

The source checkpoint at `/tmp/binocular-vnext.B5uT8W` has commit `35bbcc1` and captures the tracked and untracked worktree. Both SQLite snapshots in its `databases/` directory passed integrity checks. Copy this directory to durable storage if you need it after macOS clears temporary files. Telegram credentials stay in macOS Keychain.

Revision `0007` adds a paper reset receipt table. The reset workflow is separate from migration. Open **Telegram and Settings → Paper reset → Prepare verified backup**. Preparation pauses the paper workers and shows the verified archive path. Confirm with `RESET PAPER` only when ready to clear the active paper ledgers and restore each starting balance to 1,000 virtual USDT. This includes removing the GG Shot rows from the active database, with the historical rows retained in the archive snapshot. Cancelling leaves the workers paused for manual restart. The reset records a new generation and candle cutoff to prevent pre-reset confirmations from reentering. Delivery history and integration settings are retained.

## Strategy and market assumptions

The New York opening-range variant freezes the completed 09:30–10:30 New York profile. The previous-session variant uses the immediately preceding local calendar day's complete configured session, from 09:30 to 16:00 at default settings. It skips if the preceding range is incomplete. Both require a completed 15-minute close beyond the frozen boundary, place the protective stop at the opposite boundary, and target 1.5 times initial risk. These are experimental interpretations. Use Observation mode to record signals without opening positions. The Asian strategy retains its 03:30–05:30 direction and 05:30–05:45 profile defaults in Asia/Kolkata.

The workspace shows the strategy schedule in IST and uses IANA timezones for session boundaries. Osaka daytime gold and CME Globex gold hours are reference windows. Venue holidays can change those hours. BingX availability comes from completed candles and the exchange clock. Missing or stale data can block a session. A missing candle alone cannot identify venue maintenance. Both Gold profiles estimate volume at price by distributing candle volume over the candle range. The system does not create candles to fill gaps. [JPX gold futures](https://www.jpx.co.jp/ose-toshijuku/column/gold_future.pdf) · [CME Gold Futures](https://www.cmegroup.com/markets/metals/precious/gold/specs)

Optional break-even moves apply after candle close. Fees and slippage can still produce a net loss at a price-level break-even stop. Loss-streak cooldowns use completed paper trade outcomes. Existing settings keep both options disabled until configured.

## Verification and research

The arm64 benchmark rebuilt 24 fixture streams and 11,520 bars in 0.413 seconds wall time, 0.409 seconds CPU time, and 104.2 MiB peak RSS. Twenty-four concurrent exchange-clock readers made one mocked REST request and used 23 cached results. This measures local warm-up, not continuous live load.

Both New York variants replayed the same 384 completed public BingX 15-minute candles across 24–27 November 2026 UTC. BingX returned funding records. The opening range had four closed trades with −8.18 USDT net P&L. The previous-session variant had two closed trades with +1.05 USDT net P&L. The final two sessions returned −9.44 and −0.09 USDT respectively, with no closed trades for the previous-session variant. Fees or funding on open simulated positions can contribute to net P&L. No parameter was selected using these results. The sample is insufficient to establish profitability. Binocular replay does not yet model every optional runtime exit and risk rule.

## Run on macOS

Follow the [README](../README.md#run-on-macos) for Python, Node, and native Tauri commands. Use [LaunchAgent commands](GOLD_ASIAN_SESSION.md#optional-macos-launchagent) only when you choose login startup. The LaunchAgent setup configures rotation for runtime logs. The application respects macOS sleep and relies on gap recovery after wake.

## Automation supervisor

The backend checks opted-in paper workers every 30 seconds. A stopped worker or a heartbeat over three minutes old triggers an isolated restart. Repeated data failures generate a strategy-scoped service alert using the existing macOS and Telegram outboxes and preferences. Recovery respects the saved worker intent, emergency stop and reset lock. Strategy settings and risk rules remain user-controlled.

The workers retain their current checkpoints and candle validation. The supervisor reports worker heartbeats, data timestamps and process-local restart counts in **System health**. Gold workers can be healthy and idle outside a session. Shared socket reconnects and pending delivery totals are process-level indicators. Peak RSS is a high-water mark, and CPU is sampled between supervisor checks. A real Mac sleep/wake and live-session soak is separate from the simulated-clock coverage.
