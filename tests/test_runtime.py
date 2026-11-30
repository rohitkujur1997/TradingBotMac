import gzip
import json
import sqlite3

from fastapi.testclient import TestClient

from binocular.api import app
from binocular.bingx import notifications
from binocular.paper import Paper, Risk


RULES = dict(quantityPrecision=3, minSizeCoin=".001", minSizeUsd="2")
ENTRY = dict(state="LONG", time=0, price=100,
             signal=dict(side=1, time=0, price=100, stop=95, targets=[105, 110, 115]))
BAR = dict(start=0, interval=60_000)


def test_paper_restart_duplicate_and_timeframe_conflict(tmp_path):
    path = tmp_path / "paper.sqlite"
    db = sqlite3.connect(path)
    paper = Paper(db)
    paper.order("BTC-USDT", "1m", BAR, ENTRY, 60_001, RULES)
    paper.order("BTC-USDT", "5m", BAR, ENTRY, 60_001, RULES)
    paper.order("BTC-USDT", "1m", BAR, ENTRY, 60_001, RULES)
    assert len(paper.orders()) == 1
    db.close()
    db = sqlite3.connect(path)
    paper = Paper(db)
    current, = paper.positions()
    assert current["fill_price"] != current["signal_price"]
    assert current["active_risk"] <= 10
    exit_event = {**ENTRY, "time": 60_000, "state": "EARLY EXIT", "price": 100}
    paper.order("BTC-USDT", "1m", {**BAR, "start": 60_000}, exit_event, 120_001, RULES)
    assert not paper.positions()
    assert paper.account({})["realized"] < 0
    db.close()


def test_paper_risk_rejects_stale_or_overleverage():
    db = sqlite3.connect(":memory:")
    paper = Paper(db)
    paper.order("BTC-USDT", "1m", BAR, ENTRY, 900_000, RULES)
    paper = Paper(db, Risk(leverage=4))
    paper.order("BTC-USDT", "1m", BAR, ENTRY, 60_001, RULES)
    assert not paper.orders()
    db.close()


def test_local_state_and_stop_survive_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "settings.sqlite"))
    heads = {"Content-Type": "application/json"}
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/state").json()["mode"] == "Paper"
        assert client.post("/api/scanner/stop").status_code == 415
        assert client.post("/api/scanner/stop", headers={**heads, "Origin": "https://example.com"}).status_code == 403
        assert client.post("/api/scanner/stop", headers=heads).json()["emergency_stop"]
        assert client.put("/api/strategy", json={"tick": -1}).status_code == 422
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/scanner/start", headers=heads).status_code == 409


def test_websocket_reconnect_and_heartbeat():
    import asyncio

    async def run():
        sent = []
        waited = []
        disconnects = []
        update = {"dataType": "BTC-USDT@kline_1m",
                  "data": {"K": {"t": 0, "o": "100", "h": "102", "l": "99", "c": "101", "v": "4"}}}
        flat = {"dataType": "BTC-USDT@kline_1m",
                "data": [{"T": 60_000, "o": "101", "h": "103", "l": "100", "c": "102", "v": "5"}]}

        class Socket:
            def __init__(self, frames):
                self.frames = iter(frames)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def recv(self):
                frame = next(self.frames)
                if isinstance(frame, Exception):
                    raise frame
                return frame

            async def send(self, frame):
                sent.append(frame)

        sockets = iter([Socket([OSError("disconnect")]),
                        Socket([gzip.compress(b"Ping"), gzip.compress(json.dumps(update).encode()),
                                gzip.compress(json.dumps(flat).encode())])])

        async def delay(seconds):
            waited.append(seconds)

        stream = notifications([("BTC-USDT", "1m")], socket_connect=lambda *a, **k: next(sockets),
                               delay=delay, on_disconnect=disconnects.append)
        assert await anext(stream) is None
        assert await anext(stream) is None
        symbol, interval, candle = await anext(stream)
        assert (symbol, interval, candle.close) == ("BTC-USDT", "1m", 101)
        _, _, candle = await anext(stream)
        assert (candle.start, candle.close) == (60_000, 102)
        assert waited == [1]
        assert disconnects == ["BingX WebSocket: disconnect"]
        assert sent[-1] == "Pong"
        await stream.aclose()

    asyncio.run(run())


def test_restart_settles_using_persisted_signal_levels(tmp_path):
    path = tmp_path / "paper.sqlite"
    db = sqlite3.connect(path)
    Paper(db).order("BTC-USDT", "1m", BAR, ENTRY, 60_001, RULES)
    db.close()

    db = sqlite3.connect(path)
    restarted = Paper(db)
    restarted.settle("BTC-USDT", "1m", dict(start=60_000, interval=60_000,
                                             close=100, low=94, high=111), 120_001)
    assert restarted.orders()[0]["state"] == "STOP LOSS"
    assert not restarted.positions()
    db.close()


def test_signed_account_snapshot_is_read_only():
    import asyncio
    import hashlib
    import hmac
    import httpx

    from binocular.account import AccountReader, Credentials

    requests = []

    def handler(request):
        requests.append(request.url.path)
        assert request.method == "GET"
        assert request.headers["X-BX-APIKEY"] == "test-key"
        canonical = b"recvWindow=5000&timestamp=1000"
        signature = hmac.new(b"test-secret", canonical, hashlib.sha256).hexdigest()
        assert request.url.query == canonical + b"&signature=" + signature.encode()
        assert request.url.params["signature"] == signature
        return httpx.Response(200, json={"code": 0, "data": []})

    async def run():
        async def clock():
            return 1000
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await AccountReader(client, clock, Credentials("test-key", "test-secret")).snapshot()
            assert "position_mode" in result

    asyncio.run(run())
    assert len(requests) == 4


def test_scanner_backfills_gaps_and_advances_incrementally():
    import asyncio

    from binocular.api import Scanner
    from binocular.domain import Candle

    def candle(i):
        return Candle(i * 60_000, 60_000, 100, 101, 99, 100, 10)

    class Exchange:
        now = 180_000

        async def time(self):
            return self.now

        async def candles(self, symbol, interval, **bounds):
            if interval == "1d":
                return []
            if "startTime" in bounds:
                start, end = bounds["startTime"], bounds["endTime"]
                if (start, end) == (180_000, 239_999):
                    assert bounds["limit"] == 1
                    return [candle(3)]
                assert (start, end) == (60_000, 119_999)
                return [candle(1)]
            return [candle(i) for i in (0, 2, 3)]

    async def run():
        exchange = Exchange()
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
            scanner = Scanner(exchange, db)
            key = "BTC-USDT", "1m"
            await scanner.refresh(*key)
            starts = [row["start"] for row in scanner.data[key]["series"]]
            assert starts == [0, 60_000, 120_000]
            exchange.now += 60_000
            await scanner.refresh(*key)
            starts = [row["start"] for row in scanner.data[key]["series"]]
            assert starts == [0, 60_000, 120_000, 180_000]
            assert scanner.engines[key].index == 3
        db.close()

    asyncio.run(run())


def test_ambiguous_live_submission_reconciles_partial_without_resubmitting(tmp_path):
    import asyncio
    from decimal import Decimal

    import pytest

    from binocular.live import Approval, Entry, LiveExecution

    class Gateway:
        attempts = 0

        async def clock(self):
            return 1000

        async def place(self, params):
            self.attempts += 1
            assert params["positionSide"] == "BOTH"
            raise TimeoutError

        async def lookup(self, entry):
            return {"status": "PARTIALLYFILLED", "executedQty": "0.3", "avgPrice": "101"}

    async def allow(entry):
        return True

    async def run():
        path = tmp_path / "live-journal.sqlite"
        gateway = Gateway()
        entry = Entry("order-one", "BTC-USDT", "BUY", Decimal("1"), Decimal("100"),
                      Decimal("95"), Decimal("110"))
        approval = Approval(entry.fingerprint(), 2000, "CONFIRM")
        db = sqlite3.connect(path)
        with pytest.raises(PermissionError):
            await LiveExecution(db, gateway, validator=allow).submit(entry, approval)
        adapter = LiveExecution(db, gateway, validator=allow, enabled=True)
        with pytest.raises(PermissionError):
            await adapter.submit(entry, Approval(entry.fingerprint(), 999, "CONFIRM"))
        assert (await adapter.submit(entry, approval))["filled"] == "0.3"
        db.close()
        db = sqlite3.connect(path)
        adapter = LiveExecution(db, gateway, validator=allow, enabled=True)
        assert (await adapter.submit(entry, approval))["state"] == "PARTIALLYFILLED"
        assert gateway.attempts == 1
        db.close()

    asyncio.run(run())


def test_terminal_pages_load_from_local_services(tmp_path, monkeypatch):

    from binocular import api as terminal_api
    from binocular.domain import Candle

    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "terminal.sqlite"))

    class Exchange:
        def __init__(self, client):
            self.client = client

        async def contracts(self):
            return [{"symbol": "BTC-USDT", "pricePrecision": 2}]

        async def time(self):
            return 180_000

        async def candles(self, symbol, interval, **bounds):
            if interval == "1d":
                return []
            return [Candle(i*60_000, 60_000, 100, 101, 99, 100, 10)
                    for i in range(3)]

        async def funding(self, symbol, start, end):
            return []

    class Account:
        def __init__(self, *args):
            pass

        async def snapshot(self):
            return {"positions": [{"symbol": "BTC-USDT", "positionAmt": "0.1"}],
                    "balances": [], "open_orders": [], "position_mode": {}}

    async def credentials():
        return object()

    monkeypatch.setattr(terminal_api, "PublicBingX", Exchange)
    monkeypatch.setattr(terminal_api, "AccountReader", Account)
    monkeypatch.setattr(terminal_api, "keychain_credentials", credentials)
    heads = {"Content-Type": "application/json"}
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/contracts").json()[0]["symbol"] == "BTC-USDT"
        assert client.put("/api/watchlist", json={"symbols": ["BTC-USDT"], "intervals": ["1m"]}).is_success
        assert client.put("/api/strategy", json={"follow_through": True}).is_success
        assert client.put("/api/risk", json={"cash_risk": 5}).is_success
        assert client.post("/api/scanner/paper", headers=heads).json()["mode"] == "Paper"

        async def put_paper_fill():
            scanner = terminal_api.scanner()
            await scanner.refresh("BTC-USDT", "1m")
            scanner.paper.order("BTC-USDT", "1m", BAR, ENTRY, 60_001, RULES)

        client.portal.call(put_paper_fill)
        snapshot = client.get("/api/state").json()
        assert len(snapshot["rows"]) == 1
        assert not snapshot["logs"]
        assert len(snapshot["account"]["positions"]) == 1
        assert len(snapshot["account"]["orders"]) == 1
        assert len(client.get("/api/chart/BTC-USDT/1m").json()["series"]) == 3
        replay = client.get("/api/backtest/BTC-USDT/1m")
        assert replay.is_success
        assert {"enabled", "disabled", "walk_forward"} <= replay.json().keys()
        linked = client.post("/api/account/read", headers=heads)
        assert linked.json()["positions"][0]["positionAmt"] == "0.1"


def test_removed_strategy_archives_history_and_blocks_new_execution(tmp_path, monkeypatch):
    from binocular.persistence import database_session

    path = tmp_path / "strategy-migration.sqlite"
    monkeypatch.setenv("BINOCULAR_DB", str(path))
    old = {"id": "previous-short", "state": "SHORT", "fill_price": 100, "time": 0,
           "symbol": "BTC-USDT", "targets": [90, 80, 70, 60]}
    with database_session(path, revision="0005") as database:
        db = database.driver_connection
        with db:
            db.execute("INSERT INTO settings VALUES (?,?)",
                       ("strategy", json.dumps({"indicator": "GG Shot", "gg_sensitivity": 50, "breakout": 12})))
            db.execute("INSERT INTO paper_order VALUES (?,?,?,?)", (old["id"], 1, -9, json.dumps(old)))
            db.execute("INSERT INTO paper_position VALUES (?,?,?)", ("BTC-USDT", "1m", json.dumps(old)))
            db.execute("INSERT INTO gg_paper_order VALUES (?,?,?,?)",
                       ("dedicated-order", 1, 0, json.dumps({**old, "id": "dedicated-order"})))
    with TestClient(app, base_url="http://localhost") as client:
        state = client.get("/api/state").json()
        assert state["strategy"]["indicator"] == "Binocular"
        assert state["strategy"]["breakout"] == 12
        assert "gg_sensitivity" not in state["strategy"]
        assert state["account"]["positions"] == state["account"]["orders"] == []
        assert state["account"]["balance"] == 1000
        assert client.get("/api/portfolios").json()["portfolios"][0]["metrics"]["realized_drawdown"] == 0
        archive = client.get("/api/portfolios/archive").json()
        assert archive["positions"] == [old]
        assert {row["id"] for row in archive["orders"]} == {"dedicated-order", old["id"]}
        assert client.put("/api/strategy", json={"indicator": "GG Shot"}).status_code == 422
        assert client.get("/api/backtest/BTC-USDT/1m", params={"indicator": "GG Shot"}).status_code == 422
        assert client.post("/api/portfolios/gg_shot/start", json={}).status_code == 404
        assert {row["id"] for row in client.get("/api/portfolios").json()["portfolios"]} == {
            "binocular", "gold_asian_reversal", "gold_ny_breakout", "gold_unified"}


def test_missing_keychain_item_has_actionable_error(tmp_path, monkeypatch):
    from binocular import api as terminal_api
    from binocular.account import KeychainCredentialError

    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "no-key.sqlite"))

    async def missing():
        raise KeychainCredentialError("Cannot read the bingx-read-key item")

    monkeypatch.setattr(terminal_api, "keychain_credentials", missing)
    with TestClient(app, base_url="http://localhost") as client:
        result = client.post("/api/account/read?positions_only=true", json={})
        assert result.status_code == 409
        assert "bingx-read-key" in result.json()["detail"]


def test_public_socket_deduplicates_and_routes_candle_and_liquidity(monkeypatch):
    import asyncio
    import json

    from binocular import bingx

    async def run():
        messages = []
        delivered = []
        socket_ready = asyncio.Event()
        queue = asyncio.Queue()

        class Socket:
            async def __aenter__(self):
                socket_ready.set()
                return self

            async def __aexit__(self, *_):
                pass

            async def send(self, message):
                messages.append(message)

            async def recv(self):
                return await queue.get()

        monkeypatch.setattr(bingx, "connect", lambda *args, **kwargs: Socket())
        stream = bingx.MarketSocket(None)
        market = "BTC-USDT@kline_1m"
        book = "BTC-USDT@depth50@500ms"
        stream.attach("scanner", [market], lambda packet: delivered.append("scanner"), lambda _: None)
        stream.attach("desk", [market, book], lambda packet: delivered.append("desk"), lambda _: None)
        await asyncio.wait_for(socket_ready.wait(), 1)
        await queue.put(json.dumps({"dataType": market, "data": {"test": True}}))
        await queue.put("Ping")
        async with asyncio.timeout(1):
            while "Pong" not in messages:
                await asyncio.sleep(.001)
        await stream.close()
        assert [json.loads(item)["dataType"] for item in messages if item != "Pong"] == [book, market]
        assert delivered == ["scanner", "desk"]

    asyncio.run(run())


def test_risk_calculator_prices_costs_without_changing_execution_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "quote.sqlite"))
    with TestClient(app, base_url="http://localhost") as client:
        original = client.get("/api/state").json()["risk"]
        form = dict(entry=100, stop=99, target=102, side=1, balance=1000, margin=100,
                    leverage=10, fee_bps=5, slippage_bps=2)
        result = client.post("/api/risk/quote", json=form)
        assert result.is_success
        assert result.json()["notional"] == 1000
        assert result.json()["estimated_risk"] > 10
        assert client.post("/api/risk/quote", json={**form, "stop": 101}).status_code == 422
        assert client.get("/api/state").json()["risk"] == original


def test_gold_daily_scanner_warms_up_after_archived_gaps():
    import asyncio

    from binocular.api import Scanner
    from binocular.bingx import GOLD_CONTRACT
    from binocular.domain import Candle
    from binocular.strategy import DAY

    candles = [Candle(day * DAY, DAY, 100, 101, 99, 100, 1) for day in (0, 2, 3, 4)]

    class Exchange:
        async def time(self):
            return 5 * DAY

        async def candles(self, symbol, interval, **bounds):
            assert (symbol, interval) == (GOLD_CONTRACT, "1d")
            assert "startTime" not in bounds
            return candles

    async def check():
        scanner = object.__new__(Scanner)
        scanner.exchange = Exchange()
        rows, _ = await scanner.history(GOLD_CONTRACT, "1d", recent_contiguous=True)
        assert rows == candles[1:]

    asyncio.run(check())


def test_paper_partial_and_trailing_settle_once(tmp_path):
    from binocular.persistence import database_session

    with database_session(tmp_path / "partial.sqlite") as database:
        paper = Paper(database.driver_connection, Risk(partial_fraction=.5, trailing_pct=2))
        paper.order("BTC-USDT", "1m", BAR, ENTRY, 60_001, RULES)
        original = paper.position("BTC-USDT")["quantity"]
        partial = dict(start=60_000, interval=60_000, open=100, low=98, high=111, close=110)
        paper.settle("BTC-USDT", "1m", partial, 120_000)
        paper.settle("BTC-USDT", "1m", partial, 120_000)
        assert paper.position("BTC-USDT")["quantity"] == original / 2
        trail = dict(start=120_000, interval=60_000, open=110, low=109, high=114, close=113)
        paper.settle("BTC-USDT", "1m", trail, 180_000)
        assert paper.position("BTC-USDT")["stop"] > 110
        paper.settle("BTC-USDT", "1m", dict(start=180_000, interval=60_000, open=105, low=104,
                     high=115, close=113), 240_000)
        assert not paper.positions()
        assert [row["state"] for row in paper.orders()] == ["STOP LOSS", "TRAIL STOP", "PARTIAL EXIT", "LONG"]
        assert paper.orders()[0]["exit_fill"] < 105
        assert paper.performance()["closed_trades"] == 1


def test_identical_rest_reads_are_shared_before_rate_limit_delay():
    import asyncio
    import httpx
    from binocular.bingx import PublicBingX

    async def scenario():
        calls = []
        def response(request):
            calls.append(request.url.path)
            return httpx.Response(200, json={"code": 0, "data": {"serverTime": 180_000}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            exchange = PublicBingX(client)
            times = await asyncio.gather(*(exchange.time() for _ in range(20)))
            assert times == [180_000] * 20
            assert len(calls) == exchange.requests == 1
            assert exchange.cache_hits == 19

    asyncio.run(scenario())


def test_scanner_run_intent_resumes_on_backend_restart(tmp_path, monkeypatch):
    import asyncio
    from binocular.api import Scanner

    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "restart.sqlite"))
    starts = []

    async def run(self):
        starts.append(self.portfolio_id)
        await asyncio.Event().wait()

    monkeypatch.setattr(Scanner, "run", run)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/portfolios/binocular/start", json={}).is_success
    with TestClient(app, base_url="http://localhost") as client:
        portfolios = client.get("/api/portfolios").json()["portfolios"]
        assert portfolios[0]["running"]
        assert client.post("/api/portfolios/binocular/pause", json={}).is_success
    with TestClient(app, base_url="http://localhost") as client:
        assert not client.get("/api/portfolios").json()["portfolios"][0]["running"]
    assert starts == ["binocular", "binocular"]


def test_paper_minimum_rejection_reports_available_exposure():
    with sqlite3.connect(":memory:") as db:
        paper = Paper(db, Risk(max_margin=1, leverage=1))
        reason = paper.order("BTC-USDT", "1m", BAR, ENTRY, 60_001, RULES)
        assert reason == ("Only 1.0000 USDT of paper exposure is available. "
                          "This contract requires at least 2.0000 USDT.")
        assert not paper.orders()
