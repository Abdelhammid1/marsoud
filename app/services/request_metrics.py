"""MARSOUD-PERF-P95-01 (Abdelhamid 2026-12-19) — response-time
measurement. Batch 4 of the 31-point performance checklist
(point 30: measure P95/P99 on real users, not just the average).

Design constraints:
- No measurable request slowdown: ``after_request`` only appends a
  tuple to an in-memory buffer. A throttled bulk INSERT (every 50
  samples or 30s, whichever first, one thread at a time via a
  non-blocking lock) writes them through a raw engine connection,
  never the request session.
- No sensitive data: the GENERALISED Flask rule
  (``/invoices/<int:invoice_id>``), method, status, duration and
  optional company id. No concrete path/IDs, query string, user,
  IP or headers.
- Bounded: retention ``request_metrics_retention_days`` platform
  setting (default 14), pruned from the cron tick and opportunistically
  at flush. Superadmin can disable collection entirely
  (``request_metrics_enabled`` platform setting, cached 30s).
- Static files are skipped (nginx serves them; Flask timing would
  be noise), as are unmatched 404s with no rule.
"""
import logging
import threading
import time
from datetime import datetime, timedelta

from app import db
from app.models.perf_ops import RequestMetric

logger = logging.getLogger("ledgeros.request_metrics")

FLUSH_EVERY_SAMPLES = 50
FLUSH_EVERY_SECONDS = 30
DEFAULT_RETENTION_DAYS = 14
MAX_ROWS_PER_REPORT = 200_000

_buffer = []
_buffer_lock = threading.Lock()
_flush_lock = threading.Lock()
_last_flush = [time.monotonic()]
_setting_cache = {"at": 0.0, "enabled": True, "retention": DEFAULT_RETENTION_DAYS}


def _settings():
    now = time.monotonic()
    if now - _setting_cache["at"] < 30:
        return _setting_cache["enabled"], _setting_cache["retention"]
    enabled, retention = True, DEFAULT_RETENTION_DAYS
    try:
        from app.models import PlatformSetting
        rows = {r.key: r.value for r in PlatformSetting.query.filter(
            PlatformSetting.key.in_([
                "request_metrics_enabled",
                "request_metrics_retention_days"])).all()}
        if "request_metrics_enabled" in rows:
            enabled = str(rows["request_metrics_enabled"]).lower() \
                not in ("0", "false", "no", "off")
        if rows.get("request_metrics_retention_days"):
            retention = max(1, int(rows["request_metrics_retention_days"]))
    except Exception:
        logger.exception("request metrics settings lookup failed")
        try:
            db.session.rollback()
        except Exception:
            pass
    _setting_cache.update(at=now, enabled=enabled, retention=retention)
    return enabled, retention


def invalidate_settings_cache():
    _setting_cache["at"] = 0.0


def record(route, method, status_code, duration_ms, company_id=None):
    """Buffer one sample; flush throttled. Never raises, never
    touches the request session."""
    try:
        enabled, _retention = _settings()
        if not enabled or not route:
            return
        with _buffer_lock:
            _buffer.append({
                "created_at": datetime.utcnow(),
                "method": (method or "")[:10],
                "route": route[:200],
                "status_code": int(status_code),
                "duration_ms": float(duration_ms),
                "company_id": company_id,
            })
            due = (len(_buffer) >= FLUSH_EVERY_SAMPLES or
                   time.monotonic() - _last_flush[0]
                   >= FLUSH_EVERY_SECONDS)
        if due:
            flush()
    except Exception:
        logger.exception("request metric record failed")


def flush():
    """Bulk-insert buffered samples. One flusher at a time; a
    concurrent caller simply leaves its samples for the next flush."""
    if not _flush_lock.acquire(blocking=False):
        return 0
    try:
        with _buffer_lock:
            rows, _buffer[:] = list(_buffer), []
        _last_flush[0] = time.monotonic()
        if not rows:
            return 0
        with db.engine.begin() as conn:
            conn.execute(RequestMetric.__table__.insert(), rows)
        return len(rows)
    except Exception:
        logger.exception("request metrics flush failed")
        return 0
    finally:
        _flush_lock.release()


def prune_metrics():
    """Delete samples past retention. Called from cron tick."""
    try:
        flush()
        _enabled, retention = _settings()
        cutoff = datetime.utcnow() - timedelta(days=retention)
        table = RequestMetric.__table__
        with db.engine.begin() as conn:
            out = conn.execute(table.delete().where(
                table.c.created_at < cutoff))
        return out.rowcount or 0
    except Exception:
        logger.exception("request metrics prune failed")
        return 0


def percentile(sorted_values, pct):
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    low = int(rank)
    high = min(low + 1, len(sorted_values) - 1)
    frac = rank - low
    return sorted_values[low] * (1 - frac) + sorted_values[high] * frac


def report(hours=24):
    """P50/P95/P99 overall + slowest routes for the period.
    Durations are pulled (capped, newest first) and percentiled in
    Python — identical on SQLite/PostgreSQL, no vendor functions."""
    flush()
    since = datetime.utcnow() - timedelta(hours=hours)
    rows = (db.session.query(
        RequestMetric.route, RequestMetric.method,
        RequestMetric.status_code, RequestMetric.duration_ms)
        .filter(RequestMetric.created_at >= since)
        .order_by(RequestMetric.id.desc())
        .limit(MAX_ROWS_PER_REPORT).all())
    all_durations = sorted(r[3] for r in rows)
    by_route = {}
    for route, method, status, duration in rows:
        bucket = by_route.setdefault((method, route), {
            "method": method, "route": route, "durations": [],
            "errors": 0})
        bucket["durations"].append(duration)
        if status >= 500:
            bucket["errors"] += 1
    routes = []
    for bucket in by_route.values():
        durations = sorted(bucket["durations"])
        routes.append({
            "method": bucket["method"], "route": bucket["route"],
            "count": len(durations),
            "p50": percentile(durations, 50),
            "p95": percentile(durations, 95),
            "p99": percentile(durations, 99),
            "max": durations[-1],
            "error_pct": round(100.0 * bucket["errors"]
                               / len(durations), 1),
        })
    routes.sort(key=lambda r: r["p95"] or 0, reverse=True)
    enabled, retention = _settings()
    return {
        "hours": hours, "samples": len(rows),
        "p50": percentile(all_durations, 50),
        "p95": percentile(all_durations, 95),
        "p99": percentile(all_durations, 99),
        "routes": routes[:30],
        "enabled": enabled, "retention_days": retention,
    }
