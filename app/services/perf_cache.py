"""MARSOUD-REALTIME-SPEED-01 (Abdelhamid 2026-12-18) — tiny in-process
TTL cache for short-lived, company-scoped aggregates (contracts board,
reports forecast/aging, legal settings, rate-limit config).

Deliberately NOT a general cache: values must be safe to serve stale
for their TTL, keys must carry the company id, and writers invalidate
by prefix. Per-process only — with several gunicorn workers each keeps
its own copy, which is fine for a 30–300s staleness budget.
"""
import threading
import time

_LOCK = threading.Lock()
_STORE = {}  # key -> (expires_at_monotonic, value)


def get(key):
    now = time.monotonic()
    with _LOCK:
        row = _STORE.get(key)
        if row is None:
            return None
        if row[0] <= now:
            _STORE.pop(key, None)
            return None
        return row[1]


def set(key, value, ttl_seconds):
    with _LOCK:
        # Bound growth: aggregates are few; a runaway key space must
        # not leak memory on a long-lived worker.
        if len(_STORE) > 4096:
            _STORE.clear()
        _STORE[key] = (time.monotonic() + max(1, ttl_seconds), value)
    return value


def get_or_set(key, ttl_seconds, factory):
    value = get(key)
    if value is not None:
        return value
    return set(key, factory(), ttl_seconds)


def invalidate(prefix):
    with _LOCK:
        for key in [k for k in _STORE if k.startswith(prefix)]:
            _STORE.pop(key, None)


def clear():
    with _LOCK:
        _STORE.clear()
