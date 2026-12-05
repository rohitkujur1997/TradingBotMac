"""Reproduce the public-data comparison for Unified Gold and its two baselines."""
import argparse
import asyncio
from dataclasses import asdict
from hashlib import sha256
from datetime import datetime, timezone
from pathlib import Path
import json
import ssl

import httpx
import truststore
from binocular.bingx import GOLD_CONTRACT, PublicBingX
from binocular.domain import aggregate
from binocular.gold import GoldConfig, MINUTE
from binocular.gold_ny import NewYorkConfig
from binocular.gold_runtime import minutes
from binocular.gold_presets import PresetPayload
from binocular.gold_unified import DAY, STRUCTURE_FAMILIES, UnifiedGoldConfig, instrument_terms
from binocular.replay import replay_gold

async def run(start, end, preset=None):
    async with httpx.AsyncClient(timeout=12, verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)) as client:
        exchange = PublicBingX(client)
        now = await exchange.time()
        if end > now:
            raise ValueError("End must precede the BingX clock")
        terms = await instrument_terms(exchange)
        bars = await minutes(exchange, GOLD_CONTRACT, start, end, now)
        print("coverage", len(bars), (end - start) // MINUTE, flush=True)
        snapshot = json.dumps([asdict(bar) for bar in bars], sort_keys=True, separators=(",", ":"))
        print("candles sha256", sha256(snapshot.encode()).hexdigest(), flush=True)
        if not bars:
            raise ValueError("BingX returned no completed candles")
        try:
            funding = await exchange.funding(GOLD_CONTRACT, start, end-1)
        except (ValueError, KeyError, TypeError, httpx.HTTPError) as error:
            print("funding unavailable", str(error), flush=True)
            funding = ()
        print("funding records", len(funding), flush=True)
    config = preset.config if preset else UnifiedGoldConfig()
    cases = [("Asian baseline", GoldConfig(symbol=GOLD_CONTRACT), bars),
             ("NY baseline", NewYorkConfig(symbol=GOLD_CONTRACT), aggregate(bars, 15*MINUTE, end)),
             ("Unified", config, bars), ("Final two UTC days", config, bars)]
    if preset:
        cases = [("Exported Gold strategy (shared wallet)", config, bars)]
    else:
        cases.extend((f"{window.name} {family}", config.model_copy(update={"session_filter":window.name,"signal_family":family}), bars)
                     for window in config.sessions for family in ("breakout", "reversal", *STRUCTURE_FAMILIES))
    for label, cfg, rows in cases:
        result = replay_gold(rows, cfg, start=max(start, end - 2 * DAY) if label.startswith("Final") else start,
                             end=end, funding=funding, contract=terms)
        print(label, json.dumps({k:result[k] for k in ("closed_trades","net_pnl","expectancy","profit_factor","max_drawdown","gaps","blocked","rejected_signals")}), flush=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=lambda value: datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc),
                        default="2026-11-23", help="Inclusive UTC date")
    parser.add_argument("--end", type=lambda value: datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc),
                        default="2026-11-30", help="Exclusive UTC date")
    parser.add_argument("--preset", type=Path, help="Replay a Gold Strategy Library JSON export")
    args = parser.parse_args()
    start, end = (int(value.timestamp() * 1000) for value in (args.start, args.end))
    if not 0 < end - start <= 7 * DAY:
        parser.error("Choose one to seven UTC days")
    preset = None
    if args.preset:
        try:
            data = json.loads(args.preset.read_text())
            preset = PresetPayload.model_validate(data.get("payload", data))
        except (OSError, ValueError, AttributeError) as error:
            parser.error(f"Invalid preset export: {error}")
    asyncio.run(run(start, end, preset))


if __name__ == "__main__":
    main()
