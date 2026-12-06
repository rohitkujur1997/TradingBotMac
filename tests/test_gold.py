import asyncio
from datetime import date, datetime, time, timezone
import json
import plistlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from binocular.api import Scanner, app
from binocular.bingx import gold_contract
from binocular.domain import Candle
from binocular.gold import MINUTE, GoldConfig, volume_profile
from binocular.gold_runtime import GoldRuntime
from binocular.paper import GoldPaper
from binocular.persistence import backend_lock, database_session
from binocular.replay import replay_gold
from binocular.service import LABEL, agent_definition, manage

DAY = date(2026, 11, 25)
START = int(datetime.combine(DAY, time(), timezone.utc).timestamp() * 1000)
MARKET = "NCCOGOLD2USD-USDT"


def config(**settings):
    return GoldConfig(**{
        "timezone": "UTC", "observation_start": time(), "profile_start": time(0, 2),
        "profile_end": time(0, 4), "signal_end": time(0, 20), "bins": 4, "atr_period": 2,
        **settings,
    })


def bar(i, open_, high, low, close, volume=1):
    return Candle(START + i * MINUTE, MINUTE, open_, high, low, close, volume)


def session(bull=True):
    return [
        bar(0, 111, 113, 109, 112 if bull else 110),
        bar(1, 112 if bull else 110, 114, 108, 113 if bull else 109),
        bar(2, 100, 100, 100, 100, 20 if bull else 80),
        bar(3, 120, 120, 120, 120, 80 if bull else 20),
        bar(4, 116, 117, 114, 116) if bull else bar(4, 104, 106, 103, 104),
    ]


def run(candles, cfg=None, **kwargs):
    return replay_gold(candles, cfg or config(), **kwargs)


def test_profile_weighting_and_value_area():
    cfg = config()
    start, end = START + 2 * MINUTE, START + 4 * MINUTE
    assert volume_profile(session()[2:4], start, end, cfg) == dict(val=115, vah=120, poc=117.5)
    assert volume_profile(session(False)[2:4], start, end, cfg) == dict(val=100, vah=105, poc=102.5)
    uniform = bar(2, 105, 120, 100, 105, 40)
    assert volume_profile([uniform], start, start + MINUTE, cfg) == dict(val=100, vah=115, poc=102.5)
    with pytest.raises(ValueError, match="Incomplete"):
        volume_profile(session()[2:3], start, end, cfg)
    with pytest.raises(ValueError, match="no volume"):
        volume_profile([bar(2, 110, 111, 109, 110, 0)], start, start + MINUTE, cfg)


def test_unavailable_trade_level_and_incomplete_session_are_blocked():
    unsupported = run(session(), config(profile_mode="trade_level"))
    assert unsupported["complete_profiles"] == 0
    assert "trade-level" in unsupported["events"][0]["reason"]
    assert run([row for row in session() if row.start != START + 2 * MINUTE])["complete_profiles"] == 0
    assert run(session()[:3])["events"] == []
    assert run(session()[1:])["complete_profiles"] == 0


def test_timezones_dst_and_half_open_boundaries():
    gold = GoldConfig(symbol="XAUUSDT")
    assert gold.symbol == "XAU-USDT"
    assert gold.local(gold.bounds(DAY)[0]).time() == time(3, 30)
    assert gold.bounds(DAY)[2] - gold.bounds(DAY)[1] == 15 * MINUTE
    ny = GoldConfig(timezone="America/New_York")
    assert ny.bounds(date(2026, 3, 7))[0] - ny.bounds(date(2026, 3, 8))[0] == -23 * 60 * MINUTE
    ambiguous = GoldConfig(timezone="America/New_York", observation_start=time(1, 30))
    with pytest.raises(ValueError, match="DST"):
        ambiguous.bounds(date(2026, 11, 1))
    nonexistent = GoldConfig(timezone="America/New_York", observation_start=time(2, 30))
    with pytest.raises(ValueError, match="DST"):
        nonexistent.bounds(date(2026, 3, 8))
    with pytest.raises(ValueError, match="correctly ordered"):
        config(profile_end=time(0, 1))
    assert run(session()[:4])["events"] == []
    assert run(session(), config(signal_end=time(0, 5)))["events"][-1]["kind"] == "Entry"


@pytest.mark.parametrize("bull, side", [(True, 1), (False, -1)])
def test_sweeps_and_consecutive_close_confirmation(bull, side):
    trades = run(session(bull))
    assert [(item["kind"], item["side"]) for item in trades["events"]] == [
        ("Sweep", side), ("Confirmed", side), ("Entry", side),
    ]
    cfg = config(allow_same_candle=False, confirmation_closes=2)
    rows = session(bull)
    assert [item["kind"] for item in run(rows, cfg)["events"]] == ["Sweep"]
    rows += [bar(i, 116, 117, 115, 116) if bull else bar(i, 104, 105, 103, 104) for i in (5, 6)]
    assert run(rows, cfg)["events"][-1]["time"] == START + 7 * MINUTE


def test_partial_trailing_stop_funding_and_conservative_gap_prices():
    rows = session() + [bar(5, 117, 122, 116, 121), bar(6, 108, 122, 107, 120)]
    result = run(rows, config(partial_fraction=.5), funding=[(START + 5 * MINUTE, 118, .001)])
    assert [event["kind"] for event in result["events"]] == [
        "Sweep", "Confirmed", "Entry", "Funding", "Partial", "Trail", "Stop",
    ]
    entry, funding, partial, trail, stop = result["events"][2:]
    assert partial["quantity"] == pytest.approx(entry["quantity"] / 2)
    assert funding["pnl"] < 0
    assert trail["stop"] > entry["stop"]
    assert stop["price"] == 108
    assert stop["trade_pnl"] == pytest.approx(result["net_pnl"])
    assert result["closed_trades"] == 1
    assert result["max_consecutive_losses"] == 1
    assert result["account"]["position"] is None
    assert all(event["fee"] > 0 for event in (entry, partial, stop))
    assert run(rows, config(partial_fraction=.5, trailing_atr=0))["events"][-2]["kind"] == "Partial"
    # An OHLC bar touching both thresholds exits at the stop.
    assert run(session() + [bar(5, 117, 123, 110, 121)])["events"][-1]["kind"] == "Stop"


def test_risk_and_gaps():
    cfg = config(daily_loss_fraction=.0001, max_trades=3)
    rows = session() + [bar(5, 110, 118, 109, 115), bar(6, 116, 118, 114, 116)]
    result = run(rows, cfg)
    assert result["events"][-1]["reason"] == "Session risk limit"
    assert result["net_pnl"] <= -cfg.starting_balance * cfg.daily_loss_fraction
    assert run(session() + [bar(5, 117, 121, 115, 120), bar(6, 116, 119, 114, 116)])["events"][-1]["reason"] == "Session risk limit"
    bad_reward = session()[:-1] + [bar(4, 119, 124, 114, 122)]
    assert "target is invalid" in run(bad_reward)["events"][-1]["reason"]
    gap = run(session() + [bar(6, 116, 122, 108, 120)])
    assert gap["gaps"] == 1
    assert "missing minute" in gap["blocked"]
    assert gap["account"]["position"]
    assert run(session()[:4] + [bar(7, 116, 117, 114, 116)])["events"] == []


class Exchange:
    def __init__(self):
        self.rows = session()
        self.stamp = self.rows[-1].end
        self.requests = []

    async def time(self):
        return self.stamp

    async def contracts(self):
        return [{"symbol": MARKET, "displayName": "GOLD(XAU)-USDT"}]

    async def candles(self, symbol, interval, **bounds):
        assert (symbol, interval) == (MARKET, "1m")
        self.requests.append(bounds)
        return [row for row in reversed(self.rows) if bounds["startTime"] <= row.start <= bounds["endTime"]]

    async def funding(self, *args):
        return []


class Socket:
    def attach(self, owner, channels, packet, status):
        assert channels == [f"{MARKET}@kline_1m"]
        status(True)

    def detach(self, owner):
        pass


def test_restart_gap_backfill_deduplication_and_paper_only(tmp_path, monkeypatch):
    from binocular import gold_runtime, live

    def never(*args, **kwargs):
        pytest.fail("Gold accessed live execution")

    monkeypatch.setattr(live.LiveExecution, "__init__", never)
    exchange = Exchange()
    monkeypatch.setattr(gold_runtime, "time", lambda: exchange.stamp / 1000)
    path = tmp_path / "ledger.sqlite"

    async def scenario():
        with database_session(path) as connection:
            first = GoldRuntime(Scanner(exchange, connection.driver_connection), Socket())
            first.apply(config(), True)
            first.wake = asyncio.Event()
            unfinished = exchange.rows[-1]
            exchange.stamp = unfinished.end - 1
            await first.reconcile()
            assert first.paper.events() == []
            assert first.checkpoint["cursor"] == unfinished.start
            exchange.stamp = unfinished.end
            await first.reconcile()
            assert first.paper.load()["position"]
        with database_session(path) as connection:
            second = GoldRuntime(Scanner(exchange, connection.driver_connection), Socket())
            second.wake = asyncio.Event()
            assert second.enabled
            assert second.chart[-1]["start"] == unfinished.start
            await second.reconcile()
            assert len(second.paper.events()) == 3
            exchange.rows.append(bar(6, 117, 123, 115, 121))
            exchange.stamp = exchange.rows[-1].end
            with pytest.raises(ValueError, match="missing completed 1m candle"):
                await second.reconcile()
            assert second.paper.load()["position"]
            exchange.rows.insert(-1, bar(5, 116, 117, 115, 116))
            await second.reconcile()
            assert second.paper.load()["position"] is None
            assert [event["kind"] for event in second.paper.events()] == ["Target", "Entry", "Confirmed", "Sweep"]
            assert len({event["id"] for event in second.paper.events()}) == 4
            await second.reconcile()
            assert len(second.paper.events()) == 4

    asyncio.run(scenario())


def test_stale_recovery_never_opens_a_position(tmp_path, monkeypatch):
    from binocular import gold_runtime

    exchange = Exchange()
    monkeypatch.setattr(gold_runtime, "time", lambda: exchange.stamp / 1000)
    exchange.rows.append(bar(5, 116, 117, 115, 116))
    exchange.stamp = exchange.rows[-1].end
    with database_session(tmp_path / "ledger.sqlite") as connection:
        runtime = GoldRuntime(Scanner(exchange, connection.driver_connection), Socket())
        runtime.apply(config(), True)

        async def reconcile():
            runtime.wake = asyncio.Event()
            await runtime.reconcile()

        asyncio.run(reconcile())
        assert runtime.paper.events()[0]["reason"] == "Historical or stale confirmation"
        assert not runtime.checkpoint.get("position")


def test_database_lock_and_atomic_ledger(tmp_path):
    path = tmp_path / "ledger.sqlite"
    with backend_lock(path):
        with pytest.raises(RuntimeError, match="Another Binocular"):
            with backend_lock(path):
                pytest.fail("Second backend obtained lock")
    with backend_lock(path), database_session(path) as database:
        paper = GoldPaper(database.driver_connection)
        event = dict(id="previous", session="session", time=0)
        paper.commit({"cursor": 1}, [event])
        with pytest.raises(Exception, match="UNIQUE"):
            paper.commit({"cursor": 2}, [{**event, "id": "new"}, event])
        assert [event["id"] for event in paper.events()] == ["previous"]
        assert paper.load()["cursor"] == 1


def test_api_is_disabled_initially_and_stop_requires_explicit_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "ledger.sqlite"))
    with TestClient(app, base_url="http://localhost") as client:
        initial = client.get("/api/gold").json()
        assert initial["identifier"] == "gold_asian_reversal"
        assert initial["status"] == "Paused"
        assert client.post("/api/scanner/stop", json={}).status_code == 200
        assert client.put("/api/gold", json={"enabled": True, "config": initial["config"]}).status_code == 409
        assert client.post("/api/scanner/reset", json={}).status_code == 200
        assert client.get("/api/gold").json()["enabled"] is False


def test_launch_agent_lifecycle_is_opt_in(tmp_path):
    domain = "gui/501"
    plist = tmp_path / "LaunchAgents" / f"{LABEL}.plist"
    definition = agent_definition(Path("/app/.venv/bin/python"), Path("/app"), tmp_path)
    commands = []
    loaded = False

    def launchctl(*args, quiet=False):
        nonlocal loaded
        commands.append(args)
        if args[0] == "print":
            return int(not loaded)
        if args[0] == "bootstrap":
            loaded = True
        if args[0] == "bootout":
            loaded = False
        return 0

    assert manage("status", plist, domain, launchctl) == 1
    assert not plist.exists()
    with pytest.raises(ValueError, match="Enable"):
        manage("start", plist, domain, launchctl)
    assert manage("enable", plist, domain, launchctl, definition=definition) == 0
    payload = plistlib.loads(plist.read_bytes())
    assert payload["RunAtLoad"] and payload["KeepAlive"] == {"SuccessfulExit": False}
    assert "127.0.0.1" in payload["ProgramArguments"]
    assert manage("start", plist, domain, launchctl) == 0
    assert commands[-1][0] == "kickstart"
    assert manage("stop", plist, domain, launchctl) == 0
    assert commands[-2][0] == "bootout" and plist.exists()
    assert manage("start", plist, domain, launchctl) == 0
    assert commands[-1][0] == "bootstrap"
    assert manage("disable", plist, domain, launchctl) == 0
    assert not plist.exists()


def test_gold_listing_does_not_substitute_tokenized_gold():
    class TokenOnly:
        async def contracts(self):
            return [{"symbol": "XAUT-USDT", "displayName": "XAUT(GOLD)-USDT"}]

    with pytest.raises(ValueError, match="did not list"):
        asyncio.run(gold_contract(TokenOnly(), "XAU-USDT"))


def test_gold_replay_endpoint_compares_the_same_candle_range(tmp_path, monkeypatch):
    from binocular import api

    exchange = Exchange()
    exchange.rows += [bar(5, 117, 123, 115, 121)]
    exchange.stamp = START + 20 * MINUTE
    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "ledger.sqlite"))
    monkeypatch.setattr(api, "PublicBingX", lambda client: exchange)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.put("/api/gold", json={"enabled": False, "config": config().model_dump(mode="json")}).is_success
        params = dict(start=START, end=exchange.stamp, candidate_profile_start="00:01", candidate_profile_end="00:03")
        response = client.get("/api/gold/replay", params=params)
        assert response.is_success
        result = response.json()
        assert result["market_symbol"] == MARKET
        assert result["baseline"]["closed_trades"] == 1
        assert result["baseline"]["candles"] == result["candidate"]["candles"] == 6
        assert len(result["windows"]) == 2
        assert client.get("/api/gold").json()["events"] == []


def test_empty_weekend_session_reports_missing_coverage():
    saturday = START + 3 * 24 * 60 * MINUTE
    report = run([], start=saturday, end=saturday + 24 * 60 * MINUTE)
    assert report["sessions"] == {"2026-11-28": {"net_pnl": 0, "trades": 0, "status": "No session data"}}
    assert report["complete_profiles"] == 0
    assert report["win_rate"] is None


def test_same_gold_contract_uses_independent_paper_ledgers_after_restart(tmp_path):
    from binocular.paper import Paper, Risk

    path = tmp_path / "isolated.sqlite"
    cfg = config()
    rows = session()
    close = rows[-1].end
    with database_session(path) as database:
        db = database.driver_connection
        binocular = Paper(db, Risk(starting_balance=1750))
        candidate = dict(state="LONG", time=rows[-1].start, price=116,
                         signal=dict(side=1, time=rows[-1].start, price=116, stop=112, targets=[119, 120, 122]))
        contract = dict(quantityPrecision=4, minSizeCoin=.0001, minSizeUsd=1)
        binocular.order(MARKET, "1m", dict(start=rows[-1].start, interval=MINUTE),
                        candidate, close, contract)
        gold = GoldPaper(db)
        state = {}
        for candle in rows:
            gold.commit(state, gold.step(state, candle, cfg.bounds(DAY), cfg))
        assert binocular.position(MARKET)
        assert gold.load()["position"]
        assert binocular.account({})["balance"] == 1750
        assert gold.account(state, cfg)["balance"] < 1000
    with database_session(path) as database:
        db = database.driver_connection
        gold = GoldPaper(db)
        binocular = Paper(db, Risk(starting_balance=1750))
        state = gold.load()
        exit_bar = bar(5, 117, 122, 115, 121)
        gold.commit(state, gold.step(state, exit_bar, cfg.bounds(DAY), cfg))
        assert state["position"] is None
        assert state["realized"] > 0
        assert binocular.position(MARKET)
        assert binocular.realized() == 0


def test_gold_holdout_and_fixed_windows_use_identical_time_ranges():
    from dataclasses import replace
    from binocular.replay import gold_window_trial

    cfg = config()
    rows = [replace(candle, start=candle.start + day * 1440 * MINUTE)
            for day in range(4) for candle in session()]
    runs, folds, cutoff = gold_window_trial(
        rows, [cfg, config(value_area=.6)], funding=(), start=START,
        end=START + 4 * 1440 * MINUTE, holdout=True)
    assert cutoff == START + 2 * 1440 * MINUTE
    assert len(folds) == 3
    assert runs[0]["candles"] == runs[1]["candles"]
    assert all(event["time"] > cutoff for run in runs for event in run["events"])


def test_gold_recovers_started_session_tail_after_cutoff(tmp_path, monkeypatch):
    from binocular import gold_runtime

    exchange = Exchange()
    exchange.stamp = START + 4 * MINUTE
    monkeypatch.setattr(gold_runtime, "time", lambda: exchange.stamp / 1000)
    path = tmp_path / "ledger.sqlite"

    async def scenario():
        with database_session(path) as connection:
            first = GoldRuntime(Scanner(exchange, connection.driver_connection), Socket())
            first.apply(config(signal_end=time(0, 5)), True)
            first.wake = asyncio.Event()
            await first.reconcile()
            assert first.checkpoint["cursor"] == START + 4 * MINUTE
        exchange.stamp = START + 8 * MINUTE
        with database_session(path) as connection:
            recovered = GoldRuntime(Scanner(exchange, connection.driver_connection), Socket())
            recovered.wake = asyncio.Event()
            await recovered.reconcile()
            assert recovered.checkpoint["cursor"] == START + 5 * MINUTE
            assert not recovered.checkpoint.get("position")
            assert all(event["kind"] != "Entry" for event in recovered.paper.events())

    asyncio.run(scenario())


def test_launch_agent_updates_loaded_configuration_and_rolls_back_on_failure(tmp_path):
    domain = "gui/501"
    plist = tmp_path / f"{LABEL}.plist"
    definition = agent_definition(Path("/app/new/python"), Path("/app"), tmp_path)
    previous = agent_definition(Path("/app/old/python"), Path("/app"), tmp_path, database=tmp_path / "chosen.sqlite")
    previous["EnvironmentVariables"]["BINOCULAR_FINEALGO_PROVIDER_PERMISSION"] = "granted"
    plist.write_bytes(plistlib.dumps(previous))
    loaded = True
    fail_next_bootstrap = True
    operations = []

    def launchctl(*args, quiet=False):
        nonlocal loaded, fail_next_bootstrap
        operations.append(args[0])
        if args[0] == "print":
            return int(not loaded)
        if args[0] == "bootstrap":
            if fail_next_bootstrap:
                fail_next_bootstrap = False
                return 10
            assert not loaded
            loaded = True
        if args[0] == "bootout":
            loaded = False
        return 0

    assert manage("update", plist, domain, launchctl, definition=definition) == 10
    assert plistlib.loads(plist.read_bytes()) == previous and loaded
    assert manage("enable", plist, domain, launchctl, definition=definition) == 0
    updated = plistlib.loads(plist.read_bytes())
    assert updated["ProgramArguments"][0] == "/app/new/python"
    assert updated["EnvironmentVariables"] == {"BINOCULAR_DB":str(tmp_path / "chosen.sqlite"),"BINOCULAR_SERVICE":"launchd"}
    assert operations.count("bootout") == 2
    assert manage("enable", plist, domain, launchctl, definition=definition) == 0
    assert operations.count("bootout") == 2
    assert manage("restart", plist, domain, launchctl) == 0
    assert operations.count("bootout") == 3
