"""Bounded transcript cache shared by sidebar observations."""
import threading
import time
import copy
from collections import OrderedDict, deque

class SidebarCache:
    """Bounded read snapshots; slow provider refreshes never hold up warm pages.

    Mutable assignments are still read directly from the UI bus on every request.
    Refreshes use one daemon worker per workspace and publish on its existing stream.
    Explicit IDs bypass this cache for operations requiring a fresh observation.
    """
    def __init__(self, service):
        self.service = service
        self.lock = threading.RLock()
        self.values = OrderedDict()
        self.pending = set()
        self.errors = set()
        self.queue = deque()
        self.worker = None

    def get(self, key, produce, ttl, signature=None):
        with self.lock:
            cached = self.values.get(key)
            if cached is not None:
                self.values.move_to_end(key)
                if (time.monotonic() - cached[0] >= ttl or signature != cached[1]) and key not in self.pending:
                    self.pending.add(key)
                    self.queue.append((key, produce, signature))
                    if self.worker is None or not self.worker.is_alive():
                        self.worker = threading.Thread(target=self._refresh, name="sidebar-refresh", daemon=True)
                        self.worker.start()
                return copy.deepcopy(cached[2])
        value = produce()
        with self.lock:
            self._store(key, signature, value)
        return copy.deepcopy(value)

    def has_all(self, keys):
        with self.lock:
            return all(key in self.values for key in keys)

    def failed(self, key):
        with self.lock:
            return key in self.errors

    def _store(self, key, signature, value):
        self.errors.discard(key)
        self.values[key] = (time.monotonic(), signature, value)
        self.values.move_to_end(key)
        while len(self.values) > 512:
            dropped, _ = self.values.popitem(last=False)
            self.errors.discard(dropped)

    def _refresh(self):
        while True:
            with self.lock:
                if not self.queue or self.service.closed.is_set():
                    self.worker = None
                    self.pending.clear()
                    self.queue.clear()
                    return
                key, produce, signature = self.queue.popleft()
            try:
                value = produce()
                with self.lock:
                    old = self.values.get(key)
                    changed = old is None or old[2] != value
                    self._store(key, signature, value)
                if changed:
                    self.service.bus.emit("sidebar.refreshed", {"kind": key[0], "id": key[1]})
            except Exception:
                # Keep the last observed data when a provider is temporarily unavailable.
                with self.lock:
                    self.errors.add(key)
            finally:
                with self.lock:
                    self.pending.discard(key)

    def freshness(self, key):
        with self.lock:
            cached = self.values.get(key)
            return {"ageMs": round((time.monotonic() - cached[0]) * 1000) if cached else None,
                    "refreshing": bool(self.pending), "failedRefreshes": len(self.errors)}

