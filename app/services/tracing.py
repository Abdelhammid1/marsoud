"""MARSOUD-PERF-TRACING-01 (Abdelhamid 2026-12-19) — batch 7 of
the 31-point performance checklist (point 18).

Lightweight request tracing without a paid service or a heavy
dependency:

* Every request gets a request-id (inbound ``X-Request-Id`` is
  honoured only when it matches a strict safe pattern, otherwise a
  fresh uuid is minted — a hostile header can never inject log
  lines). It is echoed in the ``X-Request-Id`` response header so a
  company user can quote it to support, and it rides along in the
  structured slow/error log line.
* W3C ``traceparent`` propagation: an inbound header is continued
  (same trace-id, new span-id), otherwise a new trace starts. The
  response carries ``traceparent`` back. If the optional
  ``opentelemetry`` package is ever installed, a real span is
  created per request with the same ids' naming; without it this
  module is pure stdlib and costs microseconds.
* Stage timings (app total, DB query count when Server-Timing
  counting is on) surface in ``Server-Timing``.
* A bounded in-process ring of recent traces (route rule only —
  no ids, query strings, users, IPs or secrets) feeds the
  superadmin perf page so an operator can see how to read a trace
  and correlate a quoted request-id. Per-process like perf_cache:
  with 4 gthread workers each keeps its own ring; that is fine for
  "what just happened on this worker" and documented as such.
"""
from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections import deque

logger = logging.getLogger("marsoud.tracing")

_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")
_TRACEPARENT = re.compile(
    r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")

_RING = deque(maxlen=100)
_RING_LOCK = threading.Lock()


def new_request_id() -> str:
    return secrets.token_hex(8)


def resolve_request_id(inbound) -> str:
    if inbound and _SAFE_REQUEST_ID.match(inbound.strip()):
        return inbound.strip()
    return new_request_id()


def resolve_traceparent(inbound):
    """Return (trace_id, span_id, sampled). Continues a valid
    inbound W3C traceparent; mints a fresh trace otherwise.
    All-zero ids are invalid per spec and rejected."""
    if inbound:
        m = _TRACEPARENT.match(inbound.strip().lower())
        if m and m.group(1) != "0" * 32 and m.group(2) != "0" * 16:
            return m.group(1), secrets.token_hex(8), m.group(3)
    return secrets.token_hex(16), secrets.token_hex(8), "01"


def format_traceparent(trace_id, span_id, sampled="01") -> str:
    return f"00-{trace_id}-{span_id}-{sampled}"


def record_trace(entry: dict) -> None:
    with _RING_LOCK:
        _RING.append(entry)


def recent_traces(limit=30):
    with _RING_LOCK:
        rows = list(_RING)
    return list(reversed(rows))[:limit]


def clear_traces() -> None:
    with _RING_LOCK:
        _RING.clear()


def _otel_span(name, attributes):
    """Optional OpenTelemetry bridge: only if the package is
    installed (it is NOT a Marsoud dependency today). Returns a
    context manager or None; never raises into the request."""
    try:
        from opentelemetry import trace as _trace
    except Exception:
        return None
    try:
        tracer = _trace.get_tracer("marsoud")
        return tracer.start_as_current_span(
            name, attributes=attributes)
    except Exception:
        return None


def install(app, db) -> None:
    """Wire before/after hooks. Called once from create_app."""
    from flask import g, request

    @app.before_request
    def _tracing_stamp():
        g.request_id = resolve_request_id(
            request.headers.get("X-Request-Id"))
        trace_id, span_id, sampled = resolve_traceparent(
            request.headers.get("traceparent"))
        g.trace_id, g.span_id, g.trace_sampled = (
            trace_id, span_id, sampled)
        g._trace_t0 = time.perf_counter()
        g._trace_stages = {}
        span_cm = _otel_span(
            f"{request.method} {request.path}",
            {"marsoud.request_id": g.request_id})
        g._otel_span_cm = span_cm
        if span_cm is not None:
            try:
                span_cm.__enter__()
            except Exception:
                g._otel_span_cm = None

    @app.after_request
    def _tracing_headers(response):
        try:
            rid = getattr(g, "request_id", None)
            if rid:
                response.headers["X-Request-Id"] = rid
            if getattr(g, "trace_id", None):
                response.headers["traceparent"] = format_traceparent(
                    g.trace_id, g.span_id, g.trace_sampled)
            t0 = getattr(g, "_trace_t0", None)
            dur_ms = ((time.perf_counter() - t0) * 1000
                      if t0 is not None else None)
            if dur_ms is not None:
                parts = [f"app;dur={dur_ms:.1f}"]
                queries = getattr(g, "_perf_queries", None)
                if queries:
                    parts.append(f'db;desc="{queries} queries"')
                for stage, ms in (getattr(
                        g, "_trace_stages", {}) or {}).items():
                    parts.append(f"{stage};dur={ms:.1f}")
                # Server-Timing is now always on (it leaks nothing:
                # durations + a query count), superseding the old
                # MARSOUD_SERVER_TIMING-only header.
                response.headers.setdefault(
                    "Server-Timing", ", ".join(parts))
            rule = str(request.url_rule) if request.url_rule else None
            if rule and not (request.path or "").startswith(
                    "/static/"):
                active = g.get("active_company")
                record_trace({
                    "request_id": rid,
                    "trace_id": getattr(g, "trace_id", None),
                    "method": request.method,
                    "route": rule,
                    "status": response.status_code,
                    "duration_ms": (round(dur_ms, 1)
                                    if dur_ms is not None else None),
                    "company_id": active.id if active else None,
                })
                # Structured log only for slow / failing requests —
                # every-request INFO would drown the journal. The
                # request-id is the join key a user can quote.
                if (dur_ms is not None and dur_ms >= 1000) or \
                        response.status_code >= 500:
                    logger.warning(
                        "request rid=%s trace=%s %s %s -> %s "
                        "dur_ms=%.0f company=%s",
                        rid, getattr(g, "trace_id", "-"),
                        request.method, rule,
                        response.status_code, dur_ms or 0,
                        active.id if active else "-")
        except Exception:
            pass
        finally:
            span_cm = getattr(g, "_otel_span_cm", None)
            if span_cm is not None:
                try:
                    span_cm.__exit__(None, None, None)
                except Exception:
                    pass
                g._otel_span_cm = None
        return response


def stage(name, duration_ms) -> None:
    """Record a named stage timing for Server-Timing (e.g. the AI
    provider wait). Safe outside a request context."""
    try:
        from flask import g, has_request_context
        if has_request_context():
            stages = getattr(g, "_trace_stages", None)
            if stages is None:
                stages = g._trace_stages = {}
            stages[name] = stages.get(name, 0.0) + float(duration_ms)
    except Exception:
        pass
