from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient

from binocular.api import app
from binocular.domain import Candle
from binocular.gold_ny import NewYorkConfig
from binocular.persistence import database_session
from binocular.replay import replay_gold
from binocular.sessions import MarketAvailabilityService, SessionCalendar


def test_reset_requires_confirmation_archives_and_remains_idempotent_after_restart(tmp_path, monkeypatch):
    path = tmp_path / "paper.sqlite"
    monkeypatch.setenv("BINOCULAR_DB", str(path))
    old = {"id": "old", "state": "LONG", "time": 0}
    with database_session(path) as database:
        db = database.driver_connection
        with db:
            db.execute("INSERT INTO gg_paper_order VALUES (?,?,?,?)",("old",0,0,json.dumps(old)))
            db.execute("INSERT INTO paper_order VALUES (?,?,?,?)",("old",0,-25,json.dumps(old)))
            db.execute("INSERT INTO settings VALUES (?,?)",("watchlist",'{"symbols":["BTC-USDT"],"intervals":["1m"]}'))
            db.execute("INSERT INTO settings VALUES (?,?)",("telegram",'{"chat_id":"123456","enabled":false}'))
            db.execute("INSERT INTO settings VALUES (?,?)",("risk",'{"starting_balance":1400,"cash_risk":15}'))
            db.execute("INSERT INTO notification_outbox VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       ("old-alert","signal","old", "123456",0,0,0,0,0,"pending",None,"binocular"))
    with TestClient(app, base_url="http://localhost") as client:
        plan = client.post("/api/paper-reset/prepare",json={}).json()["prepared"]
        assert plan and Path(plan["backup"]).is_dir()
        assert client.post("/api/paper-reset/confirm",json={"ticket":plan["ticket"],"phrase":"wrong"}).status_code == 409
        assert client.post("/api/scanner/start",json={}).status_code == 409
        assert client.post("/api/portfolios/gold_ny_breakout/start",json={}).status_code == 409
        assert client.get("/api/state").json()["account"]["balance"] == 1375
        backup_path = Path(plan["backup"]) / path.name
        moved_path = backup_path.with_suffix(".moved")
        backup_path.rename(moved_path)
        confirmation = {"ticket":plan["ticket"],"phrase":"RESET PAPER"}
        assert client.post("/api/paper-reset/confirm",json=confirmation).status_code == 409
        assert client.get("/api/state").json()["account"]["balance"] == 1375
        moved_path.rename(backup_path)
        receipt = client.post("/api/paper-reset/confirm",json=confirmation).json()
        assert receipt["backup"] == plan["backup"]
        assert all(row["account"]["balance"]==1000 and not row["running"] and not row["account"]["orders"]
                   for row in client.get("/api/portfolios").json()["portfolios"])
        assert client.get("/api/state").json()["risk"]["cash_risk"] == 15
        assert not client.get("/api/portfolios/archive").json()["orders"]
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/paper-reset/confirm",json={"ticket":plan["ticket"],"phrase":"RESET PAPER"}).json()==receipt
        data = client.get("/api/telegram").json()
        assert data["preferences"]["chat_id"] == "123456"
        assert data["history"][0]["status"] != "pending"
        assert client.get("/api/state").json()["watchlist"]["symbols"] == ["BTC-USDT"]
    with sqlite3.connect(Path(receipt["backup"])/path.name) as backup:
        assert backup.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert backup.execute("SELECT SUM(pnl) FROM paper_order").fetchone()[0]==-25
        assert backup.execute("SELECT COUNT(*) FROM gg_paper_order").fetchone()[0]==1


def test_previous_session_profile_uses_only_complete_prior_data():
    cfg=NewYorkConfig(profile_variant="previous_session", bins=4, fee_bps=0, slippage_bps=0, spread_bps=0)
    day=date(2026,11,25)
    first,last=cfg.reference_window(day)
    start=cfg.bounds(day)[0]
    width=cfg.candle_interval
    history=[Candle(t,width,105,120,100,105,40) for t in range(first,last,width)]
    entry=Candle(start,width,113,118,113,117,1)
    future=Candle(start+width,width,117,180,110,170,99_999)
    plain=replay_gold(history+[entry],cfg,start=start,end=start+width)
    with_future=replay_gold(history+[entry,future],cfg,start=start,end=start+2*width)
    assert plain["events"] == with_future["events"][:2]
    assert plain["events"][-1]["kind"]=="Entry"
    assert plain["events"][-1]["stop"]==100
    incomplete=replay_gold(history[:-1]+[entry],cfg,start=start,end=start+width)
    assert not incomplete["account"]["position"]
    assert incomplete["rejected_signals"]["Previous configured session is missing completed candles"]==1


def test_calendar_preserves_dst_and_never_treats_a_weekend_as_venue_closure():
    cfg=NewYorkConfig()
    saturday=date(2026,3,7)
    opening=cfg.bounds(saturday)[0]
    following=cfg.bounds(saturday+timedelta(days=1))[0]
    status=SessionCalendar(cfg).schedule(opening+1)
    assert status["weekend"]
    assert status["next_observation"]==following and following-opening==23*3_600_000
    assert status["display_timezone"]=="Asia/Kolkata"
    assert MarketAvailabilityService.status(None,None,cfg.candle_interval,None)["status"]=="Unverified"
    assert MarketAvailabilityService.status(opening,opening,cfg.candle_interval,None)["status"]=="Recent completed candles"


def test_scanner_break_even_and_loss_cooldown_use_completed_marks(tmp_path):
    from binocular.paper import Paper, Risk

    with database_session(tmp_path/"risk.sqlite") as connection:
        paper = Paper(connection.driver_connection,Risk(break_even_r=.5,loss_streak_limit=1))
        market = "BTC-USDT"
        contract = dict(quantityPrecision=3,minSizeCoin=.001,minSizeUsd=1)
        def entry(stamp):
            event=dict(state="LONG",time=stamp,price=100,
                       signal=dict(side=1,time=stamp,price=100,stop=95,targets=[105,110,115]))
            return paper.order(market,"1m",dict(start=stamp,interval=60_000),event,stamp+60_000,contract)
        entry(0)
        candle = dict(start=60_000,interval=60_000,open=100,low=99,high=104,close=104)
        paper.settle(market,"1m",candle,119_999)
        assert paper.position(market)["stop"] == 95
        paper.settle(market,"1m",candle,120_000)
        assert paper.position(market)["stop"] == paper.position(market)["fill_price"]
        paper.settle(market,"1m",dict(start=120_000,interval=60_000,open=98,low=97,high=102,close=101),180_000)
        assert entry(180_000)=="Loss cooldown active"


def test_failed_upgrade_keeps_verified_backup_and_rolls_back_schema(tmp_path):
    import pytest

    path = tmp_path / "migration.sqlite"
    with database_session(path, revision="0005") as connection:
        with connection.driver_connection as db:
            db.execute("INSERT INTO settings VALUES ('strategy','{')")
            db.execute("INSERT INTO paper_order VALUES ('history',0,-10,'{}')")

    with pytest.raises(json.JSONDecodeError):
        with database_session(path):
            pytest.fail("The database must not open with a partially applied migration")

    snapshot, = (tmp_path / "migration-backups").glob("*.sqlite")
    for candidate in (path, snapshot):
        with sqlite3.connect(candidate) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0005",)
            assert db.execute("SELECT id,pnl FROM paper_order").fetchall() == [("history", -10)]
            assert db.execute("SELECT name FROM sqlite_master WHERE name='ny_gold_state'").fetchall() == []

    with database_session(path, revision="0005") as connection:
        with connection.driver_connection as db:
            db.execute("""UPDATE settings SET value='{}' WHERE key='strategy'""")
    with database_session(path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0012",)
        assert connection.execute("SELECT id,pnl FROM paper_order").fetchall() == [("history", -10)]


def test_supervisor_recovers_only_failed_opted_in_worker_and_respects_reset():
    import asyncio
    from types import SimpleNamespace
    from binocular.supervision import AutomationSupervisor

    async def scenario():
        notices = []
        async def wait():
            await asyncio.Event().wait()

        def worker(portfolio, enabled, heartbeat):
            item = SimpleNamespace(portfolio=portfolio, enabled=enabled, heartbeat=heartbeat, last_data=None,
                                   error=None, task=asyncio.create_task(wait()))
            async def close():
                item.task.cancel()
                await asyncio.gather(item.task, return_exceptions=True)
                item.task = None
            item.close = close
            item.start = lambda: setattr(item, "task", asyncio.create_task(wait()))
            return item

        scanner = worker("binocular", True, 500_000)
        scanner.stop = False
        scanner.load = lambda _: "true"
        scanner.status = "Connected"
        scanner.watermark = {}
        scanner.pause = scanner.close
        scanner.notice = lambda *args, **kw: notices.append(kw["scope"])
        asian = worker("gold_asian_reversal", True, 100_000)
        ny = worker("gold_ny_breakout", False, 100_000)
        reset = SimpleNamespace(blocked=False)
        now = 500
        supervisor = AutomationSupervisor(scanner, (asian, ny), reset, clock=lambda: now)
        old_asian, old_ny = asian.task, ny.task
        try:
            await supervisor.check()
            assert old_asian.done() and asian.task is not old_asian and ny.task is old_ny
            assert notices == [asian.portfolio]
            assert supervisor.snapshot()[1]["restarts"] == 1
            assert [item["lifecycle"] for item in supervisor.snapshot()] == ["WARMING_UP", "DEGRADED", "STOPPED"]
            scanner.last_data = now * 1000
            assert supervisor.snapshot()[0]["lifecycle"] == "RUNNING"
            replacement = asian.task
            for tick in range(1, 2881):
                now = 500 + tick * 30
                scanner.heartbeat = asian.heartbeat = now * 1000
                await supervisor.check()
            assert asian.task is replacement
            assert supervisor.snapshot()[1]["restarts"] == 1
            reset.blocked = True
            await supervisor.check()
            assert notices == [asian.portfolio]
        finally:
            for item in (scanner, asian, ny):
                await item.close()

    asyncio.run(scenario())
