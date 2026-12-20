"""Single-process counters. Only completed valid checks and service failures count."""
from collections import Counter, deque
from datetime import datetime, timezone
import logging
from threading import Lock
from time import monotonic

LOG = logging.getLogger("claimcheck.operations")


class CheckMonitor:
    def __init__(self):
        self.lock = Lock()
        self.window = deque()
        self.month = None
        self.totals = Counter()
        self.alert = False
        self.started = datetime.now(timezone.utc).isoformat()

    def _update(self, status=None):
        now = monotonic()
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        if self.month != month:
            self.month = month
            self.totals.clear()
        while self.window and self.window[0][0] <= now - 300:
            self.window.popleft()
        if status is not None and (status == 200 or status >= 500):
            self.window.append((now, status != 200))
            self.totals[status] += 1
        count = len(self.window)
        failed = sum(entry[1] for entry in self.window)
        active = count >= 100 and 100 * failed > count
        if active != self.alert:
            LOG.warning("check_failure_alert active=%s failures=%d valid=%d", active, failed, count)
        self.alert = active
        total = self.totals.total()
        return dict(started=self.started, month=self.month, valid=total, completed=self.totals[200],
                    timeouts=self.totals[504], failures=total-self.totals[200],
                    availability=self.totals[200]/total if total else None,
                    window_valid=count, window_failures=failed, alert=active)

    def record(self, status):
        with self.lock:
            self._update(status)

    def snapshot(self):
        with self.lock:
            return self._update()
