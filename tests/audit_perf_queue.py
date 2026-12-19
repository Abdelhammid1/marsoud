#!/usr/bin/env python3
"""MARSOUD-PERF-QUEUE-01 (Abdelhamid 2026-12-19) audit — batch 2 of
the 31-point performance checklist (point 7).

DB background job queue: invoice email (PDF+SMTP) enqueued instead
of blocking the request, atomic claim (no double execution under
concurrent workers), retry with backoff then visible dead-letter,
stale-running reclaim, dedupe, company/platform switches falling
back to the synchronous path (never a silent drop), tenant
isolation, post-send bookkeeping only after the real send, and
migration p148 upgrade/downgrade. SMTP is unset (log-only) — no
real email leaves this test.
"""
import os
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-perf-queue-audit-")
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
    from app.models import (
        Company, Customer, Invoice, InvoiceItem, InvoiceStatus,
        InvoiceReminderSent, Payment, Plan, User, user_companies,
    )
    from app.models.perf_ops import BackgroundJob
    from app.services import job_queue
    from app.services.email import (
        send_invoice_cancelled_email, send_invoice_email,
        send_overdue_reminder, send_payment_received_email,
    )
    from app.services.feature_registry import all_modules
    from app.services.legal import get_terms_version
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__perfq__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules([m.code for m in all_modules()])
    db.session.add(plan)
    db.session.flush()

    def make_company(name, sub):
        co = Company(name=name, base_currency="SAR", vat_rate=15,
                     subdomain=sub, plan_id=plan.id,
                     intended_plan_id=plan.id, timezone="Asia/Riyadh",
                     weekend_days="4,5",
                     subscription_started_at=datetime.utcnow(),
                     subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(co)
        db.session.flush()
        seed_default_coa(co.id)
        ensure_roles_ready_for_company(co.id)
        return co

    co = make_company("__PERFQ__", "perfq")
    other = make_company("__PERFQ_OTHER__", "perfqother")
    owner = User(email="perfq-owner@x.test", full_name="owner",
                 is_active=True, email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
    owner.set_password("x-password-123")
    db.session.add(owner)
    db.session.flush()
    db.session.execute(user_companies.insert().values(
        user_id=owner.id, company_id=co.id, role="owner"))

    cust = Customer(company_id=co.id, name="عميل", email="c@x.test")
    db.session.add(cust)
    db.session.flush()
    today = date.today()
    inv = Invoice(company_id=co.id, number="INV-Q1",
                  customer_id=cust.id, issue_date=today,
                  due_date=today + timedelta(days=7), currency="SAR",
                  tax_rate=15, status=InvoiceStatus.SENT,
                  created_by_id=owner.id)
    db.session.add(inv)
    db.session.flush()
    db.session.add(InvoiceItem(invoice_id=inv.id, company_id=co.id,
                               description="خدمة", quantity=1,
                               unit_price=100, line_total=100))
    inv.recalc()
    pay = Payment(company_id=co.id, invoice_id=inv.id, amount=115,
                  payment_date=today, method="cash")
    db.session.add(pay)
    db.session.commit()

    # 1. Invoice email enqueues instead of sending in-request.
    res = send_invoice_email(inv)
    check("invoice email queued", res == "queued")
    job = BackgroundJob.query.filter_by(
        company_id=co.id, kind="invoice_email").first()
    check("job pending with Arabic title",
          job is not None and job.status == "pending"
          and "فاتورة" in job.title_ar)
    summary = job_queue.process_due_jobs()
    db.session.expire_all()
    check("worker completes job (log-only SMTP)",
          summary["done"] == 1
          and db.session.get(BackgroundJob, job.id).status == "done")

    # 2. Payment email dedupe: same payment never emails twice.
    r1 = send_payment_received_email(inv, pay, True)
    r2 = send_payment_received_email(inv, pay, True)
    check("payment email queued once",
          r1 == r2 == "queued" and BackgroundJob.query.filter_by(
              dedupe_key=f"invoice-payment-email:{pay.id}").count() == 1)
    job_queue.process_due_jobs()

    # 3. Atomic claim: 8 concurrent processors, one execution.
    executions = []

    def slow_handler(job):
        executions.append(job.id)
        time.sleep(0.2)
        return {"ok": True}

    job_queue.HANDLERS["__audit_slow__"] = slow_handler
    slow_id = job_queue.enqueue("__audit_slow__", {},
                                company_id=co.id, title_ar="بطيئة")
    threads = []
    for i in range(8):
        def run():
            with app.app_context():
                job_queue.process_due_jobs(worker_id=f"w{i}")
        threads.append(threading.Thread(target=run))
    [t.start() for t in threads]
    [t.join() for t in threads]
    check("atomic claim: exactly one execution",
          executions == [slow_id])
    del job_queue.HANDLERS["__audit_slow__"]

    # 4. Retry with backoff, then dead-letter, then manual retry.
    def failing_handler(job):
        raise RuntimeError("boom")

    job_queue.HANDLERS["__audit_fail__"] = failing_handler
    fail_id = job_queue.enqueue("__audit_fail__", {},
                                company_id=co.id, title_ar="فاشلة",
                                max_attempts=2)
    job_queue.process_due_jobs()
    db.session.expire_all()
    fj = db.session.get(BackgroundJob, fail_id)
    check("failure retries with future run_after",
          fj.status == "pending" and fj.attempts == 1
          and fj.run_after > datetime.utcnow()
          and "boom" in (fj.last_error or ""))
    fj.run_after = datetime.utcnow() - timedelta(seconds=1)
    db.session.commit()
    job_queue.process_due_jobs()
    db.session.expire_all()
    fj = db.session.get(BackgroundJob, fail_id)
    check("dead-letter after max attempts", fj.status == "failed")
    check("manual retry revives (company-scoped)",
          job_queue.retry_job(fail_id, company_id=co.id)
          and not job_queue.retry_job(fail_id, company_id=other.id))
    job_queue.HANDLERS["__audit_fail__"] = lambda job: {"ok": True}
    job_queue.process_due_jobs()
    db.session.expire_all()
    check("revived job completes",
          db.session.get(BackgroundJob, fail_id).status == "done")
    del job_queue.HANDLERS["__audit_fail__"]

    # 5. Stale running job is reclaimed.
    stale_id = job_queue.enqueue("email_send",
                                 {"to": "x@x.test", "subject": "s",
                                  "html": "<p>x</p>"},
                                 company_id=co.id, title_ar="عالقة")
    sj = db.session.get(BackgroundJob, stale_id)
    sj.status = "running"
    sj.attempts = 1
    sj.locked_at = datetime.utcnow() - timedelta(minutes=30)
    db.session.commit()
    job_queue.process_due_jobs()
    db.session.expire_all()
    check("stale running reclaimed and done",
          db.session.get(BackgroundJob, stale_id).status == "done")

    # 6. Stop a pending job; tenant isolation on stop.
    stop_id = job_queue.enqueue("email_send",
                                {"to": "x@x.test", "subject": "s",
                                 "html": "x"},
                                company_id=co.id, title_ar="للإيقاف")
    check("stop is company-scoped",
          not job_queue.stop_job(stop_id, company_id=other.id)
          and job_queue.stop_job(stop_id, company_id=co.id))

    # 7. Company switch off -> synchronous path, no job created.
    co.background_queue_enabled = False
    db.session.commit()
    before = BackgroundJob.query.count()
    res = send_invoice_email(inv)
    check("queue off falls back to sync send",
          res is True and BackgroundJob.query.count() == before)
    co.background_queue_enabled = True
    co.background_queue_superadmin_disabled = True
    db.session.commit()
    res = send_invoice_email(inv)
    check("platform kill switch falls back to sync send",
          res is True and BackgroundJob.query.count() == before)
    co.background_queue_superadmin_disabled = False
    db.session.commit()

    # 8. Enqueue failure -> synchronous fallback, never silent loss.
    original = job_queue.queue_invoice_email

    def exploding(*a, **kw):
        raise RuntimeError("db down")

    job_queue.queue_invoice_email = exploding
    try:
        res = send_invoice_email(inv)
    finally:
        job_queue.queue_invoice_email = original
    check("enqueue failure falls back to sync send", res is True)

    # 9. Cancel stamp + reminder row only AFTER the real send.
    inv2 = Invoice(company_id=co.id, number="INV-Q2",
                   customer_id=cust.id, issue_date=today,
                   due_date=today, currency="SAR", tax_rate=15,
                   status=InvoiceStatus.VOIDED,
                   created_by_id=owner.id)
    db.session.add(inv2)
    db.session.commit()
    res = send_invoice_cancelled_email(inv2)
    db.session.expire_all()
    check("cancel email queued, stamp not yet set",
          res == "queued"
          and db.session.get(Invoice, inv2.id)
          .cancel_email_sent_at is None)
    job_queue.process_due_jobs()
    db.session.expire_all()
    check("cancel stamp set after worker send",
          db.session.get(Invoice, inv2.id)
          .cancel_email_sent_at is not None)

    res = send_overdue_reminder(
        inv, "overdue_3",
        record_reminder={"kind": "overdue", "days": 3})
    check("reminder queued without recording yet",
          res == "queued" and InvoiceReminderSent.query.filter_by(
              invoice_id=inv.id).count() == 0)
    job_queue.process_due_jobs()
    check("reminder recorded after worker send",
          InvoiceReminderSent.query.filter_by(
              invoice_id=inv.id, threshold_days=3).count() == 1)

    # 10. Background invoice PDF generates a downloadable file.
    pdf_id = job_queue.enqueue(
        "invoice_pdf", {"invoice_id": inv.id}, company_id=co.id,
        title_ar="PDF")
    job_queue.process_due_jobs()
    db.session.expire_all()
    pj = db.session.get(BackgroundJob, pdf_id)
    check("invoice PDF job done with file result",
          pj.status == "done" and pj.result().get("bytes", 0) > 0
          and pj.result().get("filename") == "invoice-INV-Q1.pdf")

    # 11. Cross-tenant payload cannot touch another company's row.
    bad_id = job_queue.enqueue(
        "invoice_email", {"invoice_id": inv.id, "variant": "sent"},
        company_id=other.id, title_ar="عابرة")
    job_queue.process_due_jobs()
    db.session.expire_all()
    check("cross-tenant job dead-letters permanently",
          db.session.get(BackgroundJob, bad_id).status == "failed")

    # 12. Company page + superadmin page render.
    def client(user_id, company_id):
        from flask import g
        for k in ("_login_user", "active_company", "user_companies"):
            g.pop(k, None)
        c = app.test_client()
        with c.session_transaction() as sess:
            sess["_user_id"] = str(user_id)
            sess["_fresh"] = True
            sess["active_company_id"] = company_id
        return c

    r = client(owner.id, co.id).get("/background-jobs/")
    body = r.data.decode("utf-8", "ignore")
    check("company jobs page renders Arabic statuses",
          r.status_code == 200 and "المهام الخلفية" in body
          and "تم" in body)
    admin = User(email="perfq-admin@x.test", full_name="admin",
                 is_active=True, is_superadmin=True,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
    admin.set_password("x-password-123")
    db.session.add(admin)
    db.session.commit()
    r = client(admin.id, co.id).get("/admin/background-jobs")
    check("superadmin queue page renders",
          r.status_code == 200
          and "المهام الخلفية" in r.data.decode("utf-8", "ignore"))

    # 13. Migration p148 upgrade/downgrade on a scratch DB.
    import importlib.util
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text

    spec = importlib.util.spec_from_file_location(
        "p148", ROOT / "migrations/versions"
        / "p148_perf_queue_webp_p95.py")
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    check("migration chains after p147",
          mig.down_revision == "p147_realtime_change_feed")
    engine = create_engine(f"sqlite:///{_tmp}/mig.db")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE companies (id INTEGER PRIMARY KEY)"))
        conn.execute(text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()  # idempotent re-run
        tables = set(inspect(conn).get_table_names())
        cols = {c["name"] for c in inspect(conn).get_columns(
            "companies")}
        check("migration upgrade creates tables+columns",
              {"background_jobs", "request_metrics"} <= tables
              and {"background_queue_enabled",
                   "background_queue_superadmin_disabled",
                   "webp_enabled"} <= cols)
        with Operations.context(ctx):
            mig.downgrade()
        tables = set(inspect(conn).get_table_names())
        cols = {c["name"] for c in inspect(conn).get_columns(
            "companies")}
        check("migration downgrade removes them",
              "background_jobs" not in tables
              and "request_metrics" not in tables
              and "webp_enabled" not in cols)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} checks passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
