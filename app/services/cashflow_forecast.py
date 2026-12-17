"""MARSOUD-CASHFLOW-FORECAST-01 (Abdelhamid 2026-12-17) — company-wide
13-week cash-flow forecast (batch D, item 5). READ-ONLY projection:
never posts a journal, never sends email/WhatsApp.

Unified events (in/out) from every source that already knows about
future cash, with explicit anti-double-count rules:

1. Customer invoices vs their installments — an invoice with unpaid
   installments contributes the installments (capped, in due order,
   at the invoice balance), never balance + installments. Any balance
   left after the installments is one event at the invoice due date.
   Sent-but-unrecognised invoices (first_payment, awaiting first
   money) are included and flagged ``recognition_pending`` exactly
   like AR aging — operationally due, no ledger AR yet.
2. Contract payments vs their invoice — once the payment's invoice
   is a live receivable it is counted there and the payment is
   skipped. A DRAFT contract invoice is not a receivable yet, so the
   payment itself is the event. A cancelled/voided invoice falls
   back to the payment.
3. Recurring templates vs materialised documents — a recurring
   vendor-bill occurrence already turned into a real bill
   (recurring_bill_id + occurrence date, any live status) is counted
   as that bill only; a recurring customer-invoice period already
   executed (RecurringInvoiceLog EXECUTE) is skipped in expansion.
   The source bill of a vendor template is not re-projected on its
   own due date while it is still unpaid.

Currencies are NEVER mixed: there is no FX service, so each currency
gets its own buckets. Only the base currency has an opening balance
(cash/bank journal lines, ``*_base`` columns); foreign-currency
closings are cumulative net movement and are labelled as such.

Known limits (documented, not hidden): a recurring journal that
duplicates a vendor bill / payroll in substance cannot be detected;
payroll is basic+allowances-fixed deductions-insurance/tax shares
(no overtime/bonus/absence/advance instalments); unknown OpenItem
kinds are listed as excluded rather than guessed.
"""
from calendar import monthrange
from datetime import date, datetime, timedelta

from app import db

WEEKS = 13

SOURCE_LABELS_AR = {
    "invoice": "فاتورة عميل",
    "installment": "قسط فاتورة",
    "contract_payment": "دفعة عقد",
    "vendor_bill": "فاتورة مورد",
    "recurring_vendor_bill": "فاتورة مورد متكررة",
    "recurring_invoice": "فاتورة عميل متكررة",
    "recurring_journal": "قيد متكرر نقدي",
    "payroll": "رواتب",
    "payroll_accrual": "مستحقات رواتب غير مسددة",
    "open_item": "بند مفتوح",
    "manual": "بند يدوي",
}

# OpenItem kind -> cash direction when settled. Only kinds that exist
# in accounting_ops are mapped; anything else is reported excluded.
OPEN_ITEM_DIRECTIONS = {
    "accrued_revenue": "in",    # collect accrued revenue
    "accrued_expense": "out",   # pay accrued expense
    "dividend": "out",          # pay declared dividend
}


def _f(v):
    return round(float(v or 0), 2)


def _event(when, direction, amount, currency, source, label,
           party=None, ref=None, **flags):
    return {
        "date": when, "direction": direction, "amount": _f(amount),
        "currency": (currency or "SAR").upper(), "source": source,
        "source_label_ar": SOURCE_LABELS_AR.get(source, source),
        "label": label, "party": party, "ref": ref,
        "recognition_pending": bool(flags.get("recognition_pending")),
        "is_draft": bool(flags.get("is_draft")),
        "note": flags.get("note"),
    }


# ─── Opening balance ────────────────────────────────────────────────
def opening_balance(company_id, as_of):
    """Cash + bank balance in BASE currency from *_base journal
    columns (active entries dated on/before as_of)."""
    from sqlalchemy import func
    from app.models.journal import JournalEntry, JournalLine
    from app.services.ledger import cash_account_ids
    ids = cash_account_ids(company_id)
    if not ids:
        return 0.0
    row = (db.session.query(
        func.coalesce(func.sum(JournalLine.debit_base), 0),
        func.coalesce(func.sum(JournalLine.credit_base), 0))
        .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
        .filter(JournalEntry.company_id == company_id,
                JournalEntry.is_active.is_(True),
                JournalEntry.date <= as_of,
                JournalLine.account_id.in_(ids))
        .one())
    return _f(float(row[0] or 0) - float(row[1] or 0))


# ─── Sources ────────────────────────────────────────────────────────
def _invoice_events(company_id):
    from app.models.invoice import Invoice, InvoiceStatus, NON_RECEIVABLE_STATUSES
    from app.models.invoice_installment import (
        InvoiceInstallment, INSTALLMENT_PAID)
    events, counted_invoice_ids = [], set()
    invoices = Invoice.query.filter(
        Invoice.company_id == company_id,
        Invoice.status.notin_(NON_RECEIVABLE_STATUSES),
        Invoice.status != InvoiceStatus.DRAFT,
    ).all()
    inst_by_invoice = {}
    if invoices:
        for inst in (InvoiceInstallment.query
                     .filter(InvoiceInstallment.invoice_id.in_(
                         [i.id for i in invoices]),
                         InvoiceInstallment.status != INSTALLMENT_PAID)
                     .order_by(InvoiceInstallment.due_date,
                               InvoiceInstallment.sequence_no).all()):
            inst_by_invoice.setdefault(inst.invoice_id, []).append(inst)
    for inv in invoices:
        balance = _f(inv.balance)
        pending = bool(inv.recognition_pending)
        if pending:
            balance = _f(balance - float(inv.pending_credit_amount or 0))
        if balance <= 0.01:
            continue
        counted_invoice_ids.add(inv.id)
        party = inv.customer.name if inv.customer else None
        remaining = balance
        for inst in inst_by_invoice.get(inv.id, []):
            if remaining <= 0.01:
                break
            amount = min(_f(inst.amount), remaining)
            if amount <= 0.01:
                continue
            events.append(_event(
                inst.due_date, "in", amount, inv.currency, "installment",
                f"قسط {inst.sequence_no} — فاتورة {inv.number}",
                party=party, ref=f"invoice:{inv.id}",
                recognition_pending=pending))
            remaining = _f(remaining - amount)
        if remaining > 0.01:
            events.append(_event(
                inv.due_date, "in", remaining, inv.currency, "invoice",
                f"فاتورة {inv.number}", party=party,
                ref=f"invoice:{inv.id}", recognition_pending=pending))
    return events, counted_invoice_ids


def _contract_events(company, counted_invoice_ids):
    from app.models.contract import (
        Contract, ContractPayment, ContractStatus, PaymentStatus)
    from app.models.invoice import InvoiceStatus
    from app.services.contracts import (
        add_business_days, expected_payment_date)
    events, undated = [], []
    payments = (ContractPayment.query
                .join(Contract, ContractPayment.contract_id == Contract.id)
                .filter(Contract.company_id == company.id,
                        Contract.deleted_at.is_(None),
                        Contract.status.in_((ContractStatus.ACTIVE,
                                             ContractStatus.COMPLETED)),
                        ContractPayment.status.notin_(
                            (PaymentStatus.PAID, PaymentStatus.WAIVED)))
                .all())
    for p in payments:
        inv = p.invoice
        if inv is not None and inv.id in counted_invoice_ids:
            continue  # rule 2: counted as the invoice itself
        amount = _f(p.amount)
        if inv is not None and inv.status not in (
                InvoiceStatus.CANCELLED, InvoiceStatus.VOIDED,
                InvoiceStatus.WRITTEN_OFF, InvoiceStatus.REFUNDED):
            # Live but not counted above (e.g. DRAFT awaiting issue,
            # or balance already zero): only the uncollected slice
            # of the payment is still expected cash.
            amount = _f(amount - float(inv.paid_amount or 0))
        if amount <= 0.01:
            continue
        when = expected_payment_date(p.contract, p)
        if when is not None and not p.due_date and inv is None:
            # Sprint-end estimate + payment terms = expected cash date.
            terms = (p.contract.payment_terms_business_days
                     or company.contract_payment_terms_business_days or 5)
            when = add_business_days(when, int(terms),
                                     company.rest_weekdays)
        ev = _event(when, "in", amount, p.contract.currency,
                    "contract_payment",
                    f"{p.contract.title} — {p.title}",
                    party=(p.contract.customer.name
                           if p.contract.customer else None),
                    ref=f"contract_payment:{p.id}",
                    is_draft=bool(inv is not None
                                  and inv.status == InvoiceStatus.DRAFT),
                    note=("فاتورتها مسودة لم تُصدر بعد"
                          if inv is not None
                          and inv.status == InvoiceStatus.DRAFT else None))
        if when is None:
            if p.status in (PaymentStatus.DUE, PaymentStatus.OVERDUE):
                ev["date"] = None  # bucketed as due-now by caller
                events.append(ev)
            else:
                undated.append(ev)
        else:
            events.append(ev)
    return events, undated


def _vendor_bill_events(company_id):
    """Actual vendor bills + the materialised-occurrence set that
    suppresses recurring projections (rule 3). Recurring-materialised
    DRAFT bills count as expected out (they await review, the money
    is still coming due); hand-entered drafts do not."""
    from app.models.vendor_bill import VendorBill, VendorBillStatus
    events, materialised = [], set()
    bills = VendorBill.query.filter(
        VendorBill.company_id == company_id,
        VendorBill.deleted_at.is_(None),
        VendorBill.status != VendorBillStatus.CANCELLED,
    ).all()
    for b in bills:
        if b.recurring_bill_id and b.recurring_occurrence_date:
            materialised.add((b.recurring_bill_id,
                              b.recurring_occurrence_date))
        balance = _f(b.balance)
        if balance <= 0.01:
            continue
        live = b.status in (VendorBillStatus.POSTED,
                            VendorBillStatus.PARTIALLY_PAID,
                            VendorBillStatus.OVERDUE,
                            VendorBillStatus.PARTIALLY_REFUNDED)
        draft_materialised = (b.status == VendorBillStatus.DRAFT
                              and b.recurring_bill_id)
        if not (live or draft_materialised):
            continue
        events.append(_event(
            b.due_date, "out", balance, b.currency, "vendor_bill",
            f"فاتورة مورد {b.number}",
            party=b.vendor.name if b.vendor else None,
            ref=f"vendor_bill:{b.id}", is_draft=bool(draft_materialised),
            note=("مسودة متكررة بانتظار المراجعة"
                  if draft_materialised else None)))
    return events, materialised


def _recurring_vendor_events(company_id, today, horizon_end, materialised):
    from app.models.recurring_bill import RecurringBill
    from app.services.recurring_bills import expand_occurrences
    events = []
    # Past unmaterialised occurrences (cron lag/failure) surface as
    # overdue, mirroring unmaterialised_past_due's 90-day window.
    window_start = today - timedelta(days=90)
    for tpl in RecurringBill.query.filter_by(
            company_id=company_id, active=True).all():
        src = tpl.source_bill
        # Cash date = occurrence + the source bill's payment terms.
        offset = 0
        if src is not None and src.due_date and src.issue_date:
            offset = max(0, min(90, (src.due_date - src.issue_date).days))
        for occ in expand_occurrences(tpl, window_start, horizon_end):
            if (tpl.id, occ["date"]) in materialised:
                continue  # rule 3: real bill already counted
            if (src is not None and occ["date"] == src.due_date
                    and _f(src.balance) > 0.01
                    and src.deleted_at is None):
                continue  # the seed bill itself, already counted
            events.append(_event(
                occ["date"] + timedelta(days=offset), "out",
                occ["amount"], occ["currency"], "recurring_vendor_bill",
                f"متكررة {occ['template_label']}",
                party=occ["vendor_name"],
                ref=f"recurring_bill:{tpl.id}"))
    return events


def _recurring_invoice_events(company, horizon_end):
    from app.models.recurring_invoice import (
        RecurringInvoice, RecurringInvoiceLog, REC_INV_ACTION_EXECUTE)
    from app.services.recurring_invoices import _advance_date
    events = []
    schedules = RecurringInvoice.query.filter_by(
        company_id=company.id, is_active=True, is_deleted=False).all()
    executed = set()
    if schedules:
        executed = {(log.recurring_id, log.period_posted)
                    for log in RecurringInvoiceLog.query.filter(
                        RecurringInvoiceLog.recurring_id.in_(
                            [s.id for s in schedules]),
                        RecurringInvoiceLog.action == REC_INV_ACTION_EXECUTE,
                    ).all() if log.period_posted}
    for sched in schedules:
        subtotal = sum(float(i.get("quantity") or 0)
                       * float(i.get("unit_price") or 0)
                       for i in sched.items)
        amount = _f(subtotal * (1 + float(sched.tax_rate or 0) / 100.0))
        if amount <= 0.01:
            continue
        cur, cap = sched.next_run_date, 500
        while cur is not None and cap > 0:
            cap -= 1
            if sched.end_date and cur > sched.end_date:
                break
            due = cur + timedelta(days=30)  # cron: due = issue + 30
            if due > horizon_end and cur > horizon_end:
                break
            if (sched.id, cur) not in executed:
                events.append(_event(
                    due, "in", amount, company.base_currency,
                    "recurring_invoice", f"متكررة: {sched.name}",
                    party=sched.customer.name if sched.customer else None,
                    ref=f"recurring_invoice:{sched.id}"))
            cur = _advance_date(cur, sched.frequency)
    return events


def _recurring_journal_events(company, horizon_end):
    """Cash-only recurring journals: net movement on cash/bank lines
    of the template. Non-cash templates (depreciation, accruals)
    net to zero here and are excluded."""
    from app.models.journal_extras import RecurringJournal
    from app.services.journals import _advance_date
    from app.services.ledger import cash_account_ids
    cash_ids = set(cash_account_ids(company.id))
    events = []
    if not cash_ids:
        return events
    schedules = RecurringJournal.query.filter_by(
        company_id=company.id, is_active=True, is_deleted=False).all()
    for sched in schedules:
        if sched.template is None:
            continue
        net = _f(sum(float(l.debit or 0) - float(l.credit or 0)
                     for l in sched.template.lines
                     if l.account_id in cash_ids))
        if abs(net) <= 0.01:
            continue
        cur, cap = sched.next_run_date, 500
        while cur is not None and cap > 0:
            cap -= 1
            if sched.end_date and cur > sched.end_date:
                break
            if cur > horizon_end:
                break
            events.append(_event(
                cur, "in" if net > 0 else "out", abs(net),
                company.base_currency, "recurring_journal", sched.name,
                ref=f"recurring_journal:{sched.id}"))
            cur = _advance_date(cur, sched.frequency)
    return events


def payroll_monthly_net(company_id):
    """Estimated monthly net payroll cash-out from employee master
    data (basic + allowances - fixed deductions - employee insurance/
    tax shares). Variable items are unknowable in advance."""
    from app.models.payroll import Employee, EmployeeStatus
    total, count = 0.0, 0
    for emp in Employee.query.filter_by(company_id=company_id).all():
        if emp.status != EmployeeStatus.ACTIVE or not emp.is_active:
            continue
        basic = float(emp.basic_salary or 0)
        net = (basic + float(emp.allowances or 0)
               - float(emp.deductions or 0)
               - basic * float(emp.insurance_rate or 0) / 100.0
               - basic * float(emp.income_tax_rate or 0) / 100.0)
        if net > 0.01:
            total += net
            count += 1
    return _f(total), count


def _payday(year, month, day):
    return date(year, month, min(max(int(day or 28), 1),
                                 monthrange(year, month)[1]))


def _payroll_events(company, today, horizon_end):
    from app.models.payroll import EmployeeAccrual, PayrollRun
    events = []
    net, count = payroll_monthly_net(company.id)
    if net > 0.01:
        run_periods = {(r.period_year, r.period_month)
                       for r in PayrollRun.query.filter_by(
                           company_id=company.id).all()}
        year, month = today.year, today.month
        for _ in range(6):
            when = _payday(year, month,
                           getattr(company, "payroll_payday_day", 28))
            if when > horizon_end:
                break
            # A month already run is actuals/accrual, not forecast;
            # a payday already past without a run is assumed paid
            # (or will surface via accruals once run).
            if when >= today and (year, month) not in run_periods:
                events.append(_event(
                    when, "out", net, company.base_currency, "payroll",
                    f"رواتب {month}/{year} ({count} موظف)",
                    ref=f"payroll:{year}-{month:02d}"))
            month += 1
            if month > 12:
                month, year = 1, year + 1
    for acc in EmployeeAccrual.query.filter_by(
            company_id=company.id).all():
        if acc.remaining > 0.01:
            events.append(_event(
                None, "out", acc.remaining, company.base_currency,
                "payroll_accrual",
                "مستحقات رواتب غير مسددة",
                party=acc.employee.name if acc.employee else None,
                ref=f"employee_accrual:{acc.id}"))
    return events


def _open_item_events(company):
    from app.models.open_item import OpenItem, SETTLEABLE_STATUSES
    events, excluded = [], []
    for item in OpenItem.query.filter(
            OpenItem.company_id == company.id,
            OpenItem.status.in_(SETTLEABLE_STATUSES)).all():
        if item.remaining <= 0.01:
            continue
        direction = OPEN_ITEM_DIRECTIONS.get(item.kind)
        ev = _event(item.due_date, direction or "out", item.remaining,
                    company.base_currency, "open_item",
                    item.description or item.kind,
                    ref=f"open_item:{item.id}",
                    note=None if direction else
                    f"نوع غير مصنف الاتجاه: {item.kind}")
        (events if direction else excluded).append(ev)
    return events, excluded


def _manual_events(company_id):
    from app.models.cashflow import CashflowManualItem
    return [_event(m.due_date, m.direction, m.amount, m.currency,
                   "manual", m.title, ref=f"manual:{m.id}",
                   note=m.note)
            for m in CashflowManualItem.query.filter_by(
                company_id=company_id).all()]


# ─── Assembly ───────────────────────────────────────────────────────
def build_forecast(company, today=None, weeks=WEEKS):
    """13 weekly buckets + an overdue 'due now' bucket, per currency.

    Returns dict: today, horizon_end, opening (base), base_currency,
    currencies {code: {opening, has_opening, buckets[], totals,
    first_negative}}, events (in-horizon, sorted), undated, excluded,
    beyond_horizon {code: {in, out, count}}.
    Bucket: {label_ar, start, end, is_overdue, in, out, net, closing,
    events[]}. Closing chains from the opening balance (base) or
    from zero cumulative net (foreign, labelled has_opening=False).
    """
    from app.services.time import today_in_company_tz
    today = today or today_in_company_tz(company)
    horizon_end = today + timedelta(days=weeks * 7 - 1)

    inv_events, counted = _invoice_events(company.id)
    contract_events, undated = _contract_events(company, counted)
    bill_events, materialised = _vendor_bill_events(company.id)
    open_events, excluded = _open_item_events(company)
    all_events = (
        inv_events + contract_events + bill_events
        + _recurring_vendor_events(company.id, today, horizon_end,
                                   materialised)
        + _recurring_invoice_events(company, horizon_end)
        + _recurring_journal_events(company, horizon_end)
        + _payroll_events(company, today, horizon_end)
        + open_events + _manual_events(company.id))

    opening = opening_balance(company.id, today)
    base = (company.base_currency or "SAR").upper()

    def bucket_index(when):
        if when is None or when < today:
            return 0  # overdue / due now
        return 1 + (when - today).days // 7

    currencies = {}
    beyond = {}
    in_horizon = []
    for ev in all_events:
        idx = bucket_index(ev["date"])
        if idx > weeks:
            slot = beyond.setdefault(ev["currency"],
                                     {"in": 0.0, "out": 0.0, "count": 0})
            slot[ev["direction"]] = _f(slot[ev["direction"]]
                                       + ev["amount"])
            slot["count"] += 1
            continue
        in_horizon.append(ev)
        cur = currencies.setdefault(ev["currency"], None)
        if cur is None:
            buckets = [{
                "label_ar": "مستحق الآن (متأخر)", "start": None,
                "end": today - timedelta(days=1), "is_overdue": True,
                "in": 0.0, "out": 0.0, "net": 0.0, "closing": 0.0,
                "events": [],
            }]
            for i in range(weeks):
                start = today + timedelta(days=7 * i)
                buckets.append({
                    "label_ar": f"أسبوع {i + 1}",
                    "start": start, "end": start + timedelta(days=6),
                    "is_overdue": False, "in": 0.0, "out": 0.0,
                    "net": 0.0, "closing": 0.0, "events": [],
                })
            cur = currencies[ev["currency"]] = {
                "currency": ev["currency"],
                "opening": opening if ev["currency"] == base else 0.0,
                "has_opening": ev["currency"] == base,
                "buckets": buckets,
            }
        bucket = cur["buckets"][idx]
        bucket[ev["direction"]] = _f(bucket[ev["direction"]]
                                     + ev["amount"])
        bucket["events"].append(ev)

    # Base currency always present, even with no events.
    if base not in currencies:
        buckets = [{
            "label_ar": "مستحق الآن (متأخر)", "start": None,
            "end": today - timedelta(days=1), "is_overdue": True,
            "in": 0.0, "out": 0.0, "net": 0.0, "closing": 0.0,
            "events": [],
        }] + [{
            "label_ar": f"أسبوع {i + 1}",
            "start": today + timedelta(days=7 * i),
            "end": today + timedelta(days=7 * i + 6),
            "is_overdue": False, "in": 0.0, "out": 0.0, "net": 0.0,
            "closing": 0.0, "events": [],
        } for i in range(weeks)]
        currencies[base] = {"currency": base, "opening": opening,
                            "has_opening": True, "buckets": buckets}

    for cur in currencies.values():
        running = cur["opening"]
        first_negative = None
        for bucket in cur["buckets"]:
            bucket["net"] = _f(bucket["in"] - bucket["out"])
            running = _f(running + bucket["net"])
            bucket["closing"] = running
            bucket["events"].sort(
                key=lambda e: (e["date"] or date.min, e["label"]))
            if first_negative is None and running < -0.005:
                first_negative = bucket
        cur["first_negative"] = first_negative
        cur["totals"] = {
            "in": _f(sum(b["in"] for b in cur["buckets"])),
            "out": _f(sum(b["out"] for b in cur["buckets"])),
            "closing": cur["buckets"][-1]["closing"],
            "recognition_pending_in": _f(sum(
                e["amount"] for b in cur["buckets"] for e in b["events"]
                if e["recognition_pending"] and e["direction"] == "in")),
        }

    in_horizon.sort(key=lambda e: (e["date"] or date.min, e["label"]))
    return {
        "today": today, "horizon_end": horizon_end, "weeks": weeks,
        "base_currency": base, "opening": opening,
        "currencies": currencies, "events": in_horizon,
        "undated": undated, "excluded": excluded,
        "beyond_horizon": beyond,
        "payroll_payday_day": getattr(company, "payroll_payday_day", 28),
    }


def forecast_enabled(company):
    return bool(getattr(company, "cashflow_forecast_enabled", True)
                and not getattr(
                    company, "cashflow_forecast_superadmin_disabled",
                    False))


def maybe_notify_negative(company, forecast):
    """Internal bell (deduped 7 days per company) when the base-
    currency closing balance is projected negative. No email, no
    WhatsApp. Returns number of notifications created."""
    base = forecast["currencies"].get(forecast["base_currency"])
    if not base or base["first_negative"] is None:
        return 0
    from app.models.opsflow_extras import Notification, NotificationKind
    from app.models.user import user_companies
    since = datetime.utcnow() - timedelta(days=7)
    recent = Notification.query.filter(
        Notification.company_id == company.id,
        Notification.kind == NotificationKind.CASHFLOW_NEGATIVE.value,
        Notification.created_at >= since).first()
    if recent:
        return 0
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == company.id,
            user_companies.c.role.in_(
                ("owner", "admin", "accountant", "ceo")))).fetchall()
    bucket = base["first_negative"]
    when = ("مستحق الآن" if bucket["is_overdue"] else
            f"{bucket['label_ar']} ({bucket['start']} → {bucket['end']})")
    from app.services.opsflow_extras import notify
    created = 0
    for row in rows:
        notify(row.user_id, company_id=company.id,
               kind=NotificationKind.CASHFLOW_NEGATIVE,
               title="⚠ رصيد نقدي متوقع بالسالب",
               body=(f"توقع التدفق النقدي: رصيد الإقفال المتوقع "
                     f"{bucket['closing']:,.2f} في {when}. "
                     f"راجع شاشة توقع التدفق النقدي."),
               link_url="/reports/cashflow-forecast")
        created += 1
    return created


def superadmin_overview():
    """Cross-company visibility: enabled state + nearest projected
    negative bucket (base currency) per company."""
    from app.models.company import Company
    rows = []
    for co in (Company.query.filter(Company.deleted_at.is_(None))
               .order_by(Company.id).all()):
        enabled = forecast_enabled(co)
        negative = None
        opening = None
        if enabled:
            fc = build_forecast(co)
            base = fc["currencies"][fc["base_currency"]]
            opening = base["opening"]
            if base["first_negative"] is not None:
                b = base["first_negative"]
                negative = {"label_ar": b["label_ar"],
                            "start": b["start"], "closing": b["closing"]}
        rows.append({
            "company": co, "enabled": enabled,
            "company_enabled": bool(getattr(
                co, "cashflow_forecast_enabled", True)),
            "superadmin_disabled": bool(getattr(
                co, "cashflow_forecast_superadmin_disabled", False)),
            "payroll_payday_day": getattr(co, "payroll_payday_day", 28),
            "opening": opening, "first_negative": negative,
        })
    return rows
