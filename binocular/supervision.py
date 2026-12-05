"""Watch configured paper workers independently of the desktop process."""
import asyncio
from resource import RUSAGE_SELF, getrusage
import sys
from time import monotonic, process_time, time

from .bingx import INTERVALS
from .notifications import Notice


class AutomationSupervisor:
    def __init__(self, scanner, gold_workers, reset, *, clock=time):
        self.scanner = scanner
        self.gold_workers = gold_workers
        self.reset = reset
        self.clock = clock
        self.task = None
        self.failures = {}
        self.restarts = {}
        self.last_sample = monotonic(), process_time()
        self.cpu_percent = 0.

    def resources(self):
        rss = getrusage(RUSAGE_SELF).ru_maxrss
        return dict(cpu_percent=self.cpu_percent,
                    peak_rss_mib=round(rss / (1024 ** (2 if sys.platform == "darwin" else 1)), 1))

    def workers(self):
        scanner = self.scanner
        now = int(self.clock() * 1000)
        stale = any(now - watermark >= INTERVALS[interval] * 2
                    for (_, interval), watermark in scanner.watermark.items())
        yield ("binocular", scanner, scanner.load("scanner_enabled") == "true", scanner.pause,
               self.start_scanner, "Stale data" if stale else scanner.status, scanner.last_data)
        for worker in self.gold_workers:
            yield (worker.portfolio, worker, worker.enabled, worker.close, worker.start,
                   "Degraded" if worker.error else "Monitoring", worker.last_data)

    def start_scanner(self):
        scanner = self.scanner
        if scanner.task is None or scanner.task.done():
            scanner.task = asyncio.create_task(scanner.run_supervised())

    def lifecycle(self, worker, enabled, status, last_data, now):
        task = worker.task
        if task is not None and not task.done() and task.cancelling():
            return "STOPPING"
        if self.scanner.stop or self.reset.blocked or not enabled:
            return "STOPPED"
        if task is None or task.done():
            return "FAILED"
        if worker.heartbeat is None:
            return "STARTING"
        if now - worker.heartbeat > 180_000 or status in ("Degraded", "Stale data"):
            return "DEGRADED"
        if status in ("Connecting", "REST polling") or getattr(worker, "socket_lost_since", None) is not None:
            return "RECONNECTING"
        if status == "Synchronizing" or getattr(worker, "startup_pending", False) or last_data is None:
            return "WARMING_UP"
        if worker is not self.scanner and now - last_data > 2 * INTERVALS.get(
            getattr(getattr(worker, "config_class", None), "native_interval", "1m"), INTERVALS["1m"]
        ):
            return "DEGRADED"
        return "RUNNING"

    def snapshot(self):
        now = int(self.clock() * 1000)
        quiet = self.scanner.stop or self.reset.blocked
        return [
            dict(id=identifier, enabled=enabled, status=(
                "Paused" if quiet or not enabled else
                "Stopped" if worker.task is None or worker.task.done() else status),
                lifecycle=self.lifecycle(worker, enabled, status, last_data, now),
                heartbeat=worker.heartbeat, last_data=last_data,
                consecutive_failures=self.failures.get(identifier, 0),
                restarts=self.restarts.get(identifier, 0))
            for identifier, worker, enabled, _, _, status, last_data in self.workers()
        ]

    async def check(self):
        wall, cpu = monotonic(), process_time()
        last_wall, last_cpu = self.last_sample
        self.cpu_percent = round(100 * (cpu - last_cpu) / max(.001, wall - last_wall), 2)
        self.last_sample = wall, cpu
        if self.scanner.stop or self.reset.blocked:
            self.failures.clear()
            return
        now = int(self.clock())
        for identifier, worker, enabled, stop, start, status, _ in self.workers():
            if not enabled:
                self.failures.pop(identifier, None)
                continue
            task = worker.task
            stopped = task is None or task.done()
            stuck = worker.heartbeat is not None and now * 1000 - worker.heartbeat > 180_000
            recovering = stopped or stuck
            failures = self.failures[identifier] = (
                self.failures.get(identifier, 0) + 1 if recovering or status in ("Degraded", "Stale data") else 0)
            if recovering:
                await stop()
                if self.scanner.stop or self.reset.blocked:
                    return
                if not any(current is worker and intent for _, current, intent, *_ in self.workers()):
                    continue
                start()
                self.restarts[identifier] = self.restarts.get(identifier, 0) + 1
            if recovering or failures == 3:
                detail = ("Worker restarted after missed progress. Check the latest heartbeat and data."
                          if recovering else
                          "Repeated data failures. Entries requiring missing data are held. Check market coverage.")
                self.scanner.notice(Notice.SERVICE, detail, f"supervisor:{identifier}:{now // 900}",
                                    critical=True, scope=identifier)

    async def run(self):
        while True:
            await asyncio.sleep(30)
            await self.check()

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
