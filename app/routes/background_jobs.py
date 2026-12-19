"""MARSOUD-PERF-QUEUE-01 (Abdelhamid 2026-12-19) — company page for
background jobs («المهام الخلفية»): clear Arabic status
(قيد التجهيز/قيد التنفيذ/تم/فشل), manual retry, stop a pending job,
download a background-generated PDF, and the company switches for
the queue and WebP logo variants. Owner/admin only; every query is
scoped to the active company.
"""
import os

from flask import (
    Blueprint, abort, current_app, flash, g, redirect,
    render_template, request, send_file, url_for,
)
from flask_login import current_user, login_required

from app import db
from app.models.perf_ops import (
    BackgroundJob, JOB_PENDING, JOB_RUNNING, JOB_DONE, JOB_FAILED,
)
from app.services.permissions import get_user_role

bp = Blueprint("background_jobs", __name__)


def _require_manager():
    company = getattr(g, "active_company", None)
    if company is None:
        abort(404)
    role = get_user_role(current_user.id, company.id)
    if role not in ("owner", "admin") and not getattr(
            current_user, "is_superadmin", False):
        abort(403)
    return company


@bp.route("/")
@login_required
def index():
    company = _require_manager()
    status = request.args.get("status") or ""
    q = BackgroundJob.query.filter_by(company_id=company.id)
    if status in (JOB_PENDING, JOB_RUNNING, JOB_DONE, JOB_FAILED):
        q = q.filter_by(status=status)
    jobs = q.order_by(BackgroundJob.id.desc()).limit(100).all()
    from sqlalchemy import func
    counts = dict(db.session.query(
        BackgroundJob.status, func.count(BackgroundJob.id)).filter_by(
        company_id=company.id).group_by(BackgroundJob.status).all())
    return render_template(
        "background_jobs/index.html", jobs=jobs, counts=counts,
        status=status, company=company)


@bp.route("/<int:job_id>/retry", methods=["POST"])
@login_required
def retry(job_id):
    company = _require_manager()
    from app.services.job_queue import retry_job
    if retry_job(job_id, company_id=company.id):
        flash("ستتم إعادة محاولة المهمة الآن", "success")
    else:
        flash("المهمة غير موجودة أو لا يمكن إعادة محاولتها", "error")
    return redirect(url_for("background_jobs.index"))


@bp.route("/<int:job_id>/stop", methods=["POST"])
@login_required
def stop(job_id):
    company = _require_manager()
    from app.services.job_queue import stop_job
    if stop_job(job_id, company_id=company.id):
        flash("أُوقفت المهمة قبل تنفيذها", "success")
    else:
        flash("المهمة غير موجودة أو بدأ تنفيذها بالفعل", "error")
    return redirect(url_for("background_jobs.index"))


@bp.route("/<int:job_id>/download")
@login_required
def download(job_id):
    company = _require_manager()
    job = BackgroundJob.query.filter_by(
        id=job_id, company_id=company.id, status=JOB_DONE).first()
    if job is None or job.kind != "invoice_pdf":
        abort(404)
    result = job.result()
    stored = os.path.basename(result.get("stored_as") or "")
    path = os.path.join(current_app.instance_path, "job_results",
                        str(company.id), stored)
    if not stored or not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=True,
                     download_name=result.get("filename")
                     or "invoice.pdf",
                     mimetype="application/pdf")


@bp.route("/settings", methods=["POST"])
@login_required
def settings():
    company = _require_manager()
    company.background_queue_enabled = (
        request.form.get("background_queue_enabled") == "1")
    company.webp_enabled = request.form.get("webp_enabled") == "1"
    db.session.commit()
    flash("تم حفظ إعدادات الأداء", "success")
    return redirect(url_for("background_jobs.index"))
