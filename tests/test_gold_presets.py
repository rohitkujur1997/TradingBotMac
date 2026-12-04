import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from binocular.gold_consensus import ConsensusQuery, LeaderboardQuery, analyze
from binocular.gold_optimization import GoldOptimization
from binocular.gold_presets import GoldPresets, PresetPayload, PresetWrite, effective_config, json_snapshot
from binocular.gold_search import SearchOptions, search_candidates, search_plan
from binocular.gold_unified import UnifiedGoldConfig
from binocular.persistence import database_session


def test_preset_revisions_survive_database_restart_without_source_run(tmp_path):
    path = tmp_path / "gold.sqlite"
    cfg = UnifiedGoldConfig(target_r=3, session_filter="London")
    source = PresetPayload(config=cfg, source_run="deleted", source_result=123)
    with database_session(path) as conn:
        repo = GoldPresets(conn.driver_connection)
        first = repo.save(PresetWrite(name="London"), source)
        with pytest.raises(ValueError):
            repo.save(PresetWrite(name="london"), source)
        revised = repo.save(PresetWrite(name="London revised", expected_revision=1),
                            source.model_copy(update={"config": UnifiedGoldConfig(target_r=4)}), first["id"])
        assert revised["revision"] == 2
        assert revised["configuration_hash"] != first["configuration_hash"]
        with pytest.raises(ValueError, match="changed"):
            repo.save(PresetWrite(name="Stale revision", expected_revision=1), source, first["id"])
        duplicate = repo.save(PresetWrite(name="Copy"), PresetPayload.model_validate(first["payload"]))
        assert duplicate["configuration_hash"] == first["configuration_hash"]
        repo.archive(duplicate["id"], 1)
    with database_session(path) as conn:
        repo = GoldPresets(conn.driver_connection)
        assert repo.get(first["id"], 1)["payload"]["config"] == json_snapshot(cfg)
        assert repo.list()[0]["id"] == first["id"]
        assert repo.list(True)[0]["id"] == duplicate["id"]
    with pytest.raises(ValidationError):
        PresetPayload.model_validate({"schema_version":99, "config":{}})
    assert PresetPayload.model_validate({"config":{"leverage":75}}).config.leverage == 75
    with pytest.raises(ValidationError):
        PresetPayload.model_validate({"config":{"leverage":76}})


def test_consensus_uses_saved_defaults_and_ignores_inactive_duplicates():
    manifest = dict(config=json_snapshot(UnifiedGoldConfig(min_reward_risk=1.25)),
                    search={"axes":{"min_reward_risk":[1,2],"target_r":[2,3]}})
    def row(number, rr, enabled, net, target=None):
        overrides = {"min_reward_risk":rr} if rr is not None else {}
        if target:
            overrides["target_r"] = target
        return dict(id=number, parameters=overrides, filters={"enforce_min_net_rr":enabled},
                    validation={"net":net,"risk_adjusted":None}, test={"net":999})
    rows = [row(1,1,False,5),row(2,2,False,4),row(3,None,True,3,3),row(4,2,True,1,3)]
    assert effective_config(manifest,rows[2]).min_reward_risk == 1.25
    result = analyze(manifest,rows,ConsensusQuery(top=5))
    assert result["eligible"] == 3 and result["original_result"] == 1
    rr = next(item for item in result["parameters"] if item["key"]=="min_reward_risk")
    assert rr["eligible"] == 2
    assert {item["value"] for item in rr["values"]} == {1.25,2}
    assert result["joint"] and result["proposals"]["Highest-ranked original"]["tested_result"] == 1


def test_large_grid_seek_and_database_pagination(tmp_path):
    config = UnifiedGoldConfig()
    search = SearchOptions(mode="grid", axes={"bins":list(range(10,30)),"atr_period":list(range(10,30))})
    _, count, total, blocks = search_plan(config,search)
    assert total == 3200
    assert len(list(search_candidates(config,search,blocks,count,count-2))) == 2
    with database_session(tmp_path/"rank.sqlite") as conn:
        db = conn.driver_connection
        optimizer = GoldOptimization(SimpleNamespace(scanner=SimpleNamespace(database=db)))
        with db:
            db.execute("INSERT INTO gold_filter_run VALUES ('grid',0,'completed',?,NULL)",
                       (json.dumps(dict(config=json_snapshot(config),search={"mode":"grid"})),))
            db.executemany("INSERT INTO gold_filter_result VALUES ('grid',?,?,?)",
                [(index,json.dumps({"id":index,"train":{"net":index,"closed":1}}),b"")
                 for index in range(1,3201)])
        total, rows = optimizer.ranked("grid",LeaderboardQuery(),offset=50,limit=10)
        assert total == 3200 and [item["id"] for item in rows] == list(range(3150,3140,-1))
        assert optimizer.read("grid",50)["completed"] == 3200


def test_session_strategy_resolves_and_cannot_override_shared_risk():
    config = UnifiedGoldConfig(session_strategies={"Sydney":{
        "preset_id":"one","revision":2,"parameters":{"atr_period":31,"target_r":3}}})
    assert config.strategy_atr_history == 31
    assert config.session_configurations["Sydney"].target_r == 3
    assert config.target_r == 2
    assert config.configuration_revision == UnifiedGoldConfig.model_validate(json_snapshot(config)).configuration_revision
    with pytest.raises(ValidationError,match="strategy parameters only"):
        UnifiedGoldConfig(session_strategies={"Sydney":{
            "preset_id":"one","revision":2,"parameters":{"risk_fraction":.01}}})


def test_exhaustive_resume_reuses_snapshot_and_continues_after_checkpoint(tmp_path, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from binocular.domain import Candle
    from binocular.gold_unified import DAY, MINUTE
    from binocular import gold_optimization as module

    async def scenario(path):
        start = 1768176000000
        end = start + 2*DAY
        split = start + (end-start)//MINUTE*7//10*MINUTE
        bars = tuple(Candle(time,MINUTE,100,101,99,100,10) for time in (start,split))
        history = AsyncMock(return_value=(bars,{}))
        monkeypatch.setattr(module,"history",history)
        monkeypatch.setattr(module,"instrument_terms",AsyncMock(return_value={
            "precision":4,"minimum":"0.0006","notional":"2","taker_fee_bps":5,
        }))
        exchange = SimpleNamespace(time=AsyncMock(return_value=end),funding=AsyncMock(return_value=[]))
        with database_session(path) as connection:
            db = connection.driver_connection
            worker = SimpleNamespace(scanner=SimpleNamespace(database=db),exchange=exchange)
            optimizer = GoldOptimization(worker)
            run = optimizer.start(UnifiedGoldConfig(),start,end,SearchOptions(
                mode="grid",include_filters=False,axes={"target_r":[1,2,3]}))
            await optimizer.task
            complete = optimizer.read(run["id"])
            assert complete["status"] == "completed"
            with db:
                db.execute("DELETE FROM gold_filter_result WHERE run_id=? AND combination>1",(run["id"],))
                db.execute("UPDATE gold_filter_run SET status='running' WHERE id=?",(run["id"],))
        with database_session(path) as connection:
            worker = SimpleNamespace(scanner=SimpleNamespace(database=connection.driver_connection),exchange=exchange)
            restarted = GoldOptimization(worker)
            assert restarted.read(run["id"])["status"] == "interrupted"
            restarted.resume(run["id"])
            await restarted.task
            recovered = restarted.read(run["id"])
            assert recovered["status"] == "completed" and recovered["results"] == complete["results"]
            assert history.await_count == 1
            page = await restarted.ranked_page(run["id"],LeaderboardQuery(),limit=1)
            assert page["total"] == 3 and len(page["results"]) == 1

    asyncio.run(scenario(tmp_path/"resume.sqlite"))


def test_load_and_apply_preset_with_pending_position_snapshot(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from binocular import api

    monkeypatch.setenv("BINOCULAR_DB",str(tmp_path/"paper.sqlite"))

    async def capture(*args,updates,**kwargs):
        return updates

    monkeypatch.setattr(api,"replay_gold_api",capture)
    with TestClient(api.app,base_url="http://localhost") as client:
        active = client.get("/api/gold/unified").json()["config"]
        preset = client.post("/api/gold/unified/presets",json={
            "name":"New Gold","payload":{"config":active | {"target_r":3,"starting_balance":8000}},
        }).json()
        worker = api.app.state.unified
        replay = client.get("/api/gold/unified/replay",params={
            "start":0,"end":60000,"preset_id":preset["id"],"preset_revision":1,
        })
        assert replay.status_code == 200 and replay.json()["target_r"] == 3
        assert worker.config.target_r == active["target_r"]
        worker.checkpoint = {"config":active,"position":{"side":1},"session":"1970-01-01"}
        # Return the saved and effective config from the API without needing a synthetic portfolio position.
        monkeypatch.setattr(worker,"state",lambda:{"configured":worker.config.target_r,
                                                  "effective":worker.effective_config(86400000).target_r})
        applied = client.post("/api/gold/unified/presets/"+preset["id"]+"/apply",
                              json={"confirmed":True,"revision":1,"current":active})
        assert applied.status_code == 200
        assert applied.json() == {"configured":3,"effective":active["target_r"]}
        assert worker.config.starting_balance == active["starting_balance"]
        assert worker.checkpoint["config"] == active


def test_consensus_replay_matches_engine_and_rejects_reusing_holdout(tmp_path, monkeypatch):
    import asyncio
    from dataclasses import asdict
    from unittest.mock import AsyncMock
    from binocular import gold_optimization as module
    from binocular.domain import Candle
    from binocular.gold_optimization import pack, replay_period
    from binocular.gold_unified import DAY, MINUTE
    from threading import Event

    async def scenario():
        start = 1768176000000
        end = start + 2*DAY
        split = start + DAY
        holdout = end + DAY
        config = UnifiedGoldConfig()
        terms = {"precision":4,"minimum":"0.0006","notional":"2","taker_fee_bps":5}
        bars = tuple(Candle(time,MINUTE,100,101,99,100,10) for time in (start,split))
        later = [Candle(holdout,MINUTE,100,101,99,100,10)]
        monkeypatch.setattr(module,"history",AsyncMock(return_value=(later,{})))
        exchange = SimpleNamespace(time=AsyncMock(return_value=holdout+DAY),funding=AsyncMock(return_value=[]))
        manifest = {"start":start,"split":split,"end":end,"config":json_snapshot(config),
                    "funding_input":[],"contract":terms}
        with database_session(tmp_path/"holdout.sqlite") as conn:
            db = conn.driver_connection
            optimizer = GoldOptimization(SimpleNamespace(scanner=SimpleNamespace(database=db),exchange=exchange))
            with db:
                db.execute("INSERT INTO gold_filter_run VALUES ('source',0,'completed',?,?)",
                           (json.dumps(manifest),pack([asdict(bar) for bar in bars])))
                db.execute("INSERT INTO gold_filter_result VALUES ('source',1,?,?)",
                           (json.dumps({"id":1,"filters":{}}),b""))
            proposal = SimpleNamespace(parameters={"target_r":3},original_result=1,start=holdout,end=holdout+MINUTE)
            output = await optimizer.replay_consensus("source",proposal)
            plain = replay_period(bars, [], terms, UnifiedGoldConfig(target_r=3), manifest, "train", Event())
            assert output["Proposal"]["train"]["net"] == plain["net_pnl"]
            report = db.execute("SELECT report FROM gold_consensus_holdout").fetchone()[0]
            assert json.loads(report)["config"]["target_r"] == 3
            with pytest.raises(ValueError,match="overlaps"):
                await optimizer.replay_consensus("source",proposal)
            proposal.start, proposal.end = split,end
            with pytest.raises(ValueError,match="after the source run"):
                await optimizer.replay_consensus("source",proposal)

    asyncio.run(scenario())


def test_overlapping_session_presets_reject_conflicting_confirmations(monkeypatch):
    from datetime import datetime
    from binocular.domain import Candle
    from binocular.gold_unified import MINUTE

    stamp = int(datetime.fromisoformat("2026-01-13T02:00:00+00:00").timestamp()*1000)
    cfg = UnifiedGoldConfig(session_strategies={
        "Sydney":{"preset_id":"s","revision":1,"parameters":{"target_r":3}},
        "Tokyo":{"preset_id":"t","revision":2,"parameters":{"target_r":4}},
    })

    def confirm(config, book, recent, candle, ranges):
        side = 1 if config.target_r == 3 else -1
        return dict(side=side, family="breakout", stop=100-side, target=100+side*2, boundary=100)

    monkeypatch.setattr(UnifiedGoldConfig,"confirm",confirm)
    windows = [window for window in cfg.all_session_windows(stamp) if window["start"] <= stamp < window["end"]]
    assert {window["name"] for window in windows} == {"Sydney","Tokyo"}
    state = {"ranges":[1.0]*cfg.strategy_atr_history,
             "gold_sessions":{item["id"]:dict(window=item,valid=True,bars=[],
                 levels={"vah":101,"val":99,"poc":100}) for item in windows}}
    events, selected = cfg.evaluate(state,Candle(stamp,MINUTE,100,101,99,100,1),True)
    assert selected is None
    rejected = [event for event in events if event["kind"]=="Entry skipped"]
    assert len(rejected) == 2 and all(event["reason"]=="Opposing session signals" for event in rejected)
    assert {event["preset_revision"] for event in rejected} == {1,2}
    assert len({event["configuration_revision"] for event in rejected}) == 2
