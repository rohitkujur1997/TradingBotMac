import asyncio
from copy import deepcopy
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
from time import monotonic, sleep

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from binocular.finealgo.api import router
from binocular.finealgo.domain import Preferences, ProviderApproval, ProviderConfiguration, provider_stamp, public_scan
from binocular.finealgo.reports import LIMIT, report, units
from binocular.finealgo.service import FineAlgo, ProviderError, fetch_public
from binocular.notifications import NotificationPreferences, NotificationService
from binocular.persistence import database_session

FIXTURE = json.loads((Path(__file__).parent / "fixtures/finealgo_public.json").read_text())
NOW = int(provider_stamp(FIXTURE["last_run"]) / 1_000_000) + 147


class Scanner:
    def __init__(self, db):
        self.database = db

    def load(self, key):
        return None


class Transport:
    def __init__(self):
        self.sent = []

    async def send_html(self, token, chat, text):
        self.sent.append((chat, text))


def service(connection, *, client=None, now=lambda: NOW, authorized=False):
    db = connection.driver_connection
    notifier = NotificationService(Scanner(db), None, Transport(), None, clock=now)
    notifier.preferences = NotificationPreferences(enabled=True, chat_id="501", commands_enabled=False)
    notifier.token = "fake-token"
    result = FineAlgo(db, client, notifier, clock=now)
    if authorized and not result.authorized:
        with db:
            result.store.write("provider_configuration", ProviderConfiguration(
                approval_reference="Fixture-only test approval", recorded_at=int(now())).model_dump())
    notifier.finealgo = result
    return result


def variant(delta=300):
    data = deepcopy(FIXTURE)
    data["last_run"] = datetime.fromtimestamp(provider_stamp(FIXTURE["last_run"]) / 1e6 + delta,
                                               timezone.utc).isoformat()
    return data


def test_anonymous_fixture_repeated_and_missing_keys_null_side_and_public_states():
    scan = public_scan(FIXTURE, NOW)
    assert list(scan["bots"]) == ["btc_momentum", "crypto_trend", "crypto_dip", "gold_trend", "nasdaq_bot", "study_b"]
    assert sum(len(bot["pairs"]) for bot in scan["bots"].values()) == 33
    btc = scan["bots"]["btc_momentum"]["pairs"][0]
    assert btc["side"] is None and btc["trend"] is None
    assert len({check["id"] for check in btc["checks"]}) == 4
    assert {check["key"] for check in btc["checks"]} == {"x"}
    gold = scan["bots"]["gold_trend"]["pairs"][0]
    assert (gold["passed"],gold["total"],gold["state"],gold["trend"]) == (2,2,"LOOKING","UP")
    cash = next(pair for pair in scan["bots"]["crypto_trend"]["pairs"] if pair["symbol"] == "BCHUSDT")
    assert cash["state"] == "RUNNING" and cash["side"] is None and cash["restricted"]
    assert cash["checks"][0]["key"] is None


def test_dynamic_schema_and_duplicate_labels_are_safe():
    data = variant(0)
    data["bots"]["exotic"] = deepcopy(data["bots"]["gold_trend"])
    pair = data["bots"]["exotic"]["coins"][0]
    pair.update(state="WAITING_FOR_NEWS", entry=123, direction="LONG")
    pair["checks"].append({"label": " Trend   Engine ", "ok": False, "text": "waiting", "metadata": "new field"})
    scan = public_scan(data, NOW)
    result = scan["bots"]["exotic"]["pairs"][0]
    assert result["source_state"] == "WAITING_FOR_NEWS"
    assert result["state"] == "UNKNOWN"
    assert "entry" not in result and "direction" not in result
    assert result["checks"][0]["id"] == "1:trend engine"
    assert result["checks"][-1]["id"] == "2:trend engine"
    with pytest.raises(ValueError, match="anonymous"):
        public_scan(dict(data, member=True), NOW)


def test_history_baseline_dedup_changes_and_last_valid_after_missing(tmp_path):
    with database_session(tmp_path / "finealgo.sqlite") as conn:
        engine = service(conn)
        first = public_scan(FIXTURE, NOW)
        assert engine.ingest(first)["inserted"]
        assert not engine.store.events()
        assert not engine.ingest(dict(first, retrieved=NOW+20))["inserted"]
        data = variant()
        data["regime_up"] = True
        data["bots"]["fresh"] = deepcopy(data["bots"]["gold_trend"])
        data["bots"]["crypto_trend"]["coins"].pop(1)
        btc = data["bots"]["crypto_trend"]["coins"][0]
        btc["checks"][0]["text"] = "trend UP"
        btc["checks"][1]["ok"] = True
        btc.update(passed=3, state="RUNNING")
        data["bots"]["crypto_dip"]["coins"][0]["state"] = "LOOKING"
        second = public_scan(data, NOW+300)
        engine.ingest(second)
        events = engine.store.events()
        assert {"new_bot", "new_symbol", "missing_symbol", "trend_reversed", "score_up", "all_passing",
                "condition_passed", "running", "bot_resumed", "regime"} <= {event["kind"] for event in events}
        result = engine.store.history("crypto_trend", "BTCUSDT", 0, 10**17)
        assert [row["passed"] for row in result] == [3, 2]
        assert result[1]["checks"][0]["text"] == "trend DOWN"
        assert engine.store.last_pair("crypto_trend", "BTCUSDT", second["stamp"])["passed"] == 2
        engine.ingest(public_scan(variant(600), NOW+600))
        later = engine.store.events(scan=provider_stamp(variant(600)["last_run"]))
        assert {"score_down","condition_failed","looking","bot_paused"} <= {event["kind"] for event in later}
        returned = FIXTURE["bots"]["crypto_trend"]["coins"][1]["symbol"]
        assert not any(event["kind"]=="new_symbol" and event["symbol"]==returned for event in later)


def test_report_escapes_html_splits_bot_sections_and_labels_restricted_running():
    data = deepcopy(FIXTURE)
    data["bots"]["gold_trend"]["name"] = "<Gold & Gold>"
    data["bots"]["gold_trend"]["coins"][0]["checks"][0]["text"] = "<unsafe>"
    for i in range(30):
        data["bots"][f"extra_{i}"] = deepcopy(data["bots"]["crypto_trend"])
    scan = public_scan(data, NOW)
    messages = report(scan, [], Preferences(), now=NOW)
    assert len(messages) > 1 and max(map(units, messages)) <= LIMIT
    assert all(message.startswith("<b>FineAlgo Market Scanner</b>") for message in messages)
    combined = "\n".join(messages)
    assert "&lt;Gold &amp; Gold&gt;" in combined and "<Gold" not in combined
    assert "BCHUSDT" in combined and "🔒 Member details" in combined

    class Tags(HTMLParser):
        def handle_starttag(self, tag, attrs):
            assert tag == "b" and not attrs

    for message in messages:
        Tags().feed(message)


def test_report_and_notification_dedup_restart_outbox_and_settings(tmp_path):
    path = tmp_path / "finealgo.sqlite"
    clock = [NOW]
    with database_session(path) as conn:
        engine = service(conn, now=lambda: clock[0], authorized=True)
        prefs = Preferences(enabled=True,cooldown=15,symbols={"crypto_trend":{"ETHUSDT":False}})
        engine.configure(prefs)
        engine.ingest(public_scan(FIXTURE,NOW),live=True)
        assert not engine.store.events()
        assert engine.store.read("provider")["due"] == NOW+300
        initial = engine.store.db.execute("SELECT COUNT(*) FROM notification_outbox WHERE scope='finealgo_report'").fetchone()[0]
        assert initial >= 1
    with database_session(path) as conn:
        engine = service(conn,now=lambda: clock[0],authorized=True)
        assert engine.store.preferences()==prefs
        engine.ingest(public_scan(FIXTURE,NOW+5),live=True)
        assert engine.store.db.execute("SELECT COUNT(*) FROM notification_outbox").fetchone()[0] == initial
        asyncio.run(engine.notifier.deliver_one(NOW))
        assert engine.notifier.transport.sent[0][0]=="501"
        assert engine.notifier.transport.sent[0][1].startswith("<b>")
        for delta, passed in [(300,3),(600,2),(900,3)]:
            clock[0]=NOW+delta
            data=variant(delta)
            data["bots"]["btc_momentum"]["coins"][0]["passed"]=passed
            engine.ingest(public_scan(data,clock[0]),live=True)
        messages=engine.store.db.execute("SELECT message FROM notification_outbox WHERE scope='finealgo_event'").fetchall()
        assert sum("Conditions improving" in row[0] for row in messages)==1
        assert sum("Conditions declining" in row[0] for row in messages)==1


def test_offline_recovery_retry_after_and_access_restriction(tmp_path):
    clock = [NOW]
    responses = iter([httpx.Response(429, headers={"Retry-After":"420"}),
                      httpx.Response(502), httpx.Response(200,json=variant(720)),
                      httpx.Response(403)])

    async def scenario(conn):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: next(responses))) as client:
            engine = service(conn, client=client, now=lambda:clock[0],authorized=True)
            engine.configure(Preferences(enabled=True,reports=False))
            await engine.poll()
            assert engine.status()["due"]==NOW+420
            assert engine.control("refresh")["due"]==NOW+420
            clock[0]=NOW+300
            await engine.poll()
            assert engine.status()["diagnostics"]["http_status"]==429
            clock[0]=NOW+420
            await engine.poll()
            assert engine.status()["due"]==NOW+720
            clock[0]=NOW+720
            await engine.poll()
            assert engine.status()["status"]=="online"
            assert {event["kind"] for event in engine.store.events()}=={"api_unavailable","api_recovered"}
            clock[0]+=300
            with pytest.raises(ProviderError,match="denied access") as error:
                await fetch_public(client,clock[0])
            assert error.value.blocked

    with database_session(tmp_path / "finealgo.sqlite") as conn:
        asyncio.run(scenario(conn))


def test_worker_does_not_fetch_without_provider_permission(tmp_path):
    async def scenario(conn):
        engine=service(conn)
        engine.configure(Preferences(enabled=True))
        engine.start()
        await asyncio.sleep(0)
        await engine.close()
        assert engine.status()["authorized"] is False
        assert engine.store.snapshot() is None

    with database_session(tmp_path / "finealgo.sqlite") as conn:
        asyncio.run(scenario(conn))


def test_private_authorized_commands_and_mute(tmp_path):
    with database_session(tmp_path / "finealgo.sqlite") as conn:
        engine = service(conn)
        engine.ingest(public_scan(FIXTURE,NOW))
        engine.notifier.preferences = NotificationPreferences(enabled=True,chat_id="501",commands_enabled=True)
        update = lambda index, chat, command: {"update_id":index,"message":{"date":NOW,"chat":{"id":chat},"text":command}}
        batch = [update(1, 502,"/mute"),update(2,501,"/finealgo"),update(3,501,"/mute")]
        engine.notifier.accept_updates(batch,NOW)
        queued = engine.store.db.execute("SELECT COUNT(*) FROM notification_outbox WHERE scope='finealgo_command'").fetchone()[0]
        assert queued >= 2
        engine.notifier.accept_updates(batch,NOW)
        assert engine.store.db.execute("SELECT COUNT(*) FROM notification_outbox").fetchone()[0]==queued
        assert engine.store.read("muted_until")==NOW+3600
        engine.notifier.accept_updates([update(4,501,"/unmute")],NOW)
        assert engine.store.read("muted_until")==0


def test_local_import_overview_history_activity_and_settings_routes(tmp_path):
    with database_session(tmp_path / "finealgo.sqlite") as conn:
        app=FastAPI()
        app.include_router(router)
        app.state.finealgo=service(conn)
        with TestClient(app) as client:
            response=client.post("/api/finealgo/import",json=FIXTURE)
            assert response.status_code==201
            assert response.json()["inserted"]
            assert not client.post("/api/finealgo/import",json=FIXTURE).json()["inserted"]
            assert client.post("/api/finealgo/import",json={}).status_code==422
            assert "gold_trend" in client.get("/api/finealgo/overview").json()["snapshot"]["bots"]
            result=client.get("/api/finealgo/history",params={"bot":"gold_trend","symbol":"XAUUSD"}).json()
            assert result["rows"][0]["passed"]==2
            assert client.get("/api/finealgo/activity").json()==[]
            assert client.put("/api/finealgo/settings",json={"frequency":15}).json()["preferences"]["frequency"]==15


def test_authorized_worker_fetches_baseline_and_waits_for_provider_countdown(tmp_path):
    async def scenario(conn):
        reached=asyncio.Event()
        calls=[]
        def handler(request):
            assert request.url.host=="finealgo.com"
            assert "cookie" not in request.headers
            assert "authorization" not in request.headers
            calls.append(request.url)
            reached.set()
            return httpx.Response(200,json=FIXTURE,headers={"Set-Cookie":"session=public; Path=/"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            engine=service(conn,client=client,authorized=True)
            engine.configure(Preferences(enabled=True,reports=False))
            engine.start()
            try:
                await asyncio.wait_for(reached.wait(),1)
                assert engine.store.snapshot()["stamp"]==provider_stamp(FIXTURE["last_run"])
                assert engine.status()["due"]==NOW+300
                assert not client.cookies
                assert len(calls)==1
            finally:
                await engine.close()
    with database_session(tmp_path / "finealgo.sqlite") as conn:
        asyncio.run(scenario(conn))


def test_malformed_snapshots_do_not_replace_last_valid_observation(tmp_path):
    async def scenario(conn):
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"online":True}))) as client:
            clock = [NOW]
            engine=service(conn,client=client,authorized=True,now=lambda:clock[0])
            engine.configure(Preferences(enabled=True,reports=False))
            engine.ingest(public_scan(FIXTURE,NOW),live=True)
            clock[0] += 300
            await engine.poll()
            assert engine.status()["status"]=="unavailable"
            assert engine.store.snapshot()["stamp"]==provider_stamp(FIXTURE["last_run"])
            assert [event["kind"] for event in engine.store.events()]==["api_unavailable"]
    with database_session(tmp_path / "finealgo.sqlite") as conn:
        asyncio.run(scenario(conn))


def test_existing_application_serves_finealgo_alongside_trading_after_restart(tmp_path, monkeypatch):
    from binocular.api import app

    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "binocular.sqlite"))
    monkeypatch.delenv("BINOCULAR_FINEALGO_PROVIDER_PERMISSION", raising=False)
    with TestClient(app, base_url="http://localhost") as client:
        app.state.finealgo.clock = lambda: NOW
        assert client.get("/api/state").status_code == 200
        assert client.get("/api/portfolios").status_code == 200
        assert client.get("/api/telegram").status_code == 200
        assert client.post("/api/finealgo/import", json=FIXTURE).json()["inserted"]
        assert client.get("/api/finealgo/overview").json()["health"]["authorized"] is False
        assert client.get("/api/finealgo/overview", headers={"Origin":"https://untrusted.example"}).status_code == 403
    with TestClient(app, base_url="http://localhost") as client:
        data = client.get("/api/finealgo/overview").json()["snapshot"]
        assert data["source"] == "import"
        assert "gold_trend" in data["bots"]
        assert client.get("/api/state").status_code == 200


def test_monitor_controls_and_worker_avoid_duplicate_or_overlapping_requests(tmp_path):
    async def scenario(conn):
        clock = [NOW]
        started = asyncio.Event()
        release = asyncio.Event()
        second = asyncio.Event()
        calls = []
        updated = variant(300)
        updated["bots"]["gold_trend"]["coins"][0]["passed"] = 1

        async def handler(request):
            assert request.method == "GET"
            calls.append(clock[0])
            if len(calls) == 1:
                started.set()
                await release.wait()
                return httpx.Response(200, json=FIXTURE)
            second.set()
            return httpx.Response(200, json=updated)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            engine = service(conn, client=client, now=lambda:clock[0], authorized=True)
            engine.control("start")
            engine.start()
            task = engine.task
            engine.start()
            assert engine.task is task
            try:
                await asyncio.wait_for(started.wait(), 1)
                engine.control("refresh")
                await engine.poll()
                assert len(calls) == 1
                release.set()

                async def wait_for_count(count):
                    deadline = asyncio.get_running_loop().time() + 1
                    while engine.store.db.execute("SELECT COUNT(*) FROM finealgo_scan").fetchone()[0] != count:
                        assert asyncio.get_running_loop().time() < deadline
                        await asyncio.sleep(.01)
                await wait_for_count(1)
                assert engine.control("refresh")["due"] == NOW+300
                clock[0] += 300
                engine.wake.set()
                await asyncio.wait_for(second.wait(), 1)
                await wait_for_count(2)
                assert {event["kind"] for event in engine.store.events()} == {"score_down"}
                assert engine.store.db.execute(
                    "SELECT COUNT(*) FROM notification_outbox WHERE scope='finealgo_report'").fetchone()[0] >= 2
                assert engine.store.db.execute("SELECT COUNT(*) FROM finealgo_scan").fetchone()[0] == 2
            finally:
                engine.control("stop")
                await engine.close()

    with database_session(tmp_path / "finealgo.sqlite") as conn:
        asyncio.run(scenario(conn))


def test_permission_and_database_errors_are_distinct(tmp_path):
    with database_session(tmp_path / "finealgo.sqlite") as conn:
        app = FastAPI()
        app.include_router(router)
        app.state.finealgo = service(conn)
        with TestClient(app) as client:
            assert client.get("/api/finealgo/overview").json()["health"]["code"] == "provider_policy"
            assert client.post("/api/finealgo/monitor/start", json={}).status_code == 403
            assert client.post("/api/finealgo/import", json=FIXTURE).status_code == 201
            rows = client.get("/api/finealgo/analytics?window_hours=24").json()
            assert len(rows) == 6
            with conn.driver_connection as db:
                db.execute("ALTER TABLE finealgo_scan RENAME TO finealgo_scan_test")
            response = client.get("/api/finealgo/overview")
            assert response.status_code == 503
            assert "database error" in response.json()["detail"]


def test_finealgo_diagnostics_distinguish_local_gate_http_and_transport(tmp_path):
    async def scenario(conn):
        calls = []
        clock = [NOW]
        responses = iter([
            httpx.Response(403, headers={"Content-Type": "text/html; charset=utf-8"}),
            httpx.ConnectError("private implementation data"),
        ])

        def handler(request):
            calls.append(str(request.url))
            outcome = next(responses)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            engine = service(conn, client=client)
            engine.configure(Preferences(enabled=True))
            await engine.poll()
            before = engine.status()["diagnostics"]
            assert calls == []
            assert not before["permission_configured"]
            assert before["last_requested"] is None
            assert before["http_status"] is None

            permitted = service(conn, client=client, authorized=True, now=lambda:clock[0])
            await permitted.poll()
            denied = permitted.status()
            assert denied["code"] == "provider_access_denied"
            assert denied["diagnostics"]["last_requested"] == NOW
            assert denied["diagnostics"]["http_status"] == 403
            assert denied["diagnostics"]["content_type"] == "text/html; charset=utf-8"

            permitted.control("stop")
            with pytest.raises(ProviderError, match="renewed"):
                permitted.control("start")
            permitted.configure_provider(ProviderApproval(
                confirmed=True, approval_reference="Fixture renewed approval"))
            clock[0] += 300
            await permitted.poll()
            offline = permitted.status()
            assert offline["code"] == "provider_unavailable"
            assert offline["diagnostics"]["http_status"] is None
            assert offline["diagnostics"]["content_type"] is None
            assert "private implementation data" not in offline["reason"]

    with database_session(tmp_path / "diagnostics.sqlite") as conn:
        asyncio.run(scenario(conn))


def test_saved_approval_drives_api_worker_reports_and_persists_across_restart(tmp_path):
    path = tmp_path / "workflow.sqlite"
    clock = [NOW]
    requests = []
    second = variant(300)
    gold = second["bots"]["gold_trend"]["coins"][0]
    gold["passed"] = 1
    gold["checks"][0].update(ok=False, text="trend DOWN")
    third, fourth = variant(600), variant(900)
    limited = third["bots"]["gold_trend"]["coins"][0]
    limited.update(state="RUNNING", side="LONG", passed=None, total=None,
                   checks=[{"label":"Trade running","ok":True,"text":"Entry and exit plan are for members"}],
                   entry=321, stop_loss=300, targets=[340])
    resumed = fourth["bots"]["gold_trend"]["coins"][0]
    resumed["checks"][0]["text"] = "trend UP"
    resumed["side"] = "LONG"
    responses = [FIXTURE, second, third, fourth, fourth]
    endpoint = "https://finealgo.com/api/approved-engine"

    def handler(request):
        assert request.method == "GET"
        assert str(request.url) == endpoint
        assert "cookie" not in request.headers and "authorization" not in request.headers
        requests.append(clock[0])
        return httpx.Response(200, json=responses[len(requests)-1])

    @asynccontextmanager
    async def lifespan(app):
        with database_session(path) as connection:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as provider:
                engine = service(connection, client=provider, now=lambda: clock[0])
                app.state.finealgo = engine
                engine.start()
                try:
                    yield
                finally:
                    await engine.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(router)

    def wait_for(client, count, request_count):
        deadline = monotonic() + 3
        while monotonic() < deadline:
            data = client.get("/api/finealgo/overview").json()
            if (data["snapshots"] == count and len(requests) == request_count
                    and data["health"].get("last_success") == clock[0]):
                return data
            sleep(.02)
        pytest.fail("The scheduled worker did not finish the expected fixture scan.")

    async def deliver(engine):
        while engine.notifier.outbox.due(clock[0]):
            await engine.notifier.deliver_one(clock[0])

    def report_messages(transport):
        return [message for _, message in transport.sent if "<b>FineAlgo Market Scanner</b>" in message]

    approve = dict(endpoint=endpoint, confirmed=True, approval_reference="Fixture-only approval reference")
    with TestClient(app) as client:
        assert client.get("/api/finealgo/overview").json()["health"]["worker_running"]
        assert client.post("/api/finealgo/monitor/start").status_code == 403
        assert not requests
        for endpoint_value in ("https://finealgo.com.evil.test/api/engine", "http://finealgo.com/api/engine",
                               "https://finealgo.com/api/engine?token=secret", "https://finealgo.com/api/../dashboard"):
            assert client.put("/api/finealgo/provider", json={**approve, "endpoint":endpoint_value}).status_code == 422
        assert client.put("/api/finealgo/provider", json={**approve, "confirmed":False}).status_code == 422
        assert client.put("/api/finealgo/provider", json=approve).json()["preferences"]["enabled"]

        first = wait_for(client, 1, 1)
        assert first["health"]["diagnostics"]["http_status"] == 200
        bots = first["snapshot"]["bots"]
        assert len(bots) == 6 and sum(len(bot["pairs"]) for bot in bots.values()) == 33
        engine = app.state.finealgo
        client.portal.call(deliver, engine)
        first_reports = report_messages(engine.notifier.transport)
        combined = "\n".join(first_reports)
        for bot in bots.values():
            assert bot["name"] in combined
            assert all(pair["symbol"] in combined for pair in bot["pairs"])
        assert "IST" in combined and "3794.99" in combined
        assert "Member details" in combined

        clock[0] += 300
        client.portal.call(engine.wake.set)
        wait_for(client, 2, 2)
        assert sum(row["observations"] for row in client.get("/api/finealgo/analytics").json()) == 66
        history = client.get("/api/finealgo/history", params={"bot":"gold_trend","symbol":"XAUUSD"}).json()
        assert [row["passed"] for row in history["rows"]] == [1, 2]
        assert set(client.get("/api/finealgo/settings").json()["universe"]) == set(bots)
        assert {"score_down", "condition_failed", "trend_reversed"} <= {row["kind"] for row in client.get("/api/finealgo/activity").json()}
        client.portal.call(deliver, engine)
        assert len(report_messages(engine.notifier.transport)) > len(first_reports)
        assert any("Conditions declining" in message for _, message in engine.notifier.transport.sent)
        for count in (3, 4):
            previous_reports = len(report_messages(engine.notifier.transport))
            clock[0] += 300
            client.portal.call(engine.wake.set)
            page = wait_for(client, count, count)
            assert page["observations"] == 33 * count
            client.portal.call(deliver, engine)
            report_text = "\n".join(report_messages(engine.notifier.transport)[previous_reports:])
            assert "FineAlgo Market Scanner" in report_text
            if count == 3:
                restricted = page["snapshot"]["bots"]["gold_trend"]["pairs"][0]
                assert "Gold Trend · XAUUSD · Provider reports active trade" in report_text
                assert restricted["restricted"] and restricted["side"] is None and restricted["trend"] is None
                assert restricted["passed"] is None and restricted["total"] is None
                assert not {"entry", "stop_loss", "targets"} & restricted.keys()
            else:
                assert "Gold Trend · XAUUSD · Returned to LOOKING" in report_text
        history_url = "/api/finealgo/history"
        pair_params = {"bot":"gold_trend", "symbol":"XAUUSD", "window_hours":720, "limit":2}
        recent = client.get(history_url, params=pair_params).json()
        older = client.get(history_url, params=dict(pair_params, before=recent["next_before"])).json()
        all_rows = recent["rows"] + older["rows"]
        assert len(all_rows) == 4 and older["next_before"] is None
        assert [row["source_state"] for row in reversed(all_rows)] == ["LOOKING","LOOKING","RUNNING","LOOKING"]
        assert recent["preceding"]["stamp"] == older["rows"][0]["stamp"]
        assert [row["trend"] for row in reversed(all_rows)] == ["UP","DOWN",None,"UP"]
        assert [row["checks"][0]["text"] for row in reversed(all_rows)] == [
            "trend UP", "trend DOWN", "Entry and exit plan are for members", "trend UP"]
        assert [row["retrieved"] for row in reversed(all_rows)] == [NOW + delta for delta in (0,300,600,900)]
        assert all_rows[1]["side"] is None and all_rows[0]["side"] == "LONG"
        deliveries = client.get("/api/finealgo/deliveries").json()
        assert {row["scope"] for row in deliveries} == {"finealgo_report","finealgo_event"}
        assert all(row["status"] == "sent" for row in deliveries)
        delivery_count = len(deliveries)

    clock[0] += 60
    with TestClient(app) as client:
        saved = client.get("/api/finealgo/settings").json()
        assert saved["provider"]["approval_reference"] == approve["approval_reference"]
        assert saved["preferences"]["enabled"]
        assert saved["health"]["due"] > clock[0]
        assert len(requests) == 4
        clock[0] += 240
        client.portal.call(app.state.finealgo.wake.set)
        wait_for(client, 4, 5)
        assert len(client.get("/api/finealgo/deliveries").json()) == delivery_count
        assert not app.state.finealgo.notifier.transport.sent
        assert not client.post("/api/finealgo/provider/revoke").json()["live_authorized"]
        assert not client.get("/api/finealgo/settings").json()["preferences"]["enabled"]
        assert client.get("/api/finealgo/overview").json()["snapshots"] == 4


def test_history_cursor_exposes_more_than_300_observations(tmp_path):
    with database_session(tmp_path / "history.sqlite") as conn:
        engine = service(conn)
        first = public_scan(FIXTURE, NOW)
        bot = first["bots"]["gold_trend"]
        first["bots"] = {bot["id"]: bot}
        with engine.store.db:
            for index in range(302):
                delta = index * 300
                engine.store.insert(dict(first, stamp=first["stamp"] + delta * 1_000_000, retrieved=NOW + delta))
        app = FastAPI()
        app.include_router(router)
        app.state.finealgo = engine
        with TestClient(app) as client:
            url = "/api/finealgo/history"
            params = {"bot":bot["id"], "symbol":"XAUUSD"}
            latest = client.get(url, params=params).json()
            older = client.get(url, params=dict(params, before=latest["next_before"])).json()
            assert len(latest["rows"]) == 300 and len(older["rows"]) == 2
            assert latest["preceding"] == older["rows"][0]
            assert older["next_before"] is None
            assert len({row["stamp"] for row in latest["rows"] + older["rows"]}) == 302


def test_refresh_and_restart_monitoring_honor_provider_publication_time(tmp_path):
    async def scenario(conn):
        clock = [NOW]
        calls = []
        snapshot = dict(FIXTURE, next_scan_in=450)

        def reply(request):
            calls.append(clock[0])
            return httpx.Response(200, json=snapshot)

        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            engine = service(conn, client=client, now=lambda:clock[0], authorized=True)
            engine.control("start")
            await engine.poll()
            due = NOW + 450 + engine.store.preferences().safety_delay
            assert engine.status()["due"] == due
            clock[0] += 300
            assert engine.control("refresh")["due"] == due
            engine.control("stop")
            assert engine.control("start")["due"] == due
            await engine.poll()
            assert calls == [NOW]
            clock[0] = due
            await engine.poll()
            assert calls == [NOW, due]
            assert len(engine.store.events()) == 0

    with database_session(tmp_path / "publication.sqlite") as conn:
        asyncio.run(scenario(conn))
