#!/usr/bin/env python3
"""MARSOUD-PERF-P95-01 (Abdelhamid 2026-12-19) audit — batch 4 of
the 31-point performance checklist (point 30).

Lightweight response-time samples: generalised route only (no IDs,
query, user), buffered + bulk-flushed throttled (no per-request DB
write), P50/P95/P99 overall and per route, bounded retention with
prune, superadmin disable switch, superadmin page renders.
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-perf-p95-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ["MARSOUD_JOB_WORKER"] = "0"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []
N = [0]


def check(label, cond):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


with app.app_context():
    db.create_all()
    from app.models import PlatformSetting, User
    from app.models.perf_ops import RequestMetric
    from app.services import request_metrics as rm
    from app.services.legal import get_terms_version

    # Percentile math on a known distribution 1..100.
    vals = sorted(float(i) for i in range(1, 101))
    check("p50 of 1..100", abs(rm.percentile(vals, 50) - 50.5) < 0.01)
    check("p95 of 1..100", abs(rm.percentile(vals, 95) - 95.05) < 0.01)
    check("p99 of 1..100", abs(rm.percentile(vals, 99) - 99.01) < 0.01)
    check("percentile empty", rm.percentile([], 95) is None)

    # Buffering: record() alone writes nothing until flush/threshold.
    for i in range(10):
        rm.record("/invoices/<int:invoice_id>", "GET", 200,
                  100 + i, company_id=8)
    check("samples buffered, not written per request",
          RequestMetric.query.count() == 0)
    written = rm.flush()
    check("bulk flush writes all buffered",
          written == 10 and RequestMetric.query.count() == 10)
    row = RequestMetric.query.first()
    check("route stored generalised, no concrete id",
          row.route == "/invoices/<int:invoice_id>"
          and row.company_id == 8)

    # Report: slowest route first, error rate counted.
    for i in range(20):
        rm.record("/slow", "GET", 500 if i == 0 else 200, 900 + i)
    rm.flush()
    data = rm.report(hours=24)
    check("report samples counted", data["samples"] == 30)
    check("report p95 present", data["p95"] is not None
          and data["p95"] > data["p50"])
    check("slowest route first with error pct",
          data["routes"][0]["route"] == "/slow"
          and data["routes"][0]["error_pct"] == 5.0)

    # Retention prune removes only old rows.
    old = RequestMetric(
        created_at=datetime.utcnow() - timedelta(days=30),
        method="GET", route="/old", status_code=200,
        duration_ms=10)
    db.session.add(old)
    db.session.commit()
    pruned = rm.prune_metrics()
    check("prune removes past-retention rows only",
          pruned == 1 and RequestMetric.query.filter_by(
              route="/old").count() == 0
          and RequestMetric.query.count() == 30)

    # Disable switch stops collection.
    db.session.add(PlatformSetting(
        key="request_metrics_enabled", value="0"))
    db.session.commit()
    rm.invalidate_settings_cache()
    rm.record("/invoices/", "GET", 200, 50)
    rm.flush()
    check("disabled switch collects nothing",
          RequestMetric.query.count() == 30)
    setting = PlatformSetting.query.filter_by(
        key="request_metrics_enabled").first()
    setting.value = "1"
    db.session.commit()
    rm.invalidate_settings_cache()

    # Live request through the hook: generalised rule recorded,
    # static skipped.
    client = app.test_client()
    client.get("/login")
    client.get("/static/img/logo.png")
    rm.flush()
    routes = {r.route for r in RequestMetric.query.all()}
    check("hook records live request rule", "/login" in routes)
    check("hook skips static", not any(
        r.startswith("/static") for r in routes))

    # Superadmin page renders with percentiles + webp table.
    admin = User(email="perfp95-admin@x.test", full_name="admin",
                 is_active=True, is_superadmin=True,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
    admin.set_password("x-password-123")
    db.session.add(admin)
    db.session.commit()
    from flask import g
    for k in ("_login_user", "active_company", "user_companies"):
        g.pop(k, None)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["_user_id"] = str(admin.id)
        sess["_fresh"] = True
    r = c.get("/admin/perf-metrics")
    body = r.data.decode("utf-8", "ignore")
    check("superadmin perf page renders",
          r.status_code == 200 and "P95" in body
          and "أبطأ المسارات" in body and "WebP" in body)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} checks passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
