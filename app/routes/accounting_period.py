"""MARSOUD-ACCOUNTING-PERIOD-CLOSE-01 (Abdelhamid 2026-12-17) —
إقفال الفترة المحاسبية: company screen to close/reopen the books.

Close needs journals.period_close; reopen is the narrower
journals.period_reopen (owner/admin). Both are manual financial
actions behind a confirmation guard + documented reason, enforced
again in services/accounting_period.py.
"""
from datetime import date, timedelta

from flask import (
    Blueprint, flash, g, redirect, render_template, request, url_for,
)
from flask_login import current_user, login_required

from app.models import AccountingPeriodLockLog
from app.services.accounting_period import (
    close_period, locked_through, pre_close_checklist, reopen_period,
    snapshot_balances,
)
from app.services.ledger import LedgerError
from app.services.permissions import has_permission, require_permission

bp = Blueprint("accounting_period", __name__)


def _parse_date(raw):
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


@bp.route("/")
@login_required
@require_permission("journals.period_close")
def index():
    cid = g.active_company.id
    lock = locked_through(cid)
    # Default proposal: end of last month (the usual close), or the
    # day after the current lock's month-end when already locked.
    today = date.today()
    default_through = today.replace(day=1) - timedelta(days=1)
    through = _parse_date(request.args.get("through")) or default_through
    if lock and through <= lock:
        through = default_through if default_through > lock else lock
    checklist = pre_close_checklist(cid, through)
    snapshot = snapshot_balances(cid, lock) if lock else None
    logs = (AccountingPeriodLockLog.query
            .filter_by(company_id=cid)
            .order_by(AccountingPeriodLockLog.created_at.desc(),
                      AccountingPeriodLockLog.id.desc())
            .limit(50).all())
    return render_template(
        "accounting_period/index.html",
        lock=lock, through=through, checklist=checklist,
        snapshot=snapshot, logs=logs,
        can_reopen=has_permission("journals.period_reopen"))


@bp.route("/close", methods=["POST"])
@login_required
@require_permission("journals.period_close")
def close():
    if request.form.get("confirm_close") != "1":
        flash("لم يُقفل شيء: أكّد الإقفال أولًا بعد مراجعة قائمة الفحص.",
              "warning")
        return redirect(url_for("accounting_period.index"))
    through = _parse_date(request.form.get("through"))
    try:
        log = close_period(
            g.active_company.id, through, current_user.id,
            request.form.get("reason", ""))
    except LedgerError as e:
        flash(str(e), "error")
        return redirect(url_for("accounting_period.index"))
    flash(f"أُقفلت الفترة حتى {log.locked_through_after.isoformat()} — "
          f"أي قيد بتاريخ داخلها مرفوض الآن، والعكس بتاريخ اليوم "
          f"يبقى مسموحًا.", "success")
    return redirect(url_for("accounting_period.index"))


@bp.route("/reopen", methods=["POST"])
@login_required
@require_permission("journals.period_reopen")
def reopen():
    if request.form.get("confirm_reopen") != "1":
        flash("لم يُفتح شيء: أكّد فتح الفترة أولًا.", "warning")
        return redirect(url_for("accounting_period.index"))
    raw = (request.form.get("new_through") or "").strip()
    new_through = _parse_date(raw) if raw else None
    if raw and new_through is None:
        flash("تاريخ القفل الجديد غير صالح.", "error")
        return redirect(url_for("accounting_period.index"))
    try:
        log = reopen_period(
            g.active_company.id, new_through, current_user.id,
            request.form.get("reason", ""))
    except LedgerError as e:
        flash(str(e), "error")
        return redirect(url_for("accounting_period.index"))
    if log.locked_through_after:
        flash(f"فُتحت الفترة جزئيًا — القفل الآن حتى "
              f"{log.locked_through_after.isoformat()}.", "success")
    else:
        flash("فُتحت الفترة بالكامل — لا قفل محاسبي الآن.", "success")
    return redirect(url_for("accounting_period.index"))
