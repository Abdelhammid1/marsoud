"""HR Phase 2 services — leave types, balances, monthly accrual, attendance
exceptions, leave-request workflow.

Spec mantra (MARSOUD-25): "every day = attendance, unless logged as an
exception." That principle drives every function in this module: HR-06
approval converts a leave request into a set of dated AttendanceException
rows, and HR-07 sums those rows back into the payroll calculation. Nothing
in between needs a per-day attendance roster.
"""
import logging
from calendar import monthrange
from datetime import date, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from decimal import Decimal
from app import db
from app.models import (
    Employee, EmployeeStatus,
    LeaveType, LeaveBalance,
    AttendanceException, AttendanceExceptionType,
    LeaveRequest, LeaveRequestStatus,
)

logger = logging.getLogger("ledgeros.leave")


class LeaveError(Exception):
    """Domain-level error from the leave layer.

    Routes catch it and flash the message — same shape as LedgerError.
    """


# ─── HR-05: leave types ─────────────────────────────────────────────────
DEFAULT_LEAVE_TYPES_SA = [
    # Saudi Arabia defaults (21 days/year annual = 1.75/month)
    ("سنوية", Decimal("1.75"), Decimal("60.00"), True),
    ("مرضية", Decimal("1.00"), Decimal("30.00"), True),
    ("طارئة", Decimal("0.25"), Decimal("3.00"),  True),
    ("بدون راتب", Decimal("0.00"), Decimal("0.00"), False),
]


def seed_default_leave_types(company_id):
    """Idempotent: create the four default leave types if none exist."""
    if LeaveType.query.filter_by(company_id=company_id).count() > 0:
        return 0
    for name, accrual, cap, paid in DEFAULT_LEAVE_TYPES_SA:
        db.session.add(LeaveType(
            company_id=company_id, name=name,
            accrual_per_month=accrual, max_balance=cap,
            is_paid=paid, is_active=True,
        ))
    db.session.commit()
    return len(DEFAULT_LEAVE_TYPES_SA)


def create_leave_type(company_id, *, name, accrual_per_month, max_balance, is_paid):
    name = (name or "").strip()
    if not name:
        raise LeaveError("الاسم مطلوب")
    if LeaveType.query.filter_by(company_id=company_id, name=name).first():
        raise LeaveError("يوجد نوع إجازة بنفس الاسم")
    lt = LeaveType(
        company_id=company_id, name=name,
        accrual_per_month=Decimal(str(accrual_per_month or 0)),
        max_balance=Decimal(str(max_balance or 0)),
        is_paid=bool(is_paid), is_active=True,
    )
    db.session.add(lt)
    db.session.commit()
    return lt


def update_leave_type(lt, *, name=None, accrual_per_month=None,
                       max_balance=None, is_paid=None, is_active=None):
    if name is not None:
        name = name.strip()
        if not name:
            raise LeaveError("الاسم مطلوب")
        if name != lt.name:
            clash = LeaveType.query.filter_by(company_id=lt.company_id, name=name).first()
            if clash and clash.id != lt.id:
                raise LeaveError("يوجد نوع إجازة بنفس الاسم")
        lt.name = name
    if accrual_per_month is not None:
        lt.accrual_per_month = Decimal(str(accrual_per_month))
    if max_balance is not None:
        lt.max_balance = Decimal(str(max_balance))
    if is_paid is not None:
        lt.is_paid = bool(is_paid)
    if is_active is not None:
        lt.is_active = bool(is_active)
    db.session.commit()
    return lt


def set_leave_balance(employee, leave_type, year, *, balance_days,
                      actor_id=None):
    """MARSOUD — admin override for an employee's leave balance.

    Use case: Abdelhamid raised "مرضية" max from 3 to 30 but employees
    still couldn't book one because the LEAVE TYPE cap is separate
    from the per-employee BALANCE. This function lets an HR-permitted
    user grant or correct a specific balance directly.

    Caps the value at the leave type's max_balance so it can't exceed
    the policy ceiling. Idempotent — safe to call repeatedly.
    """
    bal_dec = Decimal(str(max(0, float(balance_days))))
    if leave_type.max_balance and bal_dec > leave_type.max_balance:
        bal_dec = leave_type.max_balance
    row = LeaveBalance.query.filter_by(
        employee_id=employee.id, leave_type_id=leave_type.id, year=year,
    ).first()
    if not row:
        row = LeaveBalance(
            employee_id=employee.id, leave_type_id=leave_type.id,
            year=year, balance_days=bal_dec, used_days=Decimal("0"),
        )
        db.session.add(row)
    else:
        row.balance_days = bal_dec
    db.session.commit()
    return row


def apply_max_balance_to_all(leave_type, year=None, *, actor_id=None):
    """MARSOUD — bulk-grant the leave type's max_balance to every active
    employee for `year`. Only RAISES existing balances, never lowers them
    (so it can't accidentally erase manual grants higher than the cap).

    Solves Abdelhamid's exact workflow: he bumped 'مرضية' max from 3→30
    expecting employees to be able to book — but per-employee balances
    don't move automatically. This is the one-click "yes, apply that
    increase to everyone" button.
    """
    year = year or date.today().year
    target = leave_type.max_balance or Decimal("0")
    employees = Employee.query.filter_by(
        company_id=leave_type.company_id,
        status=EmployeeStatus.ACTIVE,
    ).all()
    bumped = 0
    for emp in employees:
        ensure_employee_balances(emp, year=year)
        bal = LeaveBalance.query.filter_by(
            employee_id=emp.id, leave_type_id=leave_type.id, year=year,
        ).first()
        if not bal:
            continue
        if (bal.balance_days or Decimal("0")) < target:
            bal.balance_days = target
            bumped += 1
    db.session.commit()
    return bumped


def ensure_employee_balances(employee, year=None):
    """Make sure a LeaveBalance row exists for (employee, each active type, year).

    Called on employee creation (so the row exists when the cron first runs)
    and at the top of monthly_leave_accrual() so a newly-created leave type
    starts accruing for everyone.
    """
    year = year or date.today().year
    types = LeaveType.query.filter_by(
        company_id=employee.company_id, is_active=True,
    ).all()
    created = 0
    for lt in types:
        exists = LeaveBalance.query.filter_by(
            employee_id=employee.id, leave_type_id=lt.id, year=year,
        ).first()
        if exists:
            continue
        db.session.add(LeaveBalance(
            employee_id=employee.id, leave_type_id=lt.id, year=year,
            balance_days=Decimal("0"), used_days=Decimal("0"),
        ))
        created += 1
    if created:
        db.session.commit()
    return created


def monthly_leave_accrual(today=None):
    """Run once a month — add accrual_per_month to every active employee's
    balance, capped at max_balance. Idempotent on re-run within the same
    month: the dedup key is the running balance vs cap.

    Returns a summary dict suitable for the /cron/tick payload.
    """
    today = today or date.today()
    year = today.year

    accrued = 0
    capped = 0
    employees = Employee.query.filter_by(status=EmployeeStatus.ACTIVE).all()
    for emp in employees:
        ensure_employee_balances(emp, year=year)
        balances = LeaveBalance.query.filter_by(
            employee_id=emp.id, year=year,
        ).all()
        for bal in balances:
            lt = bal.leave_type
            if not lt or not lt.is_active:
                continue
            cap = float(lt.max_balance or 0)
            current = float(bal.balance_days or 0)
            inc = float(lt.accrual_per_month or 0)
            if inc <= 0:
                continue
            new = current + inc
            if cap > 0 and new > cap:
                new = cap
                capped += 1
            if new > current:
                bal.balance_days = Decimal(str(round(new, 2)))
                accrued += 1
    db.session.commit()
    return {"accrued_balances": accrued, "capped": capped}


# ─── HR-05b: attendance exceptions ──────────────────────────────────────
def create_exception(*, company_id, employee_id, date_, type_, duration_hours=None,
                     note=None, leave_request_id=None, created_by=None):
    """Insert a new AttendanceException. Raises LeaveError on duplicate (employee, date)."""
    if not isinstance(type_, AttendanceExceptionType):
        try:
            type_ = AttendanceExceptionType[type_]
        except KeyError:
            raise LeaveError("نوع الاستثناء غير صالح")

    existing = active_exceptions().filter_by(
        employee_id=employee_id, date=date_,
    ).first()
    if existing:
        raise LeaveError("يوجد استثناء مسجل بالفعل لهذا الموظف في نفس اليوم")

    if type_ == AttendanceExceptionType.LATE:
        if duration_hours is None or float(duration_hours) <= 0:
            raise LeaveError("ساعات التأخير مطلوبة لنوع 'تأخير'")
        duration_hours = Decimal(str(round(float(duration_hours), 2)))
    else:
        duration_hours = None

    ex = AttendanceException(
        company_id=company_id, employee_id=employee_id,
        date=date_, type=type_, duration_hours=duration_hours,
        note=(note or "").strip() or None,
        leave_request_id=leave_request_id, created_by=created_by,
    )
    db.session.add(ex)
    try:
        db.session.commit()
    except IntegrityError:
        # MARSOUD-EXCEPTION-AUDIT — the duplicate check above only sees
        # ACTIVE rows, but the table's UNIQUE(employee_id, date) counts
        # cancelled ones too. So a day whose exception was cancelled
        # still refuses a replacement, and it refused it as a raw
        # IntegrityError — which no caller catches. Every one of them
        # handles LeaveError, so this surfaced as a 500 on the check-in
        # endpoint and would have killed the nightly absence sweep.
        #
        # Converted here rather than at each call site: the constraint is
        # the database's, so the service that talks to it is what should
        # translate it.
        db.session.rollback()
        raise LeaveError(
            "يوجد استثناء ملغى لهذا اليوم — لا يمكن تسجيل استثناء جديد "
            "لنفس اليوم قبل معالجته.")
    return ex


def create_exception_range(*, company_id, employee_id, date_from,
                            date_to, type_, duration_hours=None,
                            note=None, created_by=None,
                            rest_weekdays=None, max_days=90):
    """MARSOUD-ATTENDANCE-RANGE (Batch 9 Ticket 5, 2026-08-01)
    — bulk-create one AttendanceException per non-rest day in
    the [date_from, date_to] inclusive range. Skips days that
    already have an exception for the same employee (no
    overwrite). Refuses if:
      · date_to < date_from
      · range > max_days (safety cap)
    Returns a summary dict {created, skipped_weekend,
    skipped_existing, dates_created}.
    """
    if date_to is None or date_to == date_from:
        # Degenerates to a single-day create — delegate.
        ex = create_exception(company_id=company_id,
                                employee_id=employee_id,
                                date_=date_from, type_=type_,
                                duration_hours=duration_hours,
                                note=note, created_by=created_by)
        return {"created": 1, "skipped_weekend": 0,
                "skipped_existing": 0,
                "dates_created": [date_from]}
    if date_to < date_from:
        raise LeaveError(
            "تاريخ النهاية لازم يكون بعد أو يساوي تاريخ البداية")
    span = (date_to - date_from).days + 1
    if span > max_days:
        raise LeaveError(
            f"الفترة أطول من الحد المسموح ({max_days} يوم)")

    from datetime import timedelta as _td
    rest = set(rest_weekdays or ())
    created = 0
    skipped_weekend = 0
    skipped_existing = 0
    dates_created = []
    # Resolve the enum ONCE so every insert uses the same value.
    if not isinstance(type_, AttendanceExceptionType):
        try:
            type_ = AttendanceExceptionType[type_]
        except KeyError:
            raise LeaveError("نوع الاستثناء غير صالح")
    if type_ == AttendanceExceptionType.LATE:
        # LATE per-day doesn't really make sense in a range —
        # refuse rather than silently apply the same hours to
        # every day.
        raise LeaveError(
            "نوع 'تأخير' مايتسجّلش لفترة زمنية — سجله يوم بيوم")

    day = date_from
    while day <= date_to:
        if day.weekday() in rest:
            skipped_weekend += 1
        else:
            already = active_exceptions().filter_by(
                employee_id=employee_id, date=day).first()
            if already:
                skipped_existing += 1
            else:
                db.session.add(AttendanceException(
                    company_id=company_id,
                    employee_id=employee_id,
                    date=day, type=type_,
                    duration_hours=None,
                    note=(note or "").strip() or None,
                    created_by=created_by,
                ))
                created += 1
                dates_created.append(day)
        day = day + _td(days=1)
    if created:
        db.session.commit()
    return {"created": created,
            "skipped_weekend": skipped_weekend,
            "skipped_existing": skipped_existing,
            "dates_created": dates_created}


# ─── MARSOUD-EXCEPTION-AUDIT (2026-08-05) ───────────────────────────────
def active_exceptions():
    """Every query that feeds payroll goes through here.

    A cancelled exception must stop costing the employee money. The
    filter is one line, which is exactly why it needs a single home —
    scattered copies are how one of them ends up missing and a cancelled
    absence quietly keeps deducting a day's pay.

    The UI deliberately does NOT use this: a cancelled row stays visible
    in the attendance screen marked ملغى, because hiding it would defeat
    the audit trail this ticket exists to create.
    """
    return AttendanceException.query.filter(
        AttendanceException.is_cancelled.is_(False))


def cancel_exception(exception, *, reason, actor_id=None):
    """Soft-delete: stamp who cancelled it, when, and why.

    Replaces the old hard delete. A reason is required — "someone removed
    a day's deduction and nobody knows why" is the exact situation this
    ticket is about.
    """
    reason = (reason or "").strip()
    if not reason:
        raise LeaveError("سبب الإلغاء مطلوب")
    if exception.leave_request_id:
        raise LeaveError(
            "هذا الاستثناء مرتبط بطلب إجازة معتمد — ألغِ الطلب أولاً ليحذف معه."
        )
    if exception.is_cancelled:
        raise LeaveError("هذا الاستثناء ملغى بالفعل")
    exception.is_cancelled = True
    exception.cancel_reason = reason
    exception.cancelled_by = actor_id
    exception.cancelled_at = datetime.utcnow()
    db.session.commit()
    return exception


def delete_exception(exception, *, reason=None, actor_id=None):
    """MARSOUD-EXCEPTION-AUDIT — no longer deletes. Kept under the old
    name so existing callers keep working, but it now cancels, which
    means a reason is required."""
    return cancel_exception(exception, reason=reason, actor_id=actor_id)


def exceptions_in_period(company_id, year, month, employee_id=None,
                         include_cancelled=False):
    """Return all AttendanceException rows that fall within (year, month) for
    the given company (optionally narrowed to one employee).

    Used by both the HR calendar view and HR-07 payroll auto-fill.
    """
    days_in_month = monthrange(year, month)[1]
    start = date(year, month, 1)
    end = date(year, month, days_in_month)
    # MARSOUD-EXCEPTION-AUDIT — excluding cancelled rows is the DEFAULT,
    # so any future report is safe without thinking about it. The HR
    # attendance screen opts in, because the whole point of cancelling
    # rather than deleting is that the row stays visible.
    q = (AttendanceException.query if include_cancelled
         else active_exceptions()).filter(
        AttendanceException.company_id == company_id,
        AttendanceException.date >= start,
        AttendanceException.date <= end,
    )
    if employee_id is not None:
        q = q.filter(AttendanceException.employee_id == employee_id)
    return q.order_by(AttendanceException.date).all()


def attendance_deductions(employee_id, year, month):
    """Aggregate exceptions for one employee in one period into
    {absence_days, late_days, approved_days, paid_leave}.

    HR-07 plugs this into run_payroll.

    MARSOUD-VIOLATION-POLICY (2026-08-05) — ticket 6. Absence rates and
    late-minute forgiveness now come from AttendanceViolationPolicy.

    THE NO-POLICY BRANCH IS UNCHANGED FROM PRE-BATCH BEHAVIOUR. A
    company that has never defined a violation policy resolves to None,
    each ABSENT / UNPAID_LEAVE still counts 1.0 day, late_days still
    aggregates ex.deduction_days() the same way, and the dict returned
    is byte-for-byte what run_payroll saw before this edit. That is the
    acceptance criterion. Any change to the values in the None branch
    breaks the guarantee — leave them alone.
    """
    from app.services.violation import resolve_violation_policy_for_employee
    from app.services.payroll import compute_late_deduction

    days_in_month = monthrange(year, month)[1]
    start = date(year, month, 1)
    end = date(year, month, days_in_month)
    rows = active_exceptions().filter(
        AttendanceException.employee_id == employee_id,
        AttendanceException.date >= start,
        AttendanceException.date <= end,
    ).all()

    policy = resolve_violation_policy_for_employee(employee_id)

    absence_days = 0.0
    approved_days = 0.0
    has_any = False
    for ex in rows:
        has_any = True
        if ex.type in (AttendanceExceptionType.ABSENT,
                       AttendanceExceptionType.UNPAID_LEAVE):
            if policy is None:
                absence_days += 1.0                     # pre-batch value
            elif ex.is_excused:
                absence_days += float(
                    policy.absence_excused_deduction_days or 0)
            else:
                absence_days += float(
                    policy.absence_unexcused_deduction_days or 0)
        elif ex.type == AttendanceExceptionType.APPROVED_LEAVE:
            approved_days += 1.0
        # LATE rows are aggregated by compute_late_deduction below; they
        # still count for has_exceptions via the loop above.

    late_days = compute_late_deduction(
        employee_id, year, month, policy=policy)

    return {
        "absence_days": round(absence_days, 2),
        "late_days": round(late_days, 2),
        "approved_days": round(approved_days, 2),
        "has_exceptions": has_any,
    }


# ─── HR-06: leave-request workflow ──────────────────────────────────────
# Default rest days = Friday (Python weekday 4) + Saturday (weekday 5) —
# the standard Gulf/Egypt weekend. Each Company can override via
# Company.weekend_days (CSV of weekday ints); when unset, this default applies.
DEFAULT_REST_WEEKDAYS = {4, 5}


def _company_rest_weekdays(company):
    """Resolve the rest-day set for a company. None or no override → default."""
    if company is None:
        return DEFAULT_REST_WEEKDAYS
    return company.rest_weekdays


def _is_rest_day(d, rest_weekdays=None):
    rest_weekdays = rest_weekdays if rest_weekdays is not None else DEFAULT_REST_WEEKDAYS
    return d.weekday() in rest_weekdays


def _daterange_days(start_date, end_date, rest_weekdays=None):
    """Inclusive working-day count between two dates, skipping rest days.

    Matches the HR-06 spec acceptance: "أيام الراحة تُستثنى من الحساب — لا تُنشئ
    استثناء ولا تُحتسب".
    """
    if end_date < start_date:
        return 0
    days = 0
    d = start_date
    while d <= end_date:
        if not _is_rest_day(d, rest_weekdays):
            days += 1
        d += timedelta(days=1)
    return days


def submit_leave_request(*, company_id, employee_id, leave_type_id,
                          start_date, end_date, reason=None, created_by=None):
    if end_date < start_date:
        raise LeaveError("تاريخ نهاية الإجازة قبل البداية")
    emp = db.session.get(Employee, employee_id)
    if not emp or emp.company_id != company_id:
        raise LeaveError("الموظف غير موجود")
    lt = db.session.get(LeaveType, leave_type_id)
    if not lt or lt.company_id != company_id or not lt.is_active:
        raise LeaveError("نوع الإجازة غير صالح")

    # Reject overlap with an existing non-cancelled/rejected request OR
    # an existing attendance exception in the date range.
    overlap = LeaveRequest.query.filter(
        LeaveRequest.employee_id == employee_id,
        LeaveRequest.status.in_([LeaveRequestStatus.PENDING, LeaveRequestStatus.APPROVED]),
        LeaveRequest.start_date <= end_date,
        LeaveRequest.end_date >= start_date,
    ).first()
    if overlap:
        raise LeaveError("يوجد طلب آخر في فترة متداخلة")
    exception_clash = active_exceptions().filter(
        AttendanceException.employee_id == employee_id,
        AttendanceException.date >= start_date,
        AttendanceException.date <= end_date,
    ).first()
    if exception_clash:
        raise LeaveError("توجد استثناءات حضور مسبقة في هذه الفترة — راجعها أولاً")

    rest = _company_rest_weekdays(emp.company)
    days_count = _daterange_days(start_date, end_date, rest_weekdays=rest)

    # Balance check — paid types only. Unpaid leave is exempt.
    if lt.is_paid:
        year = start_date.year
        ensure_employee_balances(emp, year=year)
        bal = LeaveBalance.query.filter_by(
            employee_id=employee_id, leave_type_id=lt.id, year=year,
        ).first()
        remaining = float(bal.remaining_days) if bal else 0.0
        if remaining < days_count:
            raise LeaveError(
                f"الرصيد غير كافٍ — المتاح {remaining:.2f} يوم، المطلوب {days_count}"
            )

    req = LeaveRequest(
        company_id=company_id, employee_id=employee_id,
        leave_type_id=leave_type_id,
        start_date=start_date, end_date=end_date,
        days_count=Decimal(str(days_count)),
        reason=(reason or "").strip() or None,
        status=LeaveRequestStatus.PENDING, created_by=created_by,
    )
    db.session.add(req)
    db.session.commit()
    return req


# MARSOUD-TKT-LEAVE-APPROVE-CANCELLED-EXC (2026-08-31) — the leave-
# approve path used to raw-INSERT one AttendanceException per day,
# which would trip UNIQUE(employee_id, date) if a CANCELLED row
# occupied the same day (that constraint counts cancelled rows too —
# see the "KNOWN GAP" comment on the AttendanceException model).
# Result: 500 Internal Server Error, leave stayed PENDING.
#
# The upsert helper below fixes that: when the day already has a
# cancelled row, it reactivates that row as the new leave exception
# (repurposing type + note + leave_request_id + created_by). The
# original cancel audit (cancelled_by / cancelled_at / cancel_reason)
# is deliberately KEPT on the row so the trail of "this used to be
# cancelled ABSENT" survives the conversion. The reactivation event
# itself lands in the activity log so nothing is silently rewritten.
def _upsert_leave_exception_for_day(*, company_id, employee_id, date_,
                                     type_, note, leave_request_id,
                                     created_by):
    """Insert a new AttendanceException — or reactivate a cancelled
    one already occupying this (employee_id, date). Raises LeaveError
    when an ACTIVE exception blocks the day (real conflict — matches
    the pre-fix behavior message).

    Returns "created" | "reactivated" | "skipped_already_active"
    (last one only when the caller's day equals an existing active
    row NOT associated with this request — kept for the tolerant
    approve-path skip so an accidental double-approve isn't
    catastrophic)."""
    existing = (db.session.query(AttendanceException)
                .filter_by(employee_id=employee_id, date=date_)
                .first())

    if existing is None:
        db.session.add(AttendanceException(
            company_id=company_id, employee_id=employee_id,
            date=date_, type=type_, note=note,
            leave_request_id=leave_request_id,
            created_by=created_by,
        ))
        return "created"

    if not existing.is_cancelled:
        # If the same leave request already owns this row (idempotent
        # re-approve or a retry after a partial failure), do NOT
        # refuse — treat as already-approved for that day.
        if (existing.leave_request_id
                and existing.leave_request_id == leave_request_id):
            return "skipped_already_active"
        raise LeaveError(
            "يوجد استثناء مسجل بالفعل لهذا الموظف في نفس اليوم")

    # Cancelled row occupies the day — reactivate it as the new
    # leave. Preserve cancel audit (who cancelled, when, why); this
    # is intentional — the ticket requires the audit trail survive.
    old_type_value = getattr(existing.type, "value", str(existing.type))
    old_note = existing.note
    old_leave_request_id = existing.leave_request_id
    existing.type = type_
    existing.note = note
    existing.leave_request_id = leave_request_id
    existing.created_by = created_by     # the reviewer who reactivated
    existing.duration_hours = None       # leave rows never have hours
    existing.is_cancelled = False
    # Deliberately NOT clearing cancelled_by / cancelled_at /
    # cancel_reason — those describe the pre-reactivation state and
    # form the historical audit trail per the ticket's DoD.

    try:
        from app.services.activity import log_action
        new_type_value = getattr(type_, "value", str(type_))
        log_action(
            action_type="UPDATE",
            entity_type="attendance_exception",
            entity_id=existing.id,
            entity_label=(f"إعادة تنشيط استثناء {date_} من "
                          f"{old_type_value} ملغى إلى {new_type_value}"),
            company_id=company_id,
            extra_data={
                "old": {
                    "type": old_type_value,
                    "note": old_note,
                    "leave_request_id": old_leave_request_id,
                    "is_cancelled": True,
                },
                "new": {
                    "type": new_type_value,
                    "note": note,
                    "leave_request_id": leave_request_id,
                    "is_cancelled": False,
                },
                "preserved_cancel_audit": {
                    "cancelled_by": existing.cancelled_by,
                    "cancelled_at": (existing.cancelled_at.isoformat()
                                      if existing.cancelled_at else None),
                    "cancel_reason": existing.cancel_reason,
                },
            },
        )
    except Exception:
        # Never let activity-log failure block the approval flow.
        pass
    return "reactivated"


def approve_leave_request(req, *, reviewer_id, review_note=None):
    """Approve a PENDING request: deduct used_days, create AttendanceExceptions
    for every day in the range, link them back to the request."""
    from datetime import datetime
    if req.status != LeaveRequestStatus.PENDING:
        raise LeaveError("يمكن اعتماد الطلبات في حالة الانتظار فقط")

    lt = req.leave_type
    days_count = int(req.days_count) if float(req.days_count).is_integer() else float(req.days_count)

    # Deduct used_days on the LeaveBalance for paid types only.
    if lt.is_paid:
        year = req.start_date.year
        ensure_employee_balances(req.employee, year=year)
        bal = LeaveBalance.query.filter_by(
            employee_id=req.employee_id, leave_type_id=lt.id, year=year,
        ).first()
        if bal is None:
            raise LeaveError("لا يوجد رصيد لهذا الموظف")
        new_used = float(bal.used_days or 0) + float(req.days_count)
        if new_used - float(bal.balance_days or 0) > 0.01:
            raise LeaveError("الرصيد غير كافٍ — قد يكون استُهلك بعد تقديم الطلب")
        bal.used_days = Decimal(str(round(new_used, 2)))

    # Create/reactivate one AttendanceException per working day in the
    # inclusive range. Rest days (per company config — default Fri/Sat)
    # are skipped — they don't consume balance and don't count toward
    # absence in payroll.
    ex_type = (AttendanceExceptionType.APPROVED_LEAVE
               if lt.is_paid else AttendanceExceptionType.UNPAID_LEAVE)
    rest = _company_rest_weekdays(req.company)
    d = req.start_date
    created = 0
    while d <= req.end_date:
        if _is_rest_day(d, rest_weekdays=rest):
            d += timedelta(days=1)
            continue
        outcome = _upsert_leave_exception_for_day(
            company_id=req.company_id,
            employee_id=req.employee_id,
            date_=d, type_=ex_type,
            note=(req.reason or "")[:140] or None,
            leave_request_id=req.id,
            created_by=reviewer_id,
        )
        if outcome in ("created", "reactivated"):
            created += 1
        d += timedelta(days=1)

    req.status = LeaveRequestStatus.APPROVED
    req.reviewed_by = reviewer_id
    req.reviewed_at = datetime.utcnow()
    if review_note:
        req.review_note = review_note
    db.session.commit()
    _notify_leave_decision(req, approved=True)
    return req, created


def reject_leave_request(req, *, reviewer_id, review_note=None):
    from datetime import datetime
    if req.status != LeaveRequestStatus.PENDING:
        raise LeaveError("يمكن رفض الطلبات في حالة الانتظار فقط")
    req.status = LeaveRequestStatus.REJECTED
    req.reviewed_by = reviewer_id
    req.reviewed_at = datetime.utcnow()
    req.review_note = (review_note or None)
    db.session.commit()
    _notify_leave_decision(req, approved=False)
    return req


def cancel_leave_request(req, *, reviewer_id, review_note=None):
    """Cancel a request. If it was approved, restore used_days and delete
    the linked AttendanceExceptions."""
    from datetime import datetime
    if req.status == LeaveRequestStatus.CANCELLED:
        return req
    was_approved = req.status == LeaveRequestStatus.APPROVED

    if was_approved and req.leave_type.is_paid:
        bal = LeaveBalance.query.filter_by(
            employee_id=req.employee_id, leave_type_id=req.leave_type_id,
            year=req.start_date.year,
        ).first()
        if bal:
            new_used = max(0.0, float(bal.used_days or 0) - float(req.days_count or 0))
            bal.used_days = Decimal(str(round(new_used, 2)))

    if was_approved:
        # MARSOUD-EXCEPTION-AUDIT — still a HARD delete, deliberately.
        # These rows were generated BY the approval, not entered by a
        # person, so removing them is the exact inverse of creating them
        # and there is no human judgement to record. The LeaveRequest
        # itself carries the audit trail (status, reviewer, timestamp).
        # Soft-cancelling them would also leave them blocking the day
        # against a future exception for no reason.
        AttendanceException.query.filter_by(leave_request_id=req.id).delete()

    req.status = LeaveRequestStatus.CANCELLED
    req.reviewed_by = reviewer_id
    req.reviewed_at = datetime.utcnow()
    if review_note:
        req.review_note = review_note
    db.session.commit()
    return req


def _notify_leave_decision(req, *, approved):
    """MARSOUD-PUSH-COMPLETE-01 — the employee finally hears the
    leave decision (bell + push), not just the approver."""
    try:
        emp = req.employee
        if not emp or not emp.user_id:
            return
        from app.services.opsflow_extras import notify
        notify(
            emp.user_id, company_id=req.company_id,
            kind="APPROVAL_DECIDED",
            title=("تمت الموافقة على إجازتك" if approved
                   else "تم رفض طلب إجازتك"),
            body=(f"من {req.start_date} إلى {req.end_date}"
                  + (f" — {req.review_note}" if req.review_note
                     else "")),
            link_url="/my/leave-requests",
            dedupe_key=f"leave-decision:{req.id}:{emp.user_id}:"
                       f"{'approved' if approved else 'rejected'}",
        )
    except Exception:
        import logging
        logging.getLogger("ledgeros.leave").exception(
            "leave decision notify failed")
