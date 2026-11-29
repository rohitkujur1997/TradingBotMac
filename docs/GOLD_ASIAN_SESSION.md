# Gold Asian Reversal

## Start paper trading

1. Start the local backend and dashboard using the [macOS instructions](../README.md#run-on-macos). Start one backend for the database.
2. In **Workspace**, open **Strategy** and select **Gold Asian Reversal**. In **Strategy Lab → Configuration**, review the Gold settings and save any changes. Saving a different starting balance applies before the first processed minute on a fresh ledger. Other settings are held fixed for the current session and any open position.
3. Return to **Workspace** and select **Start Gold paper trading**. Check the worker heartbeat, last completed market-data update, and the BingX contract shown after the feed resolves. The Gold worker resumes on backend restart if its saved setting is enabled.
4. Use **Pause Gold paper trading** to suspend processing. This retains open positions and the last processed candle. Starting again backfills completed minutes before it resumes. The global **Emergency stop** pauses both workers and disables Gold until you clear the stop and start Gold again.

The Gold account is a local simulation. It uses BingX public market data and has no dependency on account credentials or the exchange order adapter.

## Strategy rules and assumptions

| Setting | Default |
| --- | --- |
| Strategy ID | `gold_asian_reversal` |
| Instrument and feed | XAU-USDT on BingX. BingX lists its GOLD(XAU)-USDT perpetual under `NCCOGOLD2USD-USDT` |
| Timezone and interval | Asia/Kolkata, one minute |
| Morning observation | 03:30–05:30 |
| Volume profile | 05:30–05:45, 40 price bins, 70% value area |
| Signal evaluation | Bars opening at or after 05:45 and before 12:00 local |
| Starting balance | 1,000 virtual USDT |
| Initial risk | 0.5% of realized equity, 2% maximum modeled daily loss, one entry per session |
| Stop | Beyond the sweep extreme by 0.25 × the 14-minute mean true range |
| Execution costs | 2 bps full spread, 2 bps slippage per fill, 5 bps fee per fill |

The session times are experimental. The original video's timezone is unverified. The noon cutoff, price bins, ATR stop, loss limit, and fill model are implementation choices. Each observation and profile interval includes its opening minute and excludes its ending minute. IANA timezone conversion applies UTC offsets for the local session date. Ambiguous and nonexistent DST boundaries suspend signals for the affected session.

Morning direction is the return from the first observation open to the last observation close. The return must exceed the configured threshold in absolute terms. A bullish morning requires a completed minute with a low below VAL and a close above VAL. A bearish morning requires a high above VAH and a close below VAH. Settings control whether the first sweep bar can confirm and how many consecutive closes are required. The opposite value-area boundary is the target. An entry needs positive reward after spread, slippage, and fees, and its size is capped by equity and the remaining daily loss budget.

The **OHLCV-estimated profile** distributes each completed candle's volume uniformly between its low and high. A flat candle allocates volume to its price bin. POC is the midpoint of the highest-volume bin. The value area expands from that bin toward the larger adjacent volume until it covers the configured percentage. VAH and VAL are the outer bin edges. Uniform allocation loses the volume concentration inside each candle. BingX returned recent fills with price, size, timestamp and fill ID in a direct API probe. A sufficiently complete historical or contiguous trade-by-trade source for the full session was not verified. **Require complete trades** blocks signals when that source is unavailable. [BingX API documentation](https://bingx-api.github.io/docs/) · [BingX Gold contract](https://bingx.com/en/tradfi/perpetual/NCCOGOLD2USD-USDT)

A simulated entry uses the confirmation close with modeled adverse execution costs. Historical recovery can record a signal but only the latest closed minute can generate a new runtime fill, within 30 seconds of the actual close. When stop and target touch in one candle, the stop takes precedence. A stop gapped through at the candle open uses the worse open. With partial exits enabled, the configured fraction closes at the value-area target. The remainder uses the stop, which can ratchet after each completed candle if the trailing ATR setting is positive. A ratchet takes effect on the next candle. Available funding history is applied at the recorded timestamp using the quantity held as the funding candle opened. Missing funding is reported. A gap or funding debit can exceed the modeled loss limit.

The worker tries to recover missing candles from REST before processing later candles. A missing minute during a session blocks subsequent signals for that session until recovered. If the position is already open, a missing minute pauses settlement at the checkpoint. BingX supports weekend Gold trading, so weekend candles use the same session rules. Temporary closures can still leave unrecoverable gaps. [BingX trading hours](https://bingx.com/en/support/articles/15593776879887/)

## Optional macOS LaunchAgent

Use the same Python environment that runs the app. Stop the foreground backend before enabling the agent. From the project root, run these commands individually as needed.

```sh
.venv/bin/python -m binocular.service enable
.venv/bin/python -m binocular.service status
.venv/bin/python -m binocular.service stop
.venv/bin/python -m binocular.service start
.venv/bin/python -m binocular.service disable
```

- `enable` installs and loads the per-user agent, starts the loopback backend on port 8765, and enables startup at your next login. It records `BINOCULAR_DB` if set at installation.
- `stop` unloads the agent for the current login. `start` loads it again. `disable` unloads it and removes the login plist.
- Closing the dashboard leaves the worker running. Ordinary macOS sleep, shutdown, logout, and file-access controls still apply. The LaunchAgent does not keep the machine awake.
- The default backend logs are `backend.log` and `backend-error.log` under `~/Library/Application Support/BinocularTradingTerminal`. If macOS denies launchd access to a checkout in a protected directory, run from a checkout in a user-owned development directory where launchd has ordinary access. Reinstall the agent after moving the checkout or Python environment.

The real login agent is opt-in. Enabling the service and enabling the Gold worker are separate actions.

## Architecture and migration

The existing scanner uses public BingX REST candles and a shared WebSocket. The Binocular indicator consumes completed candles in `strategy.py`. The original paper account persists in `paper_position` and `paper_order`. Replay walks candles chronologically. The Tauri app loads the React dashboard while FastAPI already runs as its own process.

| Files | Change |
| --- | --- |
| `binocular/gold.py`, `binocular/bingx.py` | Closed-minute Gold strategy, profile calculation, and verified exchange-symbol mapping |
| `binocular/paper.py`, `binocular/gold_runtime.py`, `binocular/replay.py` | Gold virtual account, shared simulation rules, incremental recovery, and chronological replay |
| `binocular/api.py`, `binocular/persistence.py`, `binocular/service.py` | Settings and replay API, one backend per SQLite database, and user-owned LaunchAgent |
| `binocular/migrations/versions/gold_paper.py` | Migration `0002` adds `gold_state`, `gold_event`, and `gold_candle`. Existing settings and paper tables retain their data |
| `desktop/src/GoldSession.tsx`, `desktop/src/main.tsx` | Gold chart, settings, session status, paper audit, and replay comparison |
| `tests/test_gold.py` | Profile, timezone, execution, recovery, paper isolation, and launchd lifecycle coverage |

Alembic runs during backend startup. Gold settings use the existing settings table. The Gold checkpoint, candle, and unique event records commit atomically, so a restart can resume without duplicating entries. The chart retains up to 600 minutes per contract.

## Historical replay

Select **Strategy Lab → Replay** with Gold selected, enter a UTC date range of up to seven days, and optionally enable the candidate window. The replay lists session coverage, execution events, costs, funding availability, closed-trade statistics, and mark-to-market drawdown. Choose ranges that include the entire observation window. The tool applies the selected settings to the requested range without fitting parameters.

The fixed November 24–27, 2026 comparison used 5,760 consecutive BingX minute bars and 24 funding records. All four profiles were complete in each run. Both windows used the same starting balance and cost settings.

| Profile window in Asia/Kolkata | Closed trades | Win rate | Profit factor | Max drawdown | Net P&L | Expectancy | Max consecutive losses |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 05:30–05:45 | 2 | 50% | 0.056 | 1.923 | −1.816 | −0.908 | 1 |
| 05:15–05:30 | 1 | 0% | 0.000 | 5.000 | −5.000 | −5.000 | 1 |

Sample P&L and drawdown are in virtual USDT. The two windows were set before the comparison. Four sessions and three total closed trades are insufficient to assess profitability or select a window.

## Verification and limits

Run `.venv/bin/python -m pytest -q` and `npm --prefix desktop run build`. There is no separate frontend test command in this repository. A temporary macOS LaunchAgent with login auto-start disabled passed plist validation, loaded, served the Gold API, and unloaded. Its short paused idle sample was 0.3% CPU and about 92 MiB RSS. Full login, sleep, and wake cycles were not exercised. The Gold chart and audit use completed minute data. The simulator models costs at fixed configured rates and does not model exchange order-book depth, queue position, or venue quantity constraints.
