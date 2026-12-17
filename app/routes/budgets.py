"""MARSOUD-BUDGETS-VARIANCE-01 (Abdelhamid 2026-12-17) — monthly
budgets per cost centre + variance (batch E, item 6).

Reached from the reports hub / cost-centres page (finance nav is at
the 6-link cap). Approval and edits of an approved budget pass the
confirm+reason guard, enforced again in services/budgets.py.
"""
from datetime import date

from flask import (
    Blueprint, flash, g, redirect, render_template, request, url_for,
)
from flask_login import current_user, login_required

from app import db
from app.services import budgets as svc
from app.services.permissions import has_permission, require_permission

bp = Blueprint("budgets", __name__)


def _period(args):
    today = date.today()
    try:
        year = int(args.get("year") or today.year)
    except (TypeError, ValueError):
        year = today.year
    try:
        month = int(args.get("month") or today.month)
    except (TypeError, ValueError):
        month = today.month
    if not (1 <= month <= 12):
        month = today.month
    if not (2000 <= year <= 2100):
        year = today.year
    return year, month


def _back(year, month):
    return redirect(url_for("budgets.index", year=year, month=month))


def _guard_fields():
    return (request.form.get("confirm_guard") == "1",
            request.form.get("reason", ""))


@bp.route("/")
@login_required
@require_permission("budgets.view")
def index():
    company = g.active_company
    year, month = _period(request.args)
    enabled = svc.budgets_enabled(company)
    report = svc.variance_report(company.id, year, month)
    if enabled:
        try:
            svc.maybe_notify_budget_overrun(company, year, month)
        except Exception:
            db.session.rollback()
    from app.models import Account, AccountType, CostCenter
    from app.models.budget import Budget
    centres = (CostCenter.query.filter_by(company_id=company.id)
               .filter(CostCenter.deleted_at.is_(None))
               .order_by(CostCenter.code).all())
    accounts = (Account.query.filter(
        Account.company_id == company.id,
        Account.type.in_([AccountType.EXPENSE, AccountType.REVENUE]))
        .order_by(Account.code).all())
    budgets_list = (Budget.query.filter_by(company_id=company.id)
                    .order_by(Budget.year.desc(), Budget.month.desc())
                    .limit(24).all())
    return render_template(
        "budgets/index.html", report=report, year=year, month=month,
        enabled=enabled, centres=centres, accounts=accounts,
        budgets_list=budgets_list,
        can_manage=has_permission("budgets.manage"),
        threshold_pct=int(getattr(
            company, "budget_alert_threshold_pct", 90) or 90))


@bp.route("/create", methods=["POST"])
@login_required
@require_permission("budgets.manage")
def create():
    year, month = _period(request.form)
    if not svc.budgets_enabled(g.active_company):
        flash("الموازنات موقوفة لهذه الشركة من إدارة المنصة.", "error")
        return _back(year, month)
    try:
        svc.create_budget(g.active_company.id, year, month,
                          actor_id=current_user.id,
                          notes=request.form.get("notes") or None)
        flash(f"أُنشئت موازنة {month:02d}/{year} كمسودة.", "success")
    except svc.BudgetError as e:
        flash(str(e), "error")
    return _back(year, month)


@bp.route("/<int:budget_id>/lines", methods=["POST"])
@login_required
@require_permission("budgets.manage")
def line_upsert(budget_id):
    from app.models.budget import Budget
    budget = Budget.query.filter_by(
        id=budget_id, company_id=g.active_company.id).first()
    if not budget:
        flash("الموازنة غير موجودة.", "error")
        return redirect(url_for("budgets.index"))
    confirm, reason = _guard_fields()
    line_id = request.form.get("line_id", type=int)
    try:
        svc.upsert_line(
            budget,
            cost_center_id=request.form.get("cost_center_id", type=int),
            account_id=request.form.get("account_id", type=int) or None,
            line_type=request.form.get("line_type") or "EXPENSE",
            planned_amount=request.form.get("planned_amount"),
            actor_id=current_user.id,
            note=request.form.get("note") or None,
            line_id=line_id, confirm=confirm, reason=reason)
        flash("حُفظ بند الموازنة.", "success")
    except svc.BudgetError as e:
        flash(str(e), "error")
    return _back(budget.year, budget.month)


@bp.route("/<int:budget_id>/lines/<int:line_id>/delete",
          methods=["POST"])
@login_required
@require_permission("budgets.manage")
def line_delete(budget_id, line_id):
    from app.models.budget import Budget
    budget = Budget.query.filter_by(
        id=budget_id, company_id=g.active_company.id).first()
    if not budget:
        flash("الموازنة غير موجودة.", "error")
        return redirect(url_for("budgets.index"))
    confirm, reason = _guard_fields()
    try:
        svc.delete_line(budget, line_id, actor_id=current_user.id,
                        confirm=confirm, reason=reason)
        flash("حُذف بند الموازنة.", "success")
    except svc.BudgetError as e:
        flash(str(e), "error")
    return _back(budget.year, budget.month)


@bp.route("/<int:budget_id>/approve", methods=["POST"])
@login_required
@require_permission("budgets.manage")
def approve(budget_id):
    from app.models.budget import Budget
    budget = Budget.query.filter_by(
        id=budget_id, company_id=g.active_company.id).first()
    if not budget:
        flash("الموازنة غير موجودة.", "error")
        return redirect(url_for("budgets.index"))
    confirm, reason = _guard_fields()
    try:
        svc.approve_budget(budget, actor_id=current_user.id,
                           confirm=confirm, reason=reason)
        flash(f"اعتُمدت موازنة {budget.period_label_ar}.", "success")
        try:
            svc.maybe_notify_budget_overrun(
                g.active_company, budget.year, budget.month)
        except Exception:
            db.session.rollback()
    except svc.BudgetError as e:
        flash(str(e), "error")
    return _back(budget.year, budget.month)


@bp.route("/<int:budget_id>/reopen", methods=["POST"])
@login_required
@require_permission("budgets.manage")
def reopen(budget_id):
    from app.models.budget import Budget
    budget = Budget.query.filter_by(
        id=budget_id, company_id=g.active_company.id).first()
    if not budget:
        flash("الموازنة غير موجودة.", "error")
        return redirect(url_for("budgets.index"))
    confirm, reason = _guard_fields()
    try:
        svc.reopen_budget(budget, actor_id=current_user.id,
                          confirm=confirm, reason=reason)
        flash("أُعيدت الموازنة مسودة (سجل الاعتماد محفوظ).", "success")
    except svc.BudgetError as e:
        flash(str(e), "error")
    return _back(budget.year, budget.month)


@bp.route("/<int:budget_id>/copy", methods=["POST"])
@login_required
@require_permission("budgets.manage")
def copy_month(budget_id):
    from app.models.budget import Budget
    budget = Budget.query.filter_by(
        id=budget_id, company_id=g.active_company.id).first()
    if not budget:
        flash("الموازنة غير موجودة.", "error")
        return redirect(url_for("budgets.index"))
    year, month = _period(request.form)
    try:
        target = svc.copy_budget(budget, year, month,
                                 actor_id=current_user.id)
        flash(f"نُسخت الموازنة إلى {target.period_label_ar} كمسودة.",
              "success")
        return _back(target.year, target.month)
    except svc.BudgetError as e:
        flash(str(e), "error")
        return _back(budget.year, budget.month)


@bp.route("/copy-year", methods=["POST"])
@login_required
@require_permission("budgets.manage")
def copy_year():
    try:
        source_year = int(request.form.get("source_year"))
        target_year = int(request.form.get("target_year"))
    except (TypeError, ValueError):
        flash("سنوات النسخ غير صالحة.", "error")
        return redirect(url_for("budgets.index"))
    result = svc.copy_budget_year(
        g.active_company.id, source_year, target_year,
        actor_id=current_user.id)
    flash(f"نُسخت {len(result['created'])} موازنة شهرية إلى "
          f"{target_year} كمسودات"
          + (f"، وتُخطّيت {len(result['skipped'])} موجودة أصلًا."
             if result["skipped"] else "."),
          "success" if result["created"] else "warning")
    return _back(target_year, result["created"][0]
                 if result["created"] else 1)


@bp.route("/settings", methods=["POST"])
@login_required
@require_permission("budgets.manage")
def settings():
    try:
        pct = int(request.form.get("budget_alert_threshold_pct"))
    except (TypeError, ValueError):
        pct = 0
    if not (1 <= pct <= 500):
        flash("نسبة تنبيه التجاوز يجب أن تكون بين 1 و500%.", "error")
    else:
        g.active_company.budget_alert_threshold_pct = pct
        db.session.commit()
        flash(f"حُفظ حد تنبيه تجاوز الموازنة: {pct}%.", "success")
    year, month = _period(request.form)
    return _back(year, month)


@bp.route("/drill-down")
@login_required
@require_permission("budgets.view")
def drill_down():
    year, month = _period(request.args)
    cc_id = request.args.get("cost_center_id", type=int)
    account_id = request.args.get("account_id", type=int)
    line_type = request.args.get("line_type")
    ytd = request.args.get("ytd") == "1"
    lines = svc.drill_down(g.active_company.id, year, month,
                           cost_center_id=cc_id,
                           account_id=account_id,
                           line_type=line_type, ytd=ytd)
    from app.models import CostCenter
    centre = (db.session.get(CostCenter, cc_id)
              if cc_id and db.session.get(CostCenter, cc_id)
              and db.session.get(CostCenter, cc_id).company_id
              == g.active_company.id else None)
    return render_template(
        "budgets/drill_down.html", lines=lines, year=year, month=month,
        centre=centre, line_type=line_type, ytd=ytd,
        total=round(sum(l["amount"] for l in lines), 2))
