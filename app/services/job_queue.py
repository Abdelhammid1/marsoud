"""MARSOUD-PERF-QUEUE-01 (Abdelhamid 2026-12-19) — DB background job
queue. Batch 2 of the 31-point performance checklist (point 7:
heavy work off the request thread).

No Redis/Celery on the current infra, so the queue lives in
PostgreSQL (``background_jobs``):

- Claim is ONE conditional UPDATE (``... WHERE id=? AND
  status='pending'``) checked by rowcount — with gthread 4 workers
  x 4 threads plus the cron tick, exactly one executor wins a job;
  double execution (e.g. a duplicate customer email) cannot happen
  through the claim path.
- Failures retry with exponential backoff + jitter up to
  ``max_attempts``, then land in ``failed`` — visible in the company
  page («المهام الخلفية») and superadmin, with manual retry. Nothing
  is silently dropped: if enqueueing itself fails, or the company /
  platform switch is off, callers fall back to the old synchronous
  path (see ``services/email.py``).
- Execution: a lazy in-process daemon thread per worker (cron tick
  alone could be daily, and a customer invoice email must not wait
  for it) + the cron tick as backstop. Disable the thread with
  ``MARSOUD_JOB_WORKER=0`` (tests do; they call
  ``process_due_jobs`` directly).
- Stale ``running`` jobs (worker died mid-job) are reclaimed after
  ``STALE_RUNNING_MINUTES``.

External-send guard: enqueueing happens only where the synchronous
send already happened after the existing confirmation guards — the
queue changes WHEN the send executes, never WHETHER it was approved.
"""
import json
import logging
import os
import random
import threading
import time
from datetime import datetime, timedelta

from flask import current_app, has_app_context

from app import db
from app.models.perf_ops import (
    BackgroundJob, JOB_PENDING, JOB_RUNNING, JOB_DONE, JOB_FAILED,
)

logger = logging.getLogger("ledgeros.job_queue")

STALE_RUNNING_MINUTES = 15
BACKOFF_BASE_SECONDS = 30
BACKOFF_CAP_SECONDS = 30 * 60

_wake = threading.Event()
_worker_lock = threading.Lock()
_worker_started_for = set()


class PermanentJobError(Exception):
    """Failure that retrying cannot fix (row gone, bad payload)."""


# ─── switches ─────────────────────────────────────────────────────
def queue_enabled_for_company(company_id):
    """Company switch AND platform kill switch. Unknown company /
    lookup failure → False, so callers use the synchronous path
    instead of queueing into the void."""
    if not company_id:
        return False
    try:
        from app.models import Company
        row = db.session.query(
            Company.background_queue_enabled,
            Company.background_queue_superadmin_disabled,
        ).filter(Company.id == company_id).first()
        if row is None:
            return False
        return bool(row[0]) and not bool(row[1])
    except Exception:
        logger.exception("queue switch lookup failed for %s", company_id)
        try:
            db.session.rollback()
        except Exception:
            pass
        return False


# ─── enqueue ──────────────────────────────────────────────────────
def enqueue(kind, payload, *, company_id=None, title_ar="",
            dedupe_key=None, max_attempts=5, run_after=None,
            created_by_id=None):
    """Insert a pending job and return its id (or the existing job's
    id for a dedupe hit). Returns None on failure — the caller MUST
    then run synchronously; that is the no-silent-loss contract.

    The insert uses its own engine connection so it never commits a
    caller's half-finished transaction.
    """
    now = datetime.utcnow()
    values = dict(
        company_id=company_id, kind=kind, title_ar=title_ar or kind,
        status=JOB_PENDING, payload_json=json.dumps(payload or {}),
        dedupe_key=dedupe_key, attempts=0, max_attempts=max_attempts,
        run_after=run_after or now, created_by_id=created_by_id,
        created_at=now,
    )
    try:
        table = BackgroundJob.__table__
        with db.engine.begin() as conn:
            if dedupe_key:
                existing = conn.execute(
                    table.select().where(
                        table.c.dedupe_key == dedupe_key)).first()
                if existing is not None:
                    if existing.status == JOB_FAILED:
                        # A fresh request after a dead-letter revives
                        # the job instead of being swallowed by dedupe.
                        conn.execute(table.update().where(
                            table.c.id == existing.id).values(
                            status=JOB_PENDING, attempts=0,
                            run_after=now, last_error=None,
                            payload_json=values["payload_json"]))
                    _wake.set()
                    return existing.id
            result = conn.execute(table.insert().values(**values))
            job_id = result.inserted_primary_key[0]
    except Exception:
        logger.exception("enqueue failed kind=%s company=%s",
                         kind, company_id)
        return None
    _wake.set()
    if has_app_context():
        _ensure_worker(current_app._get_current_object())
    return job_id


# ─── execution ────────────────────────────────────────────────────
def _reclaim_stale(now):
    cutoff = now - timedelta(minutes=STALE_RUNNING_MINUTES)
    table = BackgroundJob.__table__
    with db.engine.begin() as conn:
        # Exhausted stale jobs dead-letter; the rest go back pending.
        conn.execute(table.update().where(
            (table.c.status == JOB_RUNNING)
            & (table.c.locked_at < cutoff)
            & (table.c.attempts >= table.c.max_attempts)).values(
            status=JOB_FAILED, finished_at=now,
            last_error="توقفت المهمة أثناء التنفيذ ولم تنجح بعد "
                       "استنفاد المحاولات"))
        conn.execute(table.update().where(
            (table.c.status == JOB_RUNNING)
            & (table.c.locked_at < cutoff)).values(
            status=JOB_PENDING, run_after=now, locked_at=None,
            locked_by=None))


def _claim_next(worker_id, now):
    """Atomically claim one due job; return its id or None."""
    table = BackgroundJob.__table__
    with db.engine.begin() as conn:
        candidates = [r[0] for r in conn.execute(
            table.select().with_only_columns(table.c.id).where(
                (table.c.status == JOB_PENDING)
                & (table.c.run_after <= now))
            .order_by(table.c.run_after, table.c.id).limit(20))]
        for job_id in candidates:
            claimed = conn.execute(table.update().where(
                (table.c.id == job_id)
                & (table.c.status == JOB_PENDING)
                & (table.c.run_after <= now)).values(
                status=JOB_RUNNING, locked_at=now,
                locked_by=worker_id, started_at=now,
                attempts=table.c.attempts + 1))
            if claimed.rowcount == 1:
                return job_id
    return None


def _finish(job_id, *, ok, result=None, error=None, permanent=False):
    table = BackgroundJob.__table__
    now = datetime.utcnow()
    with db.engine.begin() as conn:
        row = conn.execute(table.select().where(
            table.c.id == job_id)).first()
        if row is None:
            return
        if ok:
            conn.execute(table.update().where(
                table.c.id == job_id).values(
                status=JOB_DONE, finished_at=now, last_error=None,
                result_json=json.dumps(result or {}),
                locked_at=None, locked_by=None))
        elif permanent or row.attempts >= row.max_attempts:
            conn.execute(table.update().where(
                table.c.id == job_id).values(
                status=JOB_FAILED, finished_at=now,
                last_error=(error or "")[:1000],
                locked_at=None, locked_by=None))
        else:
            delay = min(BACKOFF_BASE_SECONDS * (2 ** row.attempts),
                        BACKOFF_CAP_SECONDS)
            delay += random.uniform(0, delay * 0.25)
            conn.execute(table.update().where(
                table.c.id == job_id).values(
                status=JOB_PENDING,
                run_after=now + timedelta(seconds=delay),
                last_error=(error or "")[:1000],
                locked_at=None, locked_by=None))


def process_due_jobs(limit=20, worker_id=None):
    """Run up to ``limit`` due jobs. Safe to call concurrently from
    every worker thread and the cron tick (atomic claim)."""
    worker_id = worker_id or f"pid{os.getpid()}-t{threading.get_ident()}"
    summary = {"claimed": 0, "done": 0, "failed": 0, "retried": 0}
    try:
        _reclaim_stale(datetime.utcnow())
    except Exception:
        logger.exception("stale-job reclaim failed")
    for _ in range(limit):
        try:
            job_id = _claim_next(worker_id, datetime.utcnow())
        except Exception:
            logger.exception("job claim failed")
            break
        if job_id is None:
            break
        summary["claimed"] += 1
        job = db.session.get(BackgroundJob, job_id)
        if job is None:
            continue
        handler = HANDLERS.get(job.kind)
        try:
            if handler is None:
                raise PermanentJobError(f"نوع مهمة غير معروف: {job.kind}")
            result = handler(job)
            db.session.commit()
            _finish(job_id, ok=True, result=result)
            summary["done"] += 1
        except PermanentJobError as e:
            db.session.rollback()
            _finish(job_id, ok=False, error=str(e), permanent=True)
            summary["failed"] += 1
        except Exception as e:
            db.session.rollback()
            logger.exception("job %s (%s) failed", job_id, job.kind)
            before = job.attempts
            _finish(job_id, ok=False,
                    error=f"{type(e).__name__}: {e}")
            if before >= job.max_attempts:
                summary["failed"] += 1
            else:
                summary["retried"] += 1
        finally:
            # Expire, never remove: the cron tick / caller may hold
            # ORM objects in this session.
            db.session.expire_all()
    return summary


def retry_job(job_id, company_id=None):
    """Manual retry from the company/superadmin page. Company-scoped
    when ``company_id`` is given. Returns True if revived."""
    table = BackgroundJob.__table__
    now = datetime.utcnow()
    with db.engine.begin() as conn:
        stmt = table.update().where(
            (table.c.id == job_id)
            & (table.c.status.in_([JOB_FAILED, JOB_PENDING])))
        if company_id is not None:
            stmt = stmt.where(table.c.company_id == company_id)
        out = conn.execute(stmt.values(
            status=JOB_PENDING, attempts=0, run_after=now,
            last_error=None, finished_at=None))
    if out.rowcount == 1:
        _wake.set()
        if has_app_context():
            _ensure_worker(current_app._get_current_object())
        return True
    return False


def stop_job(job_id, company_id=None):
    """Stop a pending job (superadmin/company). A running job is
    left to finish — killing it mid-send could duplicate or lose
    the external effect; it is reported as not stopped."""
    table = BackgroundJob.__table__
    with db.engine.begin() as conn:
        stmt = table.update().where(
            (table.c.id == job_id)
            & (table.c.status == JOB_PENDING))
        if company_id is not None:
            stmt = stmt.where(table.c.company_id == company_id)
        out = conn.execute(stmt.values(
            status=JOB_FAILED, finished_at=datetime.utcnow(),
            last_error="أُوقفت يدويًا قبل التنفيذ"))
    return out.rowcount == 1


# ─── worker thread ────────────────────────────────────────────────
def _worker_enabled(app):
    if app.config.get("TESTING"):
        return False
    return os.environ.get("MARSOUD_JOB_WORKER", "1") != "0"


def _ensure_worker(app):
    if not _worker_enabled(app):
        return
    key = id(app)
    with _worker_lock:
        if key in _worker_started_for:
            return
        _worker_started_for.add(key)

    def _loop():
        while True:
            try:
                with app.app_context():
                    summary = process_due_jobs(limit=10)
                if summary["claimed"]:
                    continue
            except Exception:
                logger.exception("background job worker loop error")
            _wake.wait(timeout=5)
            _wake.clear()

    threading.Thread(target=_loop, name="marsoud-job-worker",
                     daemon=True).start()
    logger.info("background job worker thread started")


# ─── handlers ─────────────────────────────────────────────────────
def _handle_invoice_email(job):
    """Invoice email variants (PDF render + SMTP) off the request.
    Payload ids are re-loaded company-scoped; a missing row is a
    permanent failure, an SMTP False is retryable, and no-email is
    a clean skip (same outcome the synchronous path produced)."""
    from app.models import Invoice
    from app.services import email as email_svc

    p = job.payload()
    invoice = Invoice.query.filter_by(
        id=p.get("invoice_id"), company_id=job.company_id).first()
    if invoice is None:
        raise PermanentJobError("الفاتورة غير موجودة أو ليست لهذه الشركة")
    if not invoice.customer or not (invoice.customer.email or "").strip():
        return {"skipped": "no_customer_email"}

    variant = p.get("variant")
    if variant == "sent":
        ok = email_svc.send_invoice_email(invoice, _direct=True)
    elif variant == "payment":
        from app.models import Payment
        payment = db.session.get(Payment, p.get("payment_id"))
        if payment is None or payment.invoice_id != invoice.id:
            raise PermanentJobError("الدفعة غير موجودة")
        ok = email_svc.send_payment_received_email(
            invoice, payment, bool(p.get("is_full")), _direct=True)
    elif variant == "installment":
        from app.models import InvoiceInstallment, Payment
        installment = (db.session.get(InvoiceInstallment,
                                      p["installment_id"])
                       if p.get("installment_id") else None)
        payment = (db.session.get(Payment, p["payment_id"])
                   if p.get("payment_id") else None)
        ok = email_svc.send_installment_email(
            invoice, p.get("email_kind") or "plan_created",
            installment=installment, payment=payment, _direct=True)
    elif variant == "reminder":
        ok = email_svc.send_overdue_reminder(
            invoice, p.get("days_label") or "overdue", _direct=True)
    elif variant == "refund":
        from app.models import Refund
        refund = db.session.get(Refund, p.get("refund_id"))
        if refund is None:
            raise PermanentJobError("المرتجع غير موجود")
        ok = email_svc.send_refund_email(invoice, refund, _direct=True)
    elif variant == "credit_note":
        from app.models import CreditNote
        cn = db.session.get(CreditNote, p.get("credit_note_id"))
        if cn is None:
            raise PermanentJobError("الإشعار الدائن غير موجود")
        ok = email_svc.send_credit_note_email(invoice, cn, _direct=True)
    elif variant == "cancelled":
        ok = email_svc.send_invoice_cancelled_email(invoice, _direct=True)
    else:
        raise PermanentJobError(f"نوع إيميل فاتورة غير معروف: {variant}")

    if not ok:
        raise RuntimeError("فشل إرسال الإيميل (SMTP) — ستتم إعادة المحاولة")

    # Post-send bookkeeping the synchronous callers used to do on
    # True — done here, only after the real send succeeded.
    if p.get("stamp_cancel"):
        invoice.cancel_email_sent_at = datetime.utcnow()
    rec = p.get("record_reminder")
    if rec:
        from app.models import InvoiceReminderSent
        exists = InvoiceReminderSent.query.filter_by(
            invoice_id=invoice.id, threshold_kind=rec["kind"],
            threshold_days=rec["days"]).first()
        if exists is None:
            db.session.add(InvoiceReminderSent(
                invoice_id=invoice.id, company_id=invoice.company_id,
                threshold_kind=rec["kind"],
                threshold_days=rec["days"],
                sent_at=datetime.utcnow()))
    rec_i = p.get("record_installment_reminder")
    if rec_i:
        from app.models import InstallmentReminderSent
        exists = InstallmentReminderSent.query.filter_by(
            installment_id=rec_i["installment_id"],
            threshold_kind=rec_i["kind"],
            threshold_days=rec_i["days"]).first()
        if exists is None:
            db.session.add(InstallmentReminderSent(
                installment_id=rec_i["installment_id"],
                company_id=invoice.company_id,
                threshold_kind=rec_i["kind"],
                threshold_days=rec_i["days"],
                sent_at=datetime.utcnow()))
    if p.get("mark_overdue") and invoice.status == "SENT":
        from app.models import InvoiceStatus
        invoice.status = InvoiceStatus.OVERDUE
    db.session.commit()
    return {"sent_to": invoice.customer.email, "variant": variant}


def _handle_invoice_pdf(job):
    """Generate an invoice PDF in the background and keep it for
    download from the company jobs page (company-scoped route)."""
    from app.models import Invoice
    from app.services.export import export_invoice_pdf

    p = job.payload()
    invoice = Invoice.query.filter_by(
        id=p.get("invoice_id"), company_id=job.company_id).first()
    if invoice is None:
        raise PermanentJobError("الفاتورة غير موجودة أو ليست لهذه الشركة")
    pdf = export_invoice_pdf(invoice).getvalue()
    base = os.path.join(current_app.instance_path, "job_results",
                        str(job.company_id or 0))
    os.makedirs(base, exist_ok=True)
    filename = f"invoice-{invoice.number}.pdf"
    path = os.path.join(base, f"job-{job.id}.pdf")
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(pdf)
    os.replace(tmp, path)
    return {"filename": filename, "bytes": len(pdf),
            "stored_as": os.path.basename(path)}


def _handle_email_send(job):
    """Generic email (already-rendered html/text, no attachments —
    attachment-heavy mail goes through its domain handler so the
    file is regenerated fresh at send time)."""
    from app.services.email import send_email
    p = job.payload()
    ok = send_email(p.get("to"), p.get("subject") or "",
                    p.get("html") or "", text_body=p.get("text"),
                    company_id=job.company_id, bcc=p.get("bcc"),
                    force_platform=bool(p.get("force_platform")))
    if not ok:
        raise RuntimeError("فشل إرسال الإيميل (SMTP) — ستتم إعادة المحاولة")
    return {"sent_to": p.get("to")}


def _handle_push_notification(job):
    """MARSOUD-PUSH-COMPLETE-01 — FCM send off the request
    thread. Re-loads the notification company-scoped; a deleted
    row (e.g. bulk-digest aggregation) is a clean skip, a total
    transient FCM failure raises so the queue retries with
    backoff, and the delivery log records every outcome."""
    from app.models import Notification
    from app.services.push_notifications import deliver_push
    p = job.payload()
    n = Notification.query.filter_by(
        id=p.get("notification_id"), company_id=job.company_id).first()
    if n is None:
        return {"skipped": "notification_gone"}
    return deliver_push(n, raise_on_transient=True)


HANDLERS = {
    "invoice_email": _handle_invoice_email,
    "invoice_pdf": _handle_invoice_pdf,
    "email_send": _handle_email_send,
    "push_notification": _handle_push_notification,
}


def queue_invoice_email(invoice, variant, *, title_ar, extra=None,
                        dedupe_key=None):
    """Enqueue an invoice email if the queue is on for the company.
    Returns job id, or None when the caller must send synchronously
    (queue off / enqueue failed) — never a silent drop."""
    if not queue_enabled_for_company(invoice.company_id):
        return None
    payload = {"invoice_id": invoice.id, "variant": variant}
    payload.update(extra or {})
    return enqueue("invoice_email", payload,
                   company_id=invoice.company_id, title_ar=title_ar,
                   dedupe_key=dedupe_key)


def superadmin_overview():
    """Cross-company queue state for /admin/background-jobs."""
    from sqlalchemy import func
    from app.models import Company

    counts = {}
    for company_id, status, n in db.session.query(
            BackgroundJob.company_id, BackgroundJob.status,
            func.count(BackgroundJob.id)).group_by(
            BackgroundJob.company_id, BackgroundJob.status).all():
        counts.setdefault(company_id, {})[status] = n
    rows = []
    for company in Company.query.order_by(Company.id).all():
        c = counts.get(company.id, {})
        rows.append({
            "company": company,
            "enabled": bool(getattr(company, "background_queue_enabled",
                                    True)),
            "superadmin_disabled": bool(getattr(
                company, "background_queue_superadmin_disabled", False)),
            "pending": c.get(JOB_PENDING, 0),
            "running": c.get(JOB_RUNNING, 0),
            "done": c.get(JOB_DONE, 0),
            "failed": c.get(JOB_FAILED, 0),
        })
    return rows
