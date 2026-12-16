"""Process-local counters and timings for the knowledge request paths."""

from contextlib import contextmanager
from threading import Lock
from time import perf_counter


class Metrics:
    def __init__(self):
        self._lock = Lock()
        self._timings = {key: {"count": 0, "total_ms": 0.0, "last_ms": None} for key in (
            "package_scan", "index_build", "exact_lookup", "fts_query", "dependency_expansion",
            "activation_plan", "context_assembly",
        )}
        self._counts = dict.fromkeys((
            "estimated_tokens", "actual_tokens", "dynamic_activations", "missing_dependencies", "conflicts",
        ), 0)

    @contextmanager
    def measure(self, key):
        started = perf_counter()
        try:
            yield
        finally:
            elapsed = (perf_counter() - started) * 1000
            with self._lock:
                metric = self._timings[key]
                metric["count"] += 1
                metric["total_ms"] += elapsed
                metric["last_ms"] = elapsed

    def count(self, key, amount=1):
        with self._lock:
            self._counts[key] += amount

    def snapshot(self):
        with self._lock:
            return {"timings": {key: dict(value) for key, value in self._timings.items()},
                    "counters": dict(self._counts), "vector_retrieval": "not_configured", "cache_hit_rate": None}
