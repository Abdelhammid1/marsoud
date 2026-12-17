"""MARSOUD-ACCOUNTING-PERIOD-CLOSE-01 (Abdelhamid 2026-12-17) —
accounting period close service (إقفال الفترة المحاسبية).

One lock per company: ``Company.accounting_locked_through``. NULL (the
default for every existing company) means no lock and zero behaviour
change anywhere. When set, any journal dated on/before that date is
refused centrally in ``services/ledger.py:post_journal`` — the single
posting choke point — and pause/reactivate of an entry inside the
locked window is refused in ``services/journals.py`` (it would rewrite
a closed period's reports with no journal at all). Reversals stay
allowed: ``reverse_journal`` posts dated today, and a close date must
be strictly before today (company tz), so today is never locked.

Close/reopen are manual financial actions: both need a documented
reason, reopen is the narrower permission (owner/admin), and every
action writes an ``AccountingPeriodLockLog`` row. Close also stores a
trial-balance snapshot as of the locked date.
"""
import json
from datetime import date, datetime

from app import db
from app.services.ledger import LedgerError


def _as_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value.strip())
    return value


def locked_through(company_id):
    """The company's lock date or None (never locked / unknown company)."""
    from app.models import Company
    company = db.session.get(Company, company_id)
    if company is None:
        return None
    return _as_date(getattr(company, "accounting_locked_through", None))


def is_locked(company_id, entry_date):
    lock = locked_through(company_id)
    d = _as_date(entry_date)
    return bool(lock and d and d <= lock)


def assert_date_open(company_id, entry_date, what="القيد"):
    """Raise LedgerError (Arabic, actionable) if entry_date is locked.

    Called centrally from post_journal and as a pre-check in services
    that mutate state before posting (invoice send / payment, vendor
    bill, payroll, recurring materialisation) so a locked date fails
    cleanly before any partial operation.
    """
    lock = locked_through(company_id)
    if not lock:
        return
    d = _as_date(entry_date) or date.today()
    if d <= lock:
        raise LedgerError(
            f"الفترة المحاسبية مقفلة حتى {lock.isoformat()} — لا يمكن "
            f"ترحيل {what} بتاريخ {d.isoformat()} داخل فترة مقفلة. "
            f"استخدم تاريخًا بعد {lock.isoformat()}، أو افتح الفترة "
            f"من شاشة إقفال الفترة بصلاحية الفتح وسبب موثق.")


def assert_period_open(company_id, period_start, what="العملية"):
    """Payroll-style guard: the operation belongs to a period starting
    at period_start even though its journal is dated today. Refuse if
    any part of that period is locked (lock >= period_start)."""
    lock = locked_through(company_id)
    if not lock:
        return
    start = _as_date(period_start)
    if start and lock >= start:
        raise LedgerError(
            f"الفترة المحاسبية مقفلة حتى {lock.isoformat()} — لا يمكن "
            f"تنفيذ {what} عن فترة تبدأ {start.isoformat()} داخل "
            f"فترة مقفلة. افتح الفترة بصلاحية الفتح وسبب موثق أولًا.")


def snapshot_balances(company_id, through):
    """Trial-balance snapshot as of `through` (active entries only,
    base-currency amounts). Per-account own postings — no rollup, so
    Σdebit == Σcredit is the real invariant."""
    from app.models import Account, JournalEntry, JournalLine
    rows = (
        db.session.query(
            Account.code, Account.name_ar, Account.name,
            db.func.coalesce(db.func.sum(JournalLine.debit_base), 0),
            db.func.coalesce(db.func.sum(JournalLine.credit_base), 0),
        )
        .join(JournalLine, JournalLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.is_active.is_(True),
            JournalEntry.date <= through,
        )
        .group_by(Account.id, Account.code, Account.name_ar, Account.name)
        .order_by(Account.code)
        .all()
    )
    accounts = []
    total_debit = 0.0
    total_credit = 0.0
    for code, name_ar, name, debit, credit in rows:
        debit = round(float(debit or 0), 4)
        credit = round(float(credit or 0), 4)
        if abs(debit) < 0.0001 and abs(credit) < 0.0001:
            continue
        total_debit += debit
        total_credit += credit
        accounts.append({
            "code": code, "name": name_ar or name,
            "debit_base": debit, "credit_base": credit,
            "balance": round(debit - credit, 4),
        })
    total_debit = round(total_debit, 4)
    total_credit = round(total_credit, 4)
    return {
        "as_of": through.isoformat(),
        "total_debit_base": total_debit,
        "total_credit_base": total_credit,
        "balanced": abs(total_debit - total_credit) < 0.01,
        "accounts": accounts,
    }


def pre_close_checklist(company_id, through):
    """What a human should see before closing through `through`.
    `blocking` items refuse the close; the rest are warnings the
    confirmation guard makes the user acknowledge."""
    from app.models import (
        Invoice, InvoiceStatus, JournalEntry, JournalLine,
        VendorBill, VendorBillStatus,
    )
    through = _as_date(through)

    # Unbalanced active entries inside the window (should be impossible
    # via post_journal, but legacy/manual rows must not be frozen in).
    unbalanced = 0
    sums = (
        db.session.query(
            JournalEntry.id,
            db.func.coalesce(db.func.sum(JournalLine.debit_base), 0),
            db.func.coalesce(db.func.sum(JournalLine.credit_base), 0),
        )
        .outerjoin(JournalLine, JournalLine.entry_id == JournalEntry.id)
        .filter(
            JournalEntry.company_id == company_id,
            JournalEntry.is_active.is_(True),
            JournalEntry.date <= through,
        )
        .group_by(JournalEntry.id)
        .all()
    )
    for _eid, debit, credit in sums:
        if abs(float(debit or 0) - float(credit or 0)) > 0.01:
            unbalanced += 1

    draft_invoices = Invoice.query.filter(
        Invoice.company_id == company_id,
        Invoice.status == InvoiceStatus.DRAFT,
        Invoice.issue_date <= through,
    ).count()
    draft_bills = VendorBill.query.filter(
        VendorBill.company_id == company_id,
        VendorBill.status == VendorBillStatus.DRAFT,
        VendorBill.issue_date <= through,
    ).count()
    paused = JournalEntry.query.filter(
        JournalEntry.company_id == company_id,
        JournalEntry.is_active.is_(False),
        JournalEntry.date <= through,
    ).count()
    snap = snapshot_balances(company_id, through)

    return [
        {"key": "unbalanced", "label": "قيود غير متوازنة داخل الفترة",
         "count": unbalanced, "ok": unbalanced == 0,
         "blocking": True,
         "note": "يجب تصحيحها قبل الإقفال — لا تُجمَّد فترة غير متوازنة."},
        {"key": "trial_balance", "label": "ميزان المراجعة متوازن حتى تاريخ الإقفال",
         "count": 0 if snap["balanced"] else 1,
         "ok": snap["balanced"], "blocking": True,
         "note": f"مدين {snap['total_debit_base']:.2f} / "
                 f"دائن {snap['total_credit_base']:.2f} (عملة أساسية)."},
        {"key": "draft_invoices", "label": "فواتير عملاء مسودة بتاريخ داخل الفترة",
         "count": draft_invoices, "ok": draft_invoices == 0,
         "blocking": False,
         "note": "لن يمكن إرسالها بتاريخها بعد الإقفال؛ عدّل تاريخها أو أرسلها قبل الإقفال."},
        {"key": "draft_bills", "label": "فواتير موردين مسودة بتاريخ داخل الفترة",
         "count": draft_bills, "ok": draft_bills == 0,
         "blocking": False,
         "note": "لن يمكن ترحيلها بتاريخها بعد الإقفال؛ رحّلها قبل الإقفال أو عدّل تاريخها."},
        {"key": "paused", "label": "قيود موقوفة داخل الفترة",
         "count": paused, "ok": paused == 0, "blocking": False,
         "note": "الموقوف مستبعد من التقارير؛ إعادة تنشيطه بعد الإقفال ممنوعة حتى فتح الفترة."},
    ]


def _require_reason(reason, what):
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise LedgerError(f"سبب {what} مطلوب وموثق (3 أحرف على الأقل)")
    return reason


def close_period(company_id, through, actor_id, reason):
    """Lock the company through `through` (inclusive). Advances only;
    moving the lock backwards is a reopen. Returns the log row."""
    from app.models import AccountingPeriodLockLog, Company, PeriodLockAction
    from app.services.time import today_in_company_tz

    reason = _require_reason(reason, "الإقفال")
    through = _as_date(through)
    if through is None:
        raise LedgerError("حدد تاريخ الإقفال (مقفل حتى)")
    company = db.session.get(Company, company_id)
    if company is None:
        raise LedgerError("الشركة غير موجودة")
    today = today_in_company_tz(company)
    if through >= today:
        raise LedgerError(
            "تاريخ الإقفال يجب أن يكون قبل اليوم — إقفال اليوم أو "
            "المستقبل يمنع ترحيل عمليات اليوم نفسها والقيود العكسية.")
    current = _as_date(getattr(company, "accounting_locked_through", None))
    if current and through <= current:
        raise LedgerError(
            f"الفترة مقفلة بالفعل حتى {current.isoformat()} — الإقفال "
            f"الجديد يجب أن يتقدم عنها، وتراجع القفل يكون بفتح موثق.")
    blocking = [i for i in pre_close_checklist(company_id, through)
                if i["blocking"] and not i["ok"]]
    if blocking:
        raise LedgerError(
            "لا يمكن الإقفال: " + "؛ ".join(
                f"{i['label']} ({i['count']})" for i in blocking))
    snap = snapshot_balances(company_id, through)
    company.accounting_locked_through = through
    log = AccountingPeriodLockLog(
        company_id=company_id, action=PeriodLockAction.CLOSE.value,
        locked_through_before=current, locked_through_after=through,
        reason=reason, snapshot_json=json.dumps(snap, ensure_ascii=False),
        actor_id=actor_id)
    db.session.add(log)
    db.session.commit()
    return log


def reopen_period(company_id, new_through, actor_id, reason,
                  superadmin=False):
    """Move the lock backwards (new_through earlier) or clear it
    entirely (new_through=None). Reason is mandatory and documented;
    the route enforces the narrower reopen permission (or superadmin)."""
    from app.models import AccountingPeriodLockLog, Company, PeriodLockAction

    reason = _require_reason(reason, "فتح الفترة")
    company = db.session.get(Company, company_id)
    if company is None:
        raise LedgerError("الشركة غير موجودة")
    current = _as_date(getattr(company, "accounting_locked_through", None))
    if not current:
        raise LedgerError("الفترة غير مقفلة أصلًا — لا شيء لفتحه")
    new_through = _as_date(new_through)
    if new_through is not None and new_through >= current:
        raise LedgerError(
            f"فتح الفترة يجب أن يرجع بالقفل قبل {current.isoformat()} "
            f"أو يلغيه تمامًا — تقدم القفل يكون بإقفال جديد.")
    company.accounting_locked_through = new_through
    log = AccountingPeriodLockLog(
        company_id=company_id,
        action=(PeriodLockAction.SUPERADMIN_REOPEN.value if superadmin
                else PeriodLockAction.REOPEN.value),
        locked_through_before=current, locked_through_after=new_through,
        reason=reason, actor_id=actor_id)
    db.session.add(log)
    db.session.commit()
    return log
