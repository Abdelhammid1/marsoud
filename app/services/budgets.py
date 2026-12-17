"""MARSOUD-BUDGETS-VARIANCE-01 (Abdelhamid 2026-12-17) — monthly
budgets per cost centre + variance reporting (batch E, item 6).

Rules that matter:
- Planned amounts are base-currency. Actuals read journal lines'
  *_base columns ONLY (the old cost-centre report summed raw
  debit/credit and mixed currencies — fixed here).
- Approval, reopening and ANY edit of an approved budget pass a
  server-side guard: explicit confirmation + a documented reason,
  recorded in budget_events. Draft edits are free.
- A budget line is per cost centre, optionally per account, typed
  EXPENSE/REVENUE. Mixing centre-total and account-level lines for
  the same centre+type in one budget is refused (planned would
  double-count).
- Overrun bells are internal only (no email/WhatsApp), deduped per
  line per threshold level in budget_alert_logs.
"""
from calendar import monthrange
from datetime import date, datetime

from app import db


class BudgetError(Exception):
    """Arabic, user-facing refusal."""


def budgets_enabled(company):
    """Platform kill switch the company cannot override."""
    return not bool(getattr(company, "budgets_superadmin_disabled",
                            False))


def _guard(confirm, reason, what):
    if not confirm:
        raise BudgetError(
            f"{what} يحتاج تأكيدًا صريحًا — فعّل مربع التأكيد أولًا.")
    if not (reason or "").strip():
        raise BudgetError(f"{what} يحتاج سببًا موثقًا.")


def _event(budget, action, reason, actor_id):
    from app.models.budget import BudgetEvent
    db.session.add(BudgetEvent(
        budget_id=budget.id, company_id=budget.company_id,
        action=action, reason=(reason or "").strip() or None,
        actor_id=actor_id))


def get_budget(company_id, year, month):
    from app.models.budget import Budget
    return Budget.query.filter_by(
        company_id=company_id, year=int(year), month=int(month)).first()


def create_budget(company_id, year, month, actor_id=None, notes=None):
    from app.models.budget import Budget, BUDGET_DRAFT
    year, month = int(year), int(month)
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        raise BudgetError("فترة موازنة غير صالحة (شهر 1–12).")
    if get_budget(company_id, year, month):
        raise BudgetError(
            f"موازنة {month:02d}/{year} موجودة بالفعل لهذه الشركة.")
    budget = Budget(company_id=company_id, year=year, month=month,
                    status=BUDGET_DRAFT, notes=notes,
                    created_by_id=actor_id)
    db.session.add(budget)
    db.session.flush()
    _event(budget, "create", None, actor_id)
    db.session.commit()
    return budget


def _validate_line(company_id, budget, cost_center_id, account_id,
                   line_type, planned_amount, exclude_line_id=None):
    from app.models import Account, AccountType, CostCenter
    from app.models.budget import BUDGET_LINE_TYPES, BudgetLine
    if line_type not in BUDGET_LINE_TYPES:
        raise BudgetError("نوع بند الموازنة يجب أن يكون مصروفًا أو إيرادًا.")
    try:
        amount = round(float(planned_amount), 2)
    except (TypeError, ValueError):
        raise BudgetError("المبلغ المخطط غير صالح.")
    if amount < 0:
        raise BudgetError("المبلغ المخطط لا يمكن أن يكون سالبًا.")
    cc = db.session.get(CostCenter, int(cost_center_id or 0))
    if not cc or cc.company_id != company_id or cc.deleted_at:
        raise BudgetError("مركز التكلفة غير موجود أو لا ينتمي للشركة.")
    account = None
    if account_id:
        account = db.session.get(Account, int(account_id))
        if not account or account.company_id != company_id:
            raise BudgetError("الحساب غير موجود أو لا ينتمي للشركة.")
        want = (AccountType.EXPENSE if line_type == "EXPENSE"
                else AccountType.REVENUE)
        if account.type != want:
            raise BudgetError(
                "نوع الحساب لا يطابق نوع بند الموازنة "
                "(مصروف/إيراد).")
    siblings = BudgetLine.query.filter_by(
        budget_id=budget.id, cost_center_id=cc.id,
        line_type=line_type).all()
    for sib in siblings:
        if exclude_line_id and sib.id == exclude_line_id:
            continue
        if (sib.account_id or None) == (account.id if account else None):
            raise BudgetError(
                "يوجد بند موازنة لنفس مركز التكلفة والحساب والنوع "
                "بالفعل — عدّله بدل إضافة بند مكرر.")
        if bool(sib.account_id) != bool(account):
            raise BudgetError(
                "لا يمكن خلط بند إجمالي لمركز التكلفة مع بنود على "
                "مستوى الحساب لنفس المركز والنوع في موازنة واحدة "
                "(المخطط سيُحسب مرتين). اختر مستوى واحدًا.")
    return cc, account, amount


def upsert_line(budget, cost_center_id, account_id, line_type,
                planned_amount, actor_id=None, note=None,
                line_id=None, confirm=False, reason=None):
    """Add or edit a line. Editing an APPROVED budget is guarded."""
    from app.models.budget import BudgetLine
    if budget.is_approved:
        _guard(confirm, reason, "تعديل موازنة معتمدة")
    cc, account, amount = _validate_line(
        budget.company_id, budget, cost_center_id, account_id,
        line_type, planned_amount, exclude_line_id=line_id)
    if line_id:
        line = BudgetLine.query.filter_by(
            id=int(line_id), budget_id=budget.id,
            company_id=budget.company_id).first()
        if not line:
            raise BudgetError("بند الموازنة غير موجود.")
        line.cost_center_id = cc.id
        line.account_id = account.id if account else None
        line.line_type = line_type
        line.planned_amount = amount
        line.note = note
        action = "line_edit"
    else:
        line = BudgetLine(
            budget_id=budget.id, company_id=budget.company_id,
            cost_center_id=cc.id,
            account_id=account.id if account else None,
            line_type=line_type, planned_amount=amount, note=note)
        db.session.add(line)
        action = "line_add"
    db.session.flush()
    if budget.is_approved:
        _event(budget, action, reason, actor_id)
    db.session.commit()
    return line


def delete_line(budget, line_id, actor_id=None, confirm=False,
                reason=None):
    from app.models.budget import BudgetLine
    if budget.is_approved:
        _guard(confirm, reason, "حذف بند من موازنة معتمدة")
    line = BudgetLine.query.filter_by(
        id=int(line_id), budget_id=budget.id,
        company_id=budget.company_id).first()
    if not line:
        raise BudgetError("بند الموازنة غير موجود.")
    db.session.delete(line)
    if budget.is_approved:
        _event(budget, "line_delete", reason, actor_id)
    db.session.commit()


def approve_budget(budget, actor_id=None, confirm=False, reason=None):
    _guard(confirm, reason, "اعتماد الموازنة")
    if budget.is_approved:
        raise BudgetError("الموازنة معتمدة بالفعل.")
    if not budget.lines:
        raise BudgetError("لا يمكن اعتماد موازنة بلا بنود.")
    from app.models.budget import BUDGET_APPROVED
    budget.status = BUDGET_APPROVED
    budget.approved_by_id = actor_id
    budget.approved_at = datetime.utcnow()
    budget.approval_reason = reason.strip()
    _event(budget, "approve", reason, actor_id)
    db.session.commit()
    return budget


def reopen_budget(budget, actor_id=None, confirm=False, reason=None):
    """Approved → draft (guarded; the approval trail stays)."""
    _guard(confirm, reason, "إعادة فتح موازنة معتمدة")
    if not budget.is_approved:
        raise BudgetError("الموازنة ليست معتمدة.")
    from app.models.budget import BUDGET_DRAFT
    budget.status = BUDGET_DRAFT
    _event(budget, "reopen", reason, actor_id)
    db.session.commit()
    return budget


def copy_budget(source, target_year, target_month, actor_id=None):
    """Copy one month's lines into a new DRAFT budget."""
    target = create_budget(source.company_id, target_year,
                           target_month, actor_id=actor_id,
                           notes=f"منسوخة من {source.period_label_ar}")
    from app.models.budget import BudgetLine
    for ln in source.lines:
        db.session.add(BudgetLine(
            budget_id=target.id, company_id=source.company_id,
            cost_center_id=ln.cost_center_id,
            account_id=ln.account_id, line_type=ln.line_type,
            planned_amount=ln.planned_amount, note=ln.note))
    _event(target, "copy", f"نسخ من موازنة {source.period_label_ar}",
           actor_id)
    db.session.commit()
    return target


def copy_budget_year(company_id, source_year, target_year,
                     actor_id=None):
    """Copy every existing month of source_year into target_year as
    drafts; months that already exist in the target are skipped."""
    from app.models.budget import Budget
    created, skipped = [], []
    sources = (Budget.query.filter_by(company_id=company_id,
                                      year=int(source_year))
               .order_by(Budget.month).all())
    for src in sources:
        if get_budget(company_id, target_year, src.month):
            skipped.append(src.month)
            continue
        copy_budget(src, target_year, src.month, actor_id=actor_id)
        created.append(src.month)
    return {"created": created, "skipped": skipped}


# ─── Actuals + variance ─────────────────────────────────────────────

def _actuals(company_id, start, end):
    """{(cc_id|None, account_id, 'EXPENSE'|'REVENUE'): amount_base}
    plus per-centre totals. Active entries only, *_base only."""
    from app.models import Account, AccountType, JournalEntry, JournalLine
    rows = (db.session.query(JournalLine, Account, JournalEntry)
            .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
            .join(Account, JournalLine.account_id == Account.id)
            .filter(JournalEntry.company_id == company_id,
                    JournalEntry.date >= start,
                    JournalEntry.date <= end,
                    JournalEntry.is_active.is_(True),
                    Account.type.in_([AccountType.EXPENSE,
                                      AccountType.REVENUE]))
            .all())
    by_account, by_centre = {}, {}
    for line, acc, _entry in rows:
        if acc.type == AccountType.EXPENSE:
            kind = "EXPENSE"
            amount = (float(line.debit_base or 0)
                      - float(line.credit_base or 0))
        else:
            kind = "REVENUE"
            amount = (float(line.credit_base or 0)
                      - float(line.debit_base or 0))
        cc_id = line.cost_center_id or None
        by_account[(cc_id, acc.id, kind)] = (
            by_account.get((cc_id, acc.id, kind), 0.0) + amount)
        by_centre[(cc_id, kind)] = (
            by_centre.get((cc_id, kind), 0.0) + amount)
    return by_account, by_centre


def _month_bounds(year, month):
    return (date(year, month, 1),
            date(year, month, monthrange(year, month)[1]))


def _pct(actual, planned):
    if not planned:
        return None
    return round(actual / planned * 100.0, 1)


def variance_report(company_id, year, month):
    """Planned / actual / variance / consumption for one month,
    with YTD columns and unclassified revenue+expense.

    Planned comes from the month's budget (draft shown but flagged;
    alerts only fire on approved). YTD planned sums APPROVED budgets
    Jan..month. Actual-only centres appear with planned 0 so spend
    without a budget is never hidden.
    """
    from app.models import Account, CostCenter
    from app.models.budget import Budget
    year, month = int(year), int(month)
    start, end = _month_bounds(year, month)
    budget = get_budget(company_id, year, month)
    by_account, by_centre = _actuals(company_id, start, end)
    ytd_by_account, ytd_by_centre = _actuals(
        company_id, date(year, 1, 1), end)

    # YTD planned: approved budgets Jan..month, keyed like lines.
    ytd_planned = {}
    approved = (Budget.query.filter(
        Budget.company_id == company_id, Budget.year == year,
        Budget.month <= month, Budget.status == "APPROVED").all())
    for b in approved:
        for ln in b.lines:
            key = (ln.cost_center_id, ln.account_id, ln.line_type)
            ytd_planned[key] = (ytd_planned.get(key, 0.0)
                                + float(ln.planned_amount or 0))

    cc_names = {cc.id: (cc.code, cc.name_ar or cc.name)
                for cc in CostCenter.query.filter_by(
                    company_id=company_id).all()}
    acc_names = {a.id: (a.code, a.name_ar or a.name)
                 for a in Account.query.filter_by(
                     company_id=company_id).all()}

    rows, covered_centres = [], set()
    if budget:
        for ln in budget.lines:
            if ln.account_id:
                actual = by_account.get(
                    (ln.cost_center_id, ln.account_id, ln.line_type), 0.0)
                ytd_actual = ytd_by_account.get(
                    (ln.cost_center_id, ln.account_id, ln.line_type), 0.0)
            else:
                actual = by_centre.get(
                    (ln.cost_center_id, ln.line_type), 0.0)
                ytd_actual = ytd_by_centre.get(
                    (ln.cost_center_id, ln.line_type), 0.0)
                covered_centres.add((ln.cost_center_id, ln.line_type))
            planned = float(ln.planned_amount or 0)
            ytd_plan = ytd_planned.get(
                (ln.cost_center_id, ln.account_id, ln.line_type), 0.0)
            code, name = cc_names.get(ln.cost_center_id, ("", ""))
            acc_code, acc_name = acc_names.get(ln.account_id, (None, None))
            rows.append({
                "line_id": ln.id, "cost_center_id": ln.cost_center_id,
                "code": code, "name": name,
                "account_id": ln.account_id,
                "account_code": acc_code, "account_name": acc_name,
                "line_type": ln.line_type,
                "planned": round(planned, 2),
                "actual": round(actual, 2),
                "variance": round(planned - actual, 2),
                "consumption_pct": _pct(actual, planned),
                "ytd_planned": round(ytd_plan, 2),
                "ytd_actual": round(ytd_actual, 2),
                "ytd_variance": round(ytd_plan - ytd_actual, 2),
                "ytd_consumption_pct": _pct(ytd_actual, ytd_plan),
                "has_budget": True,
            })

    # Actual-only centres (spend/revenue with no budget line).
    budgeted_centres = {(r["cost_center_id"], r["line_type"])
                        for r in rows}
    for (cc_id, kind), amount in sorted(
            by_centre.items(), key=lambda kv: (kv[0][0] is None,
                                               kv[0][0] or 0, kv[0][1])):
        if cc_id is None or (cc_id, kind) in budgeted_centres:
            continue
        if abs(amount) < 0.005:
            continue
        code, name = cc_names.get(cc_id, ("", ""))
        ytd_actual = ytd_by_centre.get((cc_id, kind), 0.0)
        rows.append({
            "line_id": None, "cost_center_id": cc_id, "code": code,
            "name": name, "account_id": None, "account_code": None,
            "account_name": None, "line_type": kind,
            "planned": 0.0, "actual": round(amount, 2),
            "variance": round(-amount, 2), "consumption_pct": None,
            "ytd_planned": 0.0, "ytd_actual": round(ytd_actual, 2),
            "ytd_variance": round(-ytd_actual, 2),
            "ytd_consumption_pct": None, "has_budget": False,
        })

    unclassified = {
        "expense": round(by_centre.get((None, "EXPENSE"), 0.0), 2),
        "revenue": round(by_centre.get((None, "REVENUE"), 0.0), 2),
        "ytd_expense": round(
            ytd_by_centre.get((None, "EXPENSE"), 0.0), 2),
        "ytd_revenue": round(
            ytd_by_centre.get((None, "REVENUE"), 0.0), 2),
    }
    totals = {}
    for kind in ("EXPENSE", "REVENUE"):
        planned = sum(r["planned"] for r in rows
                      if r["line_type"] == kind and r["has_budget"])
        classified = sum(v for (cc_id, k), v in by_centre.items()
                         if k == kind and cc_id is not None)
        unclass = by_centre.get((None, kind), 0.0)
        totals[kind.lower()] = {
            "planned": round(planned, 2),
            "classified_actual": round(classified, 2),
            "unclassified_actual": round(unclass, 2),
            "actual": round(classified + unclass, 2),
            "variance": round(planned - classified, 2),
            "consumption_pct": _pct(classified, planned),
        }
    return {
        "year": year, "month": month, "start": start, "end": end,
        "budget": budget,
        "budget_status": budget.status if budget else None,
        "rows": rows, "unclassified": unclassified, "totals": totals,
    }


def drill_down(company_id, year, month, cost_center_id=None,
               account_id=None, line_type=None, ytd=False):
    """Journal lines behind one variance cell (base amounts)."""
    from app.models import Account, AccountType, JournalEntry, JournalLine
    year, month = int(year), int(month)
    start, end = _month_bounds(year, month)
    if ytd:
        start = date(year, 1, 1)
    q = (db.session.query(JournalLine, Account, JournalEntry)
         .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
         .join(Account, JournalLine.account_id == Account.id)
         .filter(JournalEntry.company_id == company_id,
                 JournalEntry.date >= start,
                 JournalEntry.date <= end,
                 JournalEntry.is_active.is_(True),
                 Account.type.in_([AccountType.EXPENSE,
                                   AccountType.REVENUE])))
    if cost_center_id:
        q = q.filter(JournalLine.cost_center_id == int(cost_center_id))
    else:
        q = q.filter(JournalLine.cost_center_id.is_(None))
    if account_id:
        q = q.filter(JournalLine.account_id == int(account_id))
    if line_type in ("EXPENSE", "REVENUE"):
        q = q.filter(Account.type == (
            AccountType.EXPENSE if line_type == "EXPENSE"
            else AccountType.REVENUE))
    out = []
    for line, acc, entry in q.order_by(JournalEntry.date,
                                       JournalEntry.id).all():
        if acc.type == AccountType.EXPENSE:
            amount = (float(line.debit_base or 0)
                      - float(line.credit_base or 0))
        else:
            amount = (float(line.credit_base or 0)
                      - float(line.debit_base or 0))
        out.append({
            "entry_id": entry.id, "number": entry.number,
            "date": entry.date, "description": entry.description,
            "account_code": acc.code,
            "account_name": acc.name_ar or acc.name,
            "memo": line.memo, "amount": round(amount, 2),
            "currency": entry.currency,
        })
    return out


def cost_center_pl_report(company_id, start, end):
    """The /reports/cost-centers P&L, moved out of the route and
    fixed to *_base with unclassified revenue AND expense."""
    from app.models import CostCenter
    _by_account, by_centre = _actuals(company_id, start, end)
    cc_names = {cc.id: (cc.code, cc.name_ar or cc.name)
                for cc in CostCenter.query.filter_by(
                    company_id=company_id).all()}
    rows = []
    for cc_id in sorted({k[0] for k in by_centre if k[0] is not None}):
        revenue = by_centre.get((cc_id, "REVENUE"), 0.0)
        expense = by_centre.get((cc_id, "EXPENSE"), 0.0)
        code, name = cc_names.get(cc_id, ("", ""))
        rows.append({
            "cost_center_id": cc_id, "code": code, "name": name,
            "revenue": round(revenue, 2), "expense": round(expense, 2),
            "net": round(revenue - expense, 2),
        })
    rows.sort(key=lambda r: -r["expense"])
    classified_expense = sum(r["expense"] for r in rows)
    classified_revenue = sum(r["revenue"] for r in rows)
    unclass_expense = by_centre.get((None, "EXPENSE"), 0.0)
    unclass_revenue = by_centre.get((None, "REVENUE"), 0.0)
    totals = {
        "expense": round(classified_expense, 2),
        "revenue": round(classified_revenue, 2),
        "net": round(classified_revenue - classified_expense, 2),
        "total_company_expense": round(
            classified_expense + unclass_expense, 2),
        "total_company_revenue": round(
            classified_revenue + unclass_revenue, 2),
        "unclassified": round(unclass_expense, 2),
        "unclassified_expense": round(unclass_expense, 2),
        "unclassified_revenue": round(unclass_revenue, 2),
    }
    return {"rows": rows, "totals": totals}


# ─── Payroll allocation ─────────────────────────────────────────────

def employee_cost_center(employee):
    """Derive an employee's cost centre from their department: the
    active centre linked to that department, if one exists. None =
    unclassified (shown as such in reports, never guessed)."""
    dept_id = getattr(employee, "department_id", None)
    if not dept_id:
        return None
    from app.models import CostCenter
    return (CostCenter.query.filter(
        CostCenter.company_id == employee.company_id,
        CostCenter.linked_department_id == dept_id,
        CostCenter.is_active.is_(True),
        CostCenter.deleted_at.is_(None))
        .order_by(CostCenter.id).first())


# ─── Overrun alerts ─────────────────────────────────────────────────

def maybe_notify_budget_overrun(company, year=None, month=None):
    """Bell owner/admin/accountant when an APPROVED budget line's
    consumption reaches the company threshold. Deduped per line per
    threshold level. Internal only. Returns bells created."""
    if not budgets_enabled(company):
        return 0
    today = date.today()
    year = int(year or today.year)
    month = int(month or today.month)
    budget = get_budget(company.id, year, month)
    if not budget or not budget.is_approved:
        return 0
    threshold = int(getattr(company, "budget_alert_threshold_pct", 90)
                    or 90)
    report = variance_report(company.id, year, month)
    from app.models.budget import BudgetAlertLog
    from app.models.opsflow_extras import NotificationKind
    from app.models.user import user_companies
    from app.services.opsflow_extras import notify
    created = 0
    for row in report["rows"]:
        pct = row["consumption_pct"]
        if not row["has_budget"] or pct is None or pct < threshold:
            continue
        account_key = str(row["account_id"]) if row["account_id"] else ""
        exists = BudgetAlertLog.query.filter_by(
            company_id=company.id, budget_id=budget.id,
            cost_center_id=row["cost_center_id"],
            account_key=account_key, line_type=row["line_type"],
            threshold_pct=threshold).first()
        if exists:
            continue
        db.session.add(BudgetAlertLog(
            company_id=company.id, budget_id=budget.id,
            cost_center_id=row["cost_center_id"],
            account_key=account_key, line_type=row["line_type"],
            threshold_pct=threshold, consumption_pct=pct))
        db.session.commit()  # claim the dedup slot before ringing
        recipients = db.session.execute(
            user_companies.select().where(
                user_companies.c.company_id == company.id,
                user_companies.c.role.in_(
                    ("owner", "admin", "accountant")))).fetchall()
        kind_ar = "مصروفات" if row["line_type"] == "EXPENSE" else "إيرادات"
        for rec in recipients:
            notify(
                rec.user_id, company_id=company.id,
                kind=NotificationKind.BUDGET_OVERRUN,
                title="⚠ تجاوز موازنة مركز تكلفة",
                body=(f"موازنة {budget.period_label_ar}: {kind_ar} مركز "
                      f"«{row['name']}» وصلت {pct:.1f}% من المخطط "
                      f"({row['actual']:,.2f} من {row['planned']:,.2f}) "
                      f"— حد التنبيه {threshold}%. راجع تقرير الانحراف."),
                link_url=(f"/budgets/?year={year}&month={month}"))
            created += 1
    return created


def process_budget_alerts():
    """Cron entry: current-month overrun check for every company
    with an approved budget. Internal bells only."""
    from app.models import Company
    from app.models.budget import Budget
    today = date.today()
    company_ids = [r[0] for r in db.session.query(Budget.company_id)
                   .filter(Budget.year == today.year,
                           Budget.month == today.month,
                           Budget.status == "APPROVED")
                   .distinct().all()]
    total = 0
    for cid in company_ids:
        company = db.session.get(Company, cid)
        if company and company.deleted_at is None:
            try:
                total += maybe_notify_budget_overrun(company)
            except Exception:
                db.session.rollback()
    return {"companies_checked": len(company_ids), "bells": total}


# ─── Superadmin ─────────────────────────────────────────────────────

def superadmin_overview():
    """Per company: approved budgets, latest approved period and its
    highest line consumption, kill-switch state."""
    from app.models import Company
    from app.models.budget import Budget
    rows = []
    for co in (Company.query.filter(Company.deleted_at.is_(None))
               .order_by(Company.id).all()):
        approved = (Budget.query.filter_by(
            company_id=co.id, status="APPROVED")
            .order_by(Budget.year.desc(), Budget.month.desc()).all())
        highest = None
        latest = approved[0] if approved else None
        if latest:
            report = variance_report(co.id, latest.year, latest.month)
            for r in report["rows"]:
                if r["has_budget"] and r["consumption_pct"] is not None:
                    if highest is None or (
                            r["consumption_pct"]
                            > highest["consumption_pct"]):
                        highest = {
                            "name": r["name"],
                            "line_type": r["line_type"],
                            "consumption_pct": r["consumption_pct"],
                            "planned": r["planned"],
                            "actual": r["actual"],
                        }
        rows.append({
            "company": co,
            "approved_count": len(approved),
            "latest_period": (latest.period_label_ar if latest
                              else None),
            "highest": highest,
            "threshold_pct": int(getattr(
                co, "budget_alert_threshold_pct", 90) or 90),
            "superadmin_disabled": bool(getattr(
                co, "budgets_superadmin_disabled", False)),
        })
    rows.sort(key=lambda r: (-(r["highest"]["consumption_pct"]
                               if r["highest"] else -1),
                             r["company"].id))
    return rows
