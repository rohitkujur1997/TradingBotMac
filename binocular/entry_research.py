"""Compare execution policies for the fixed November 23–30, 2026 UTC sample."""
import argparse
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json
import sqlite3
import ssl

import httpx
import truststore

from binocular.bingx import GOLD_CONTRACT, PublicBingX
from binocular.domain import Candle
from binocular.entry import POLICIES
from binocular.gold_runtime import minutes
from binocular.gold_unified import UnifiedGoldConfig, instrument_terms
from binocular.paper import Risk
from binocular.replay import replay_gold
from binocular.research import paper_timeline
from binocular.strategy import Config, DAY

start = int(datetime(2026, 11, 23, tzinfo=timezone.utc).timestamp()*1000)
end = start + 7*DAY

async def evaluate(cached_db=None):
    async with httpx.AsyncClient(timeout=15, verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)) as client:
        exchange = PublicBingX(client)
        now = await exchange.time()
        for symbol in (GOLD_CONTRACT, "BTC-USDT"):
            try:
                print("Quote", symbol, await exchange.entry_quote(symbol), flush=True)
            except (ValueError, KeyError, httpx.HTTPError) as error:
                print("Quote unavailable", symbol, error, flush=True)
        contract = await instrument_terms(exchange)
        rows = []
        if cached_db:
            with sqlite3.connect(f"file:{cached_db}?mode=ro", uri=True) as db:
                rows = [Candle(*row) for row in db.execute(
                    """SELECT start,interval,open,high,low,close,volume FROM research_candle
                       WHERE symbol=? AND interval=60000 AND start>=? AND start<? ORDER BY start""",
                    (GOLD_CONTRACT, start, end))]
        if len(rows) != 10080:
            rows = await minutes(exchange, GOLD_CONTRACT, start, end, now)
        funding = await exchange.funding(GOLD_CONTRACT, start, end-1)
        btc = await minutes(exchange, "BTC-USDT", start-250*900000, end, now, width=900000, native="15m")
        daily_rows = await exchange.candles("BTC-USDT", "1d", limit=90, endTime=end-1)
        daily = {bar.start//DAY: bar.close for bar in daily_rows if bar.end <= end}
        btc_contract = next(row for row in await exchange.contracts() if row["symbol"]=="BTC-USDT")
    print("Coverage",len(rows),len(funding),len(btc),len(daily),flush=True)
    gold_config=UnifiedGoldConfig()
    for family in ("breakout","reversal"):
        for policy in POLICIES:
            config=gold_config.model_copy(update={"signal_family":family,"breakout_execution":policy,"reversal_execution":policy})
            run=replay_gold(rows,config,start=start,end=end,funding=funding,contract=contract,visual=True)
            entries=[e for e in run["events"] if e["kind"]=="Entry"]
            print(family,policy,json.dumps({**{key:run[key] for key in ("closed_trades","net_pnl","profit_factor","expectancy","max_drawdown")},
                "fees":run["account"]["fees"],"win_rate":run["win_rate"],
                "candidate_count":sum(e["kind"]=="Candidate" for e in run["events"]),
                "total_execution_cost":sum(run["account"][key] for key in ("fees","spread","slippage")),
                "session_results":{group["session"]:{key:group[key] for key in ("entries","net")} for group in run["breakdown"] if group["family"]==family},
                "confirmed":sum(e["kind"]=="Confirmed" for e in run["events"]),
                "entries":len(entries),"expired":sum(e["kind"]=="Entry expired" for e in run["events"]),
                "rejections":run["rejected_signals"],"session_entries":{group["session"]:group["entries"] for group in run["breakdown"] if group["family"]==family}}),flush=True)
    config=replace(Config(),tick=10**-int(btc_contract["pricePrecision"]))
    for policy in POLICIES:
        orders, metrics=paper_timeline(btc,config,Risk(entry_policy=policy),btc_contract,"BTC-USDT","15m",start,end,daily)
        print("Binocular",policy,json.dumps({**{key:value for key,value in metrics.items() if key!="entry_audit"},"entries":sum(row["state"] in ("LONG","SHORT") for row in orders)}),flush=True)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cached-db", help="Optional existing SQLite research candle cache, opened read-only")
    asyncio.run(evaluate(parser.parse_args().cached_db))
