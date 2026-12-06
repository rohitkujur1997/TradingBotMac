"""Independent FineAlgo polling and notification orchestration."""
import asyncio
from contextlib import suppress
from email.utils import parsedate_to_datetime
import logging
import json
import sqlite3
from time import time

import httpx

from .domain import DEFAULT_ENDPOINT, EVENT_SETTINGS, ProviderConfiguration, public_scan, score
from .reports import LABELS, alert, h, ist, report, split_report
from .store import Store

URL = DEFAULT_ENDPOINT
MAX_BODY = 512_000
MIN_REQUEST_INTERVAL = 300
POLICY_REASON = "Automated access is not recorded as permitted. Confirm FineAlgo’s permission for this public endpoint in Provider setup."
LOG = logging.getLogger(__name__)


class ProviderError(ValueError):
    def __init__(self, message, retry=0, blocked=False, code="provider_unavailable"):
        super().__init__(message)
        self.retry = retry
        self.blocked = blocked
        self.code = code


async def fetch_public(client, now, on_response=None, *, endpoint=DEFAULT_ENDPOINT):
    try:
        async with client.stream("GET", endpoint, headers={"Accept": "application/json"}, follow_redirects=False) as response:
            content_type = response.headers.get("content-type")
            if on_response is not None:
                on_response(response.status_code, content_type[:160] if content_type else None)
            if response.status_code == 429 or (response.status_code == 503 and "Retry-After" in response.headers):
                hint = response.headers.get("Retry-After", "0")
                try:
                    retry = int(hint) if hint.isascii() and hint.isdigit() and len(hint) <= 12 else (
                        int(parsedate_to_datetime(hint).timestamp()) - now)
                except (ValueError, TypeError, OverflowError):
                    retry = 0
                raise ProviderError("FineAlgo asked the app to retry later.", retry, code="provider_rate_limited")
            if response.status_code in (401, 403, 451) or response.is_redirect:
                raise ProviderError(f"FineAlgo denied access (HTTP {response.status_code}). Automatic requests stopped.",
                                    blocked=True, code="provider_access_denied")
            if response.status_code != 200:
                raise ProviderError(f"FineAlgo returned HTTP {response.status_code}.")
            if not content_type or "application/json" not in content_type.lower():
                raise ProviderError("FineAlgo did not return a JSON snapshot.", code="invalid_response")
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16_384):
                body.extend(chunk)
                if len(body) > MAX_BODY:
                    raise ProviderError("FineAlgo response exceeds the snapshot size limit.", code="invalid_response")
        return body
    except httpx.HTTPError as error:
        raise ProviderError(f"FineAlgo transport failed ({type(error).__name__}).") from None
    finally:
        client.cookies.clear()


class FineAlgo:
    def __init__(self, db, client, notifier, *, clock=time):
        self.store = Store(db)
        self.client = client
        self.notifier = notifier
        self.clock = clock
        self.task = None
        self.wake = asyncio.Event()
        self.poll_lock = asyncio.Lock()
        self.storage_error = False
        self.generation = 0

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run())

    async def close(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
            self.task = None

    @property
    def authorized(self):
        return self.store.provider().approved

    def settings(self):
        provider = self.store.provider()
        return dict(preferences=self.store.preferences().model_dump(), universe=self.store.universe(),
                    live_authorized=provider.approved, muted_until=self.store.read("muted_until", 0),
                    provider=provider.model_dump(), health=self.status())

    def configure_provider(self, approval=None):
        with self.store.db:
            previous = self.store.provider()
            if approval is None:
                provider = ProviderConfiguration(endpoint=previous.endpoint, fallback_interval=previous.fallback_interval)
            else:
                new_approval = (previous.endpoint, previous.approval_reference) != (approval.endpoint, approval.approval_reference)
                provider = ProviderConfiguration(
                    endpoint=approval.endpoint, fallback_interval=approval.fallback_interval,
                    approval_reference=approval.approval_reference,
                    recorded_at=int(self.clock()) if new_approval else previous.recorded_at,
                )
            prefs = self.store.preferences()
            enabled = bool(approval and approval.enable_monitoring)
            if provider != previous:
                self.store.write("provider_configuration", provider.model_dump())
                state = self.store.read("provider", {})
                if (provider.endpoint, provider.approval_reference) != (previous.endpoint, previous.approval_reference):
                    # Revocation never clears a denial or a server retry deadline.
                    rejected = state.get("rejected_approval")
                    renewed = provider.approved and [provider.endpoint, provider.approval_reference] != rejected
                    if renewed:
                        state = {key: state[key] for key in ("retry_until", "request_started", "last_success", "last_scan") if key in state}
                        state["due"] = self.earliest_request(state)
                        self.store.write("provider", state)
                if provider.endpoint != previous.endpoint:
                    self.cancel("finealgo_report")
                    self.cancel("finealgo_event")
            if enabled != prefs.enabled:
                self.store.write("preferences", prefs.model_copy(update={"enabled": enabled}).model_dump())
                if enabled:
                    self.schedule_start()
            if not enabled:
                self.cancel("finealgo_report")
                self.cancel("finealgo_event")
        if provider != previous or enabled != prefs.enabled:
            self.generation += 1
            self.wake.set()
        return self.settings()

    def schedule_start(self):
        state = self.store.read("provider", {})
        due = self.scheduled_request(state)
        self.store.write("provider", dict(state, due=due))

    def configure(self, preferences):
        with self.store.db:
            previous = self.store.preferences()
            self.store.write("preferences", preferences.model_dump())
            if not preferences.enabled or not preferences.reports:
                self.cancel("finealgo_report")
            if not preferences.enabled or not preferences.events:
                self.cancel("finealgo_event")
            if self.authorized and preferences.enabled and not previous.enabled:
                self.schedule_start()
        if previous.enabled != preferences.enabled:
            self.generation += 1
        self.wake.set()
        return self.settings()

    @staticmethod
    def earliest_request(state):
        started = state.get("request_started")
        return max(state.get("retry_until", 0), started + MIN_REQUEST_INTERVAL if started is not None else 0)

    def scheduled_request(self, state):
        return max(self.earliest_request(state), state.get("due", 0))

    def control(self, action):
        if action in {"start", "refresh"} and not self.authorized:
            raise ProviderError(POLICY_REASON, blocked=True, code="provider_policy")
        if action == "start" and self.store.read("provider", {}).get("blocked"):
            raise ProviderError("FineAlgo rejected the last request. Record renewed provider approval before restarting.",
                                blocked=True, code="provider_access_denied")
        if action in {"start", "stop"}:
            self.configure(self.store.preferences().model_copy(update={"enabled": action == "start"}))
        elif action == "refresh":
            state = self.store.read("provider", {})
            if not self.store.preferences().enabled:
                raise ProviderError("Start monitoring before requesting a refresh.", code="monitoring_disabled")
            if state.get("blocked"):
                raise ProviderError(state["reason"], blocked=True, code="provider_access_denied")
            if self.poll_lock.locked():
                return self.status()
            due = self.scheduled_request(state)
            with self.store.db:
                self.store.write("provider", dict(state, due=due))
            self.wake.set()
        return self.status()

    def status(self):
        state = self.store.read("provider", {})
        prefs = self.store.preferences()
        provider = self.store.provider()
        worker = self.task is not None and not self.task.done()
        fetching = self.poll_lock.locked()
        result = dict(state, enabled=prefs.enabled, authorized=self.authorized,
                      muted_until=self.store.read("muted_until", 0), fetching=fetching, worker_running=worker)
        if not self.authorized:
            result.update(code="provider_policy", reason=POLICY_REASON)
        elif self.storage_error:
            result.update(code="database_error", reason="FineAlgo could not write to the local database. The worker will retry.")
        elif not prefs.enabled and not state.get("blocked"):
            result.update(code="monitoring_disabled", reason="External monitoring is disabled in FineAlgo notification settings.")
        request = self.store.read("last_http_request")
        last_requested = request["started"] if request else state.get("request_started")
        if not worker:
            worker_state = "stopped"
        elif fetching:
            worker_state = "requesting"
        elif not self.authorized or state.get("blocked"):
            worker_state = "waiting_for_authorization"
        elif not prefs.enabled:
            worker_state = "disabled"
        elif state.get("status") == "unavailable" or self.storage_error:
            worker_state = "retrying"
        else:
            worker_state = "waiting_for_scan"
        result["diagnostics"] = dict(
            request_url=provider.endpoint, request_method="GET", last_requested=last_requested,
            http_status=request["status"] if request else None,
            content_type=request["content_type"] if request else None,
            permission_setting="Saved provider approval", permission_configured=provider.approved,
            approval_recorded_at=provider.recorded_at, fallback_interval=provider.fallback_interval,
            response_url=request.get("endpoint") if request else None,
            monitoring_enabled=prefs.enabled, reports_enabled=prefs.reports, report_frequency=prefs.frequency,
            worker_state=worker_state, reason=result.get("reason"),
        )
        return result

    def record_http_response(self, started, endpoint, status, content_type):
        with self.store.db:
            self.store.write("last_http_request", dict(started=started, endpoint=endpoint, status=status, content_type=content_type))

    def telegram_status(self):
        prefs = self.notifier.preferences
        sent = self.store.db.execute(
            """SELECT updated FROM notification_outbox WHERE scope IN ('finealgo_report','finealgo_event','finealgo_test')
               AND chat_id=? AND status='sent' ORDER BY updated DESC LIMIT 1""", (prefs.chat_id,)
        ).fetchone()
        last = self.store.db.execute(
            """SELECT status,error FROM notification_outbox WHERE scope IN ('finealgo_report','finealgo_event','finealgo_test')
               AND chat_id=? ORDER BY created DESC,rowid DESC LIMIT 1""", (prefs.chat_id,)
        ).fetchone()
        if not prefs.chat_id or int(prefs.chat_id) <= 0:
            status = "private_chat_required"
        elif not (self.notifier.token_saved or self.notifier.token):
            status = "token_missing"
        elif not prefs.enabled:
            status = "disabled"
        else:
            status = last[0] if last else "ready"
        return dict(status=status, error=last[1] if last else None, last_sent=sent[0] if sent else None)

    def delivery_allowed(self, scope, now):
        prefs = self.store.preferences()
        return prefs.enabled and now >= self.store.read("muted_until", 0) and (
            prefs.reports if scope == "finealgo_report" else prefs.events)

    def cancel(self, scope):
        self.store.db.execute(
            "UPDATE notification_outbox SET status='cancelled',updated=? WHERE scope=? AND status='pending'",
            (int(self.clock()), scope))

    def enqueue(self, scope, identifier, texts, now):
        if not self.delivery_allowed(scope, now):
            return False
        return self.notifier.route_finealgo(scope, identifier, texts, now)

    def public_report(self, scan, events, prefs, now, predicate=None):
        provider = self.store.read("provider", {})
        return report(scan, events, prefs, now=now, predicate=predicate,
                      forecast=provider.get("next_scan") if provider.get("status") == "online" else None)

    def matching_events(self, events, prefs):
        return [event for event in events if not event.get("bot") or prefs.includes(
            event["bot"], event.get("symbol", ""),
            *(score(event.get(key)) or 0 for key in ("before", "current") if isinstance(event.get(key), dict)))]

    def notify_events(self, events, prefs, now):
        grouped = {}
        for event in self.matching_events(events, prefs):
            setting = EVENT_SETTINGS.get(event["kind"])
            if not setting or not getattr(prefs, setting):
                continue
            key = f"cooldown:{event['kind']}:{event.get('bot', '')}:{event.get('symbol', '')}"
            if now - self.store.read(key, -100_000) >= prefs.cooldown * 60:
                grouped.setdefault((event.get("bot"), event.get("symbol")), []).append((key, event))
        for entries in grouped.values():
            selected = [item for _, item in entries]
            representative = selected[0]
            stamp = representative.get("stamp")
            if self.enqueue("finealgo_event", f"event:{representative['id']}",
                            alert(selected, stamp / 1e6 if stamp else now), now):
                for key, _ in entries:
                    self.store.write(key, now)

    def failure(self, error, now):
        prefs = self.store.preferences()
        previous = self.store.read("provider", {})
        failures = previous.get("failures", 0) + 1
        retry_until = max(previous.get("retry_until", 0), now + error.retry if error.retry else 0)
        state = dict(previous, status="unavailable", reason=str(error), code=error.code, failures=failures,
                     last_attempt=now, blocked=error.blocked, retry_until=retry_until,
                     due=max(self.earliest_request(previous), retry_until, now + min(3600, 60 * 2 ** min(failures - 1, 6))))
        if error.blocked:
            provider = self.store.provider()
            state["rejected_approval"] = [provider.endpoint, provider.approval_reference]
        self.store.write("provider", state)
        if previous.get("status") != "unavailable":
            event = self.store.record_event(dict(kind="api_unavailable", reason=str(error)), None, now)
            self.notify_events([event], prefs, now)

    def ingest(self, scan, *, live=False):
        scan = dict(scan, source="poll" if live else "import")
        now = scan["retrieved"]
        prefs = self.store.preferences()
        with self.store.db:
            latest = self.store.read("last_valid")
            events = self.store.insert(scan)
            if not live:
                return dict(inserted=events is not None, stamp=scan["stamp"])
            if now - scan["stamp"] / 1e6 > max(3 * scan["interval"], 900):
                self.failure(ProviderError("FineAlgo has stopped publishing fresh scans."), now)
                return
            if not scan["online"]:
                self.failure(ProviderError("FineAlgo reports that its engine is offline."), now)
                if events is not None and (latest is None or scan["stamp"] >= latest):
                    self.queue_scan_report(scan, events, prefs, now)
                return
            previous = self.store.read("provider", {})
            started = previous.get("request_started", now)
            due = max(started + MIN_REQUEST_INTERVAL, now + scan["countdown"] + prefs.safety_delay)
            self.store.write("provider", dict(status="online", reason=None, last_attempt=now,
                                              next_scan=scan["next_scan"], interval=scan["interval"], due=due, failures=0, last_success=now, last_scan=scan["stamp"],
                                              request_started=started))
            if previous.get("status") == "unavailable":
                recovered = self.store.record_event(dict(kind="api_recovered"), None, now)
                self.notify_events([recovered], prefs, now)
            if events is None or (latest is not None and scan["stamp"] < latest):
                return
            self.notify_events(events, prefs, now)
            self.queue_scan_report(scan, events, prefs, now)

    def queue_scan_report(self, scan, events, prefs, now):
        stamp = scan["stamp"]
        last_report = self.store.read("report_stamp")
        interval = prefs.frequency * 60 * 1_000_000
        if last_report is not None and (stamp <= last_report or
                (prefs.frequency > 5 and stamp // interval == last_report // interval)):
            return
        relevant = self.matching_events(events, prefs)
        if prefs.changes_only and not relevant:
            return
        if self.enqueue("finealgo_report", f"report:{stamp}", self.public_report(scan, relevant, prefs, now), now):
            self.store.write("report_stamp", stamp)

    async def poll(self):
        provider = self.store.provider()
        now = int(self.clock())
        state = self.store.read("provider", {})
        if (not provider.approved or self.poll_lock.locked() or not self.store.preferences().enabled
                or state.get("blocked") or now < self.scheduled_request(state)):
            return
        async with self.poll_lock:
            generation = self.generation
            with self.store.db:
                self.store.write("last_http_request", dict(started=now, endpoint=provider.endpoint, status=None, content_type=None))
                self.store.write("provider", dict(state, request_started=now, last_attempt=now,
                                                  due=max(state.get("due", 0), now + MIN_REQUEST_INTERVAL)))
            try:
                def record_response(status, content_type):
                    self.record_http_response(now, provider.endpoint, status, content_type)

                body = await asyncio.wait_for(fetch_public(self.client, now, record_response, endpoint=provider.endpoint), timeout=20)
                if generation != self.generation:
                    return
                self.ingest(public_scan(json.loads(body), int(self.clock()), fallback_interval=provider.fallback_interval), live=True)
                self.storage_error = False
            except (ProviderError, ValueError, TypeError, RecursionError, TimeoutError) as error:
                if generation != self.generation:
                    if isinstance(error, ProviderError) and error.retry > 0:
                        with self.store.db:
                            state = self.store.read("provider", {})
                            retry_until = max(state.get("retry_until", 0), int(self.clock()) + error.retry)
                            self.store.write("provider", dict(state, retry_until=retry_until))
                    return
                if isinstance(error, TimeoutError):
                    error = ProviderError("FineAlgo request exceeded the total time limit.")
                elif not isinstance(error, ProviderError):
                    error = ProviderError("FineAlgo returned an invalid or non-public snapshot.", code="invalid_response")
                with self.store.db:
                    self.failure(error, int(self.clock()))
                self.storage_error = False

    async def run(self):
        # Honor the saved publication schedule and server retry deadlines across restarts.
        while True:
            self.wake.clear()
            delay = 15
            try:
                state = self.store.read("provider", {})
                if self.authorized and self.store.preferences().enabled and not state.get("blocked"):
                    wait = self.scheduled_request(state) - int(self.clock())
                    if wait <= 0:
                        await self.poll()
                        continue
                    delay = min(delay, wait)
            except sqlite3.Error:
                self.storage_error = True
                LOG.warning("FineAlgo history store temporarily unavailable")
            with suppress(TimeoutError):
                await asyncio.wait_for(self.wake.wait(), delay)

    def command(self, command, now):
        commands = {"/finealgo", "/bots", "/gold", "/btc", "/crypto", "/running", "/changes", "/health", "/mute", "/unmute"}
        if command not in commands:
            return None
        prefs = self.store.preferences()
        if command == "/mute":
            self.store.write("muted_until", now + 3600)
            self.cancel("finealgo_report")
            self.cancel("finealgo_event")
            return ["FineAlgo notifications muted for one hour."]
        if command == "/unmute":
            self.store.write("muted_until", 0)
            return ["FineAlgo notifications resumed."]
        if command == "/health":
            state = self.status()
            status = ("Provider authorization required" if not state["authorized"] else
                      "Monitoring disabled" if not state["enabled"] else state.get("status", "Waiting for first scan"))
            return [f"<b>FineAlgo monitoring</b>\n{h(status)}\n{h(state.get('reason') or '')}"]
        scan = self.store.snapshot()
        if not scan:
            return ["No FineAlgo scans have been recorded."]
        events = self.matching_events(self.store.events(scan=scan["stamp"]), prefs)
        if command == "/bots":
            lines = [f"{h(bot['name'], 60)} · {h(bot['timeframe'], 24)} · "
                     f"{'PAUSED' if bot['paused'] else 'SCANNING'} · {len(bot['pairs'])} setups"
                     for bot in scan["bots"].values() if prefs.includes(bot["id"])]
            return split_report("<b>FineAlgo bots</b>", [("<b>Status</b>", lines)])
        if command == "/changes":
            lines = [f"{LABELS.get(event['kind'], event['kind'])} · {h(event.get('name'), 60)} {h(event.get('symbol'), 45)}"
                     for event in events[:80]]
            return split_report("<b>FineAlgo changes</b>", [("<b>Latest scan</b>", lines or ["No changes."])])
        predicates = {
            "/gold": lambda bot, pair: bot["id"] == "gold_trend" or pair["symbol"].startswith("XAU"),
            "/btc": lambda bot, pair: pair["symbol"].startswith("BTC"),
            "/crypto": lambda bot, pair: pair["symbol"].endswith(("USDT", "USDC")),
            "/running": lambda bot, pair: pair["state"] == "RUNNING",
        }
        mode = prefs.model_copy(update={"changes_only": False, "compact": command != "/finealgo" or prefs.compact})
        return self.public_report(scan, events, mode, now, predicates.get(command))
