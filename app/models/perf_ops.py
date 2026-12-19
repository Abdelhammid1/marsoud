"""MARSOUD-PERF-QUEUE-01 / MARSOUD-PERF-P95-01 (Abdelhamid 2026-12-19).

Batch 2+4 of the 31-point performance checklist (points 7 and 30):

- ``background_jobs`` — DB-backed job queue (no Redis/Celery on the
  current infra). Heavy synchronous work (invoice PDF + email) is
  enqueued and executed by an in-process worker thread and/or the
  cron tick. Claim is an atomic conditional UPDATE, so gthread
  4 workers x 4 threads (16 executors) can never run one job twice.
- ``request_metrics`` — lightweight response-time samples for
  P50/P95/P99. Route is the generalised Flask rule (no IDs, no query
  string, no user), plus method/status/duration and optional
  company. Bounded retention, pruned from cron.
"""
from datetime import datetime

from app import db

JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_FAILED = "failed"
JOB_STATUSES = (JOB_PENDING, JOB_RUNNING, JOB_DONE, JOB_FAILED)

JOB_STATUS_LABELS_AR = {
    JOB_PENDING: "قيد التجهيز",
    JOB_RUNNING: "قيد التنفيذ",
    JOB_DONE: "تم",
    JOB_FAILED: "فشل",
}
JOB_STATUS_BADGE = {
    JOB_PENDING: "bg-amber-100 text-amber-800",
    JOB_RUNNING: "bg-sky-100 text-sky-800",
    JOB_DONE: "bg-emerald-100 text-emerald-800",
    JOB_FAILED: "bg-rose-100 text-rose-800",
}


class BackgroundJob(db.Model):
    __tablename__ = "background_jobs"
    __table_args__ = (
        db.Index("ix_bg_jobs_status_run_after", "status", "run_after"),
        db.Index("ix_bg_jobs_company_status", "company_id", "status"),
        db.Index("ix_bg_jobs_company_created", "company_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    # NULL = platform-level job; company jobs are always scoped.
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"),
        nullable=True, index=True)
    kind = db.Column(db.String(60), nullable=False, index=True)
    # Human Arabic title shown in the company/superadmin lists.
    title_ar = db.Column(db.String(200), nullable=False, default="")
    status = db.Column(
        db.String(20), nullable=False, default=JOB_PENDING, index=True)
    payload_json = db.Column(db.Text, nullable=False, default="{}")
    result_json = db.Column(db.Text, nullable=True)
    # Unique when set: enqueueing the same logical job twice returns
    # the existing row instead of duplicating an external send.
    dedupe_key = db.Column(db.String(200), nullable=True, unique=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=5)
    run_after = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow)
    locked_at = db.Column(db.DateTime, nullable=True)
    locked_by = db.Column(db.String(80), nullable=True)
    last_error = db.Column(db.Text, nullable=True)
    created_by_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(
        db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)

    @property
    def status_label_ar(self):
        return JOB_STATUS_LABELS_AR.get(self.status, self.status)

    @property
    def status_badge_class(self):
        return JOB_STATUS_BADGE.get(self.status, "bg-slate-100 text-slate-700")

    def payload(self):
        import json
        try:
            return json.loads(self.payload_json or "{}") or {}
        except (ValueError, TypeError):
            return {}

    def result(self):
        import json
        try:
            return json.loads(self.result_json or "{}") or {}
        except (ValueError, TypeError):
            return {}


class RequestMetric(db.Model):
    __tablename__ = "request_metrics"
    __table_args__ = (
        db.Index("ix_req_metrics_created", "created_at"),
        db.Index("ix_req_metrics_route_created", "route", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(
        db.DateTime, default=datetime.utcnow, nullable=False)
    method = db.Column(db.String(10), nullable=False)
    # Generalised Flask rule, e.g. /invoices/<int:invoice_id> — never
    # a concrete path, query string, or any user data.
    route = db.Column(db.String(200), nullable=False)
    status_code = db.Column(db.Integer, nullable=False)
    duration_ms = db.Column(db.Float, nullable=False)
    company_id = db.Column(db.Integer, nullable=True, index=True)
