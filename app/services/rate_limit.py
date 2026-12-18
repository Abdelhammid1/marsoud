"""MARSOUD-API-RATE-LIMIT (Abdelhamid 2026-07-22).

Per-ApiToken sliding-window (60s bucket) rate limiter.

Design (locked in with Ibrahim):
  · In-memory dict + threading.Lock per process — sub-2ms per check.
  · SQLite write-through to `api_token_windows` so:
      · counters survive gunicorn worker restarts + fresh boots
      · counters stay approximately consistent across ~2-3 workers
        (each worker keeps its own memory copy but writes through
        to the same DB; when memory disagrees with DB after a
        restart, DB wins on the next request).
  · Per-token limit configurable via platform_settings key
    `api_rate_limit_per_minute` (default 100). Applied to every
    `/api/v1/*` endpoint via the blueprint's before_request.

Not for the UI. The UI has session cookies + real users and
should be limited (if at all) with a different scheme.
"""
import threading
from datetime import datetime, timedelta
from app import db


DEFAULT_LIMIT_PER_MINUTE = 100
_WINDOW_SECONDS = 60

# {token_id: {"start": datetime, "count": int, "lock": threading.Lock}}
_MEM = {}
# Guard for _MEM itself (add/remove entries). Per-token locks come from
# inside the entries once created.
_MEM_LOCK = threading.Lock()


def _limit_per_minute():
    """MARSOUD-REALTIME-SPEED-01 — platform_settings value cached 60s
    (was a DB read on every API request). A superadmin retune takes
    effect within a minute, or immediately where the settings screen
    calls invalidate_limit_cache()."""
    from app.services import perf_cache
    cached = perf_cache.get("api_rate_limit_per_minute")
    if cached is not None:
        return cached
    from app.services.subscription import _get_setting_raw
    raw = _get_setting_raw("api_rate_limit_per_minute")
    limit = DEFAULT_LIMIT_PER_MINUTE
    if raw and raw.strip().isdigit():
        n = int(raw)
        if 1 <= n <= 100_000:
            limit = n
    return perf_cache.set("api_rate_limit_per_minute", limit, 60)


def invalidate_limit_cache():
    from app.services import perf_cache
    perf_cache.invalidate("api_rate_limit_per_minute")


def _bucket_start_utc(now=None):
    """Floor `now` to the current 60-second bucket boundary so all
    requests within the same minute share one row."""
    now = now or datetime.utcnow()
    return now.replace(second=0, microsecond=0)


def check_and_increment(token_id):
    """Called on every /api/v1/* request AFTER auth resolves the
    token. Returns (ok, retry_after_seconds).
      · ok=True + retry=None → request allowed.
      · ok=False + retry=N → refuse this request; try again in N seconds.

    Behaviour under concurrent requests: `threading.Lock` per-token
    serialises the compare-and-increment so we never overshoot
    within a single process. Across processes, worst case is
    (workers × limit) per minute — which is why the DB write-through
    exists: on the next window a new process starts by reading the
    DB value and reconciling.
    """
    now = datetime.utcnow()
    bucket = _bucket_start_utc(now)
    limit = _limit_per_minute()

    with _MEM_LOCK:
        entry = _MEM.get(token_id)
        if entry is None:
            entry = {"start": bucket, "count": 0,
                     "lock": threading.Lock()}
            _MEM[token_id] = entry

    with entry["lock"]:
        # Reset if the bucket rolled over since we last saw this token.
        # Seed from DB once per bucket (another worker may have
        # counted here); the old code re-read when count==0, i.e. a
        # second read on the first request of every minute.
        if entry["start"] != bucket or not entry.get("seeded"):
            entry["start"] = bucket
            entry["count"] = _read_count_from_db(token_id, bucket)
            entry["seeded"] = True

        if entry["count"] >= limit:
            # Refuse. Compute how long until the next bucket opens.
            retry = _WINDOW_SECONDS - int((now - bucket).total_seconds())
            return False, max(1, retry)

        entry["count"] += 1
        # MARSOUD-REALTIME-SPEED-01 — write-through throttled: persist
        # every 10th hit and the hit that reaches the limit, instead
        # of a DB write transaction on every request. Memory stays
        # authoritative for this worker; cross-worker/restart counts
        # are approximate within <10, which the limiter already was.
        if entry["count"] % 10 != 0 and entry["count"] < limit:
            return True, None
        try:
            _upsert_count(token_id, bucket, entry["count"])
        except Exception:
            # Never take the app down over a rate-limit persistence
            # miss — logged for forensics, allow the request.
            from flask import current_app
            try:
                current_app.logger.exception(
                    "rate_limit write-through failed for token %s",
                    token_id)
            except Exception:
                pass
        return True, None


def _read_count_from_db(token_id, bucket):
    # MARSOUD-MOBILE-LOGIN-500-01 (2026-12-18) — fail open: a
    # missing/broken windows table must never 500 every API call
    # (production lacked the table; the read aborted the session
    # transaction and poisoned the whole request). Memory stays
    # authoritative for this worker; migration p146 creates the
    # table where absent.
    from sqlalchemy import text
    try:
        row = db.session.execute(text(
            "SELECT count FROM api_token_windows "
            "WHERE token_id = :t AND window_start_utc = :w"),
            {"t": token_id, "w": bucket}).first()
        return int(row[0]) if row else 0
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        from flask import current_app
        try:
            current_app.logger.exception(
                "rate_limit read failed for token %s; failing open",
                token_id)
        except Exception:
            pass
        return 0


def _upsert_count(token_id, bucket, count):
    from sqlalchemy import text
    with db.engine.begin() as conn:
        r = conn.execute(text(
            "UPDATE api_token_windows SET count = :c "
            "WHERE token_id = :t AND window_start_utc = :w"),
            {"c": count, "t": token_id, "w": bucket})
        if r.rowcount == 0:
            conn.execute(text(
                "INSERT INTO api_token_windows "
                "(token_id, window_start_utc, count) "
                "VALUES (:t, :w, :c)"),
                {"t": token_id, "w": bucket, "c": count})


def reset_memory():
    """Test-only — nuke the in-memory dict so audits can start clean
    between checks. Not for production callers."""
    with _MEM_LOCK:
        _MEM.clear()
    invalidate_limit_cache()
