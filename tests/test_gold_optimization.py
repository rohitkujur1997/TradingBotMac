import asyncio
from datetime import datetime, timezone
from itertools import product
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from binocular import gold_optimization as optimization
from binocular.domain import Candle
from binocular.gold_unified import DAY, MINUTE, UnifiedGoldConfig
from binocular.persistence import database_session
from binocular.replay import replay_gold

START = int(datetime(2026, 1, 12, tzinfo=timezone.utc).timestamp())*1000
TERMS = dict(precision=4, price_precision=2, minimum="0.0006", notional="2", taker_fee_bps=5)


def test_filter_combinations_are_unique_and_stable():
    assert [tuple(flags.values()) for flags in optimization.combinations()] == list(product((False, True), repeat=3))


@pytest.mark.parametrize("cancel", [False, True])
def test_gold_optimizer_persists_independent_runs_and_cancel(monkeypatch, tmp_path, cancel):
    async def scenario():
        path = tmp_path/"filters.sqlite"
        config = UnifiedGoldConfig(starting_balance=900)
        end = START+2*DAY
        split = START+(end-START)//MINUTE*7//10*MINUTE
        candles = tuple(Candle(t,MINUTE,100,101,99,100,10) for t in
                        (*range(START,START+40*MINUTE,MINUTE), *range(split,split+40*MINUTE,MINUTE)))
        entered = asyncio.Event()
        resume = asyncio.Event()

        async def history(*args, **kwargs):
            entered.set()
            if cancel:
                await resume.wait()
            return list(candles), {}

        mocked_history = AsyncMock(side_effect=history)
        monkeypatch.setattr(optimization, "history", mocked_history)
        monkeypatch.setattr(optimization, "instrument_terms", AsyncMock(return_value=TERMS))
        evaluate = optimization.evaluate_combination
        shared = []

        def observed(rows, *args):
            shared.append(rows)
            return evaluate(rows, *args)

        monkeypatch.setattr(optimization, "evaluate_combination", observed)
        exchange = SimpleNamespace(time=AsyncMock(return_value=end), funding=AsyncMock(return_value=[]))
        with database_session(path) as db:
            worker = SimpleNamespace(scanner=SimpleNamespace(database=db.driver_connection), config=config, exchange=exchange)
            optimizer = optimization.GoldOptimization(worker)
            job = optimizer.start(config, START,end)
            await entered.wait()
            with pytest.raises(ValueError, match="already running"):
                optimizer.start(config, START,end)
            if cancel:
                optimizer.cancel(job["id"])
                resume.set()
            await optimizer.task
            result = optimizer.read(job["id"])
            assert worker.config is config
            assert not config.enforce_min_net_rr
            assert mocked_history.await_count == exchange.funding.await_count == 1
            if cancel:
                assert result["status"] == "cancelled" and not result["results"]
            else:
                assert result["status"] == "completed"
                assert len(result["results"]) == 8
                assert len(shared) == 8 and all(rows is shared[0] and rows == candles for rows in shared)
                plain = replay_gold(candles,config,start=START,end=split,contract=TERMS,visual=True)
                detail = await optimizer.detail(job["id"],1,"train")
                assert detail["run"]["events"] == plain["events"]
                assert detail["run"]["equity_points"] == plain["equity_points"]
                assert result["results"][0]["train"]["net"] == plain["net_pnl"]
                assert result["coverage"]["validation"]["available"] == 40
                reopened = optimization.GoldOptimization(worker)
                assert reopened.read(job["id"]) == result
                assert await reopened.detail(job["id"],1,"train") == detail

    asyncio.run(scenario())


def test_replay_checks_cancellation_and_excludes_future_prices():
    start = START
    bars = tuple(Candle(t, MINUTE, 100, 101, 99, 100, 1) for t in range(start,start+10*MINUTE,MINUTE))
    split = start+5*MINUTE
    config = UnifiedGoldConfig()
    assert replay_gold(bars,config,start=start,end=split,visual=True) == replay_gold(
        bars[:5],config,start=start,end=split,visual=True)
    flag = Event()
    flag.set()
    with pytest.raises(optimization.JobCancelled):
        replay_gold(bars,config,start=start,end=split,cancel=lambda:optimization.check_cancel(flag))


def test_apply_optimization_requires_confirmation_and_changes_only_gold_filters(monkeypatch, tmp_path):
    import json
    from fastapi.testclient import TestClient
    from binocular.api import app

    path = tmp_path/"apply.sqlite"
    monkeypatch.setenv("BINOCULAR_DB", str(path))
    with database_session(path) as db:
        with db.driver_connection as conn:
            conn.execute("INSERT INTO gold_filter_run VALUES (?,?,?,?,NULL)", (
                "reviewed", 1, "completed", json.dumps(dict(start=START,end=START+2*DAY))))
            conn.execute("INSERT INTO gold_filter_result VALUES (?,?,?,?)", (
                "reviewed", 8, json.dumps(dict(id=8, filters=optimization.combinations()[-1])), b"unused"))
    with TestClient(app, base_url="http://localhost") as client:
        url = "/api/gold/unified/optimizations/reviewed/results/8/apply"
        gold = client.get("/api/gold/unified").json()
        current = {key:gold["config"][key] for key in optimization.FIELDS}
        assert client.post(url,json={"confirmed":False,"current":current}).status_code == 422
        assert client.post(url,json={"confirmed":True,"current":{}}).status_code == 409
        response = client.post(url,json={"confirmed":True,"current":current})
        assert response.status_code == 200
        new = client.get("/api/gold/unified").json()
        assert new["enabled"] == gold["enabled"]
        assert new["account"]["balance"] == gold["account"]["balance"]
        assert new["config"] == {**gold["config"], **optimization.combinations()[-1]}
