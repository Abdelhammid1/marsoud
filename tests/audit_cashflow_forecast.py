#!/usr/bin/env python3
"""MARSOUD-CASHFLOW-FORECAST-01 (Abdelhamid 2026-12-17) — company-wide
13-week cash-flow forecast (batch D, item 5).

Checks:
  1. Opening balance from cash/bank *_base columns only (paused and
     future entries excluded; raw debit ignored).
  2. Anti-double-count: installments capped at invoice balance (no
     balance+installments), recognition-pending flag (first payment).
  3. Contract payment behind its live invoice counted once; draft
     contract invoice falls back to the payment; undated scheduled
     listed, undated due bucketed as due-now.
  4. Recurring vendor occurrence materialised into a real bill (and
     the seed bill) counted once; recurring customer invoice period
     already executed skipped, due = issue+30.
  5. Recurring journals: cash templates only, non-cash excluded.
  6. Payroll payday setting (31 clamped to Feb 28), monthly net,
     unpaid accruals due-now; open-item direction map + unknown
     kind excluded.
  7. Buckets: overdue + 13 weeks, closing chain arithmetic, beyond
     horizon excluded, currencies never mixed (EGP has no opening).
  8. Tenant isolation (company B never leaks into A).
  9. Negative-balance bell dedup (second call creates nothing).
 10. Routes: forecast page + manual add/delete + viewer cannot add,
     Excel/PDF export, company settings field, superadmin page +
     kill switch.
"""
import os
import sys
from pathlib import Path
from datetime import date, datetime, timedelta

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []
S = {}
TODAY = date(2027, 1, 15)


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _setup():
    from app import db
    from app.models import Company, Plan, User, user_companies
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    for name in ("__CFF_A__", "__CFF_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("cff-%@x.test")
    plan = Plan.query.filter_by(code="__cff__").first()
    if not plan:
        plan = Plan(code="__cff__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["accounting", "sales", "purchases", "reports",
                      "crm", "contracts", "hr"])
    db.session.flush()

    def _company(name, sub):
        c = Company(name=name, base_currency="SAR", vat_rate=15,
                    subdomain=sub, plan_id=plan.id,
                    intended_plan_id=plan.id, timezone="Asia/Riyadh",
                    weekend_days="4,5", payroll_payday_day=31,
                    subscription_started_at=datetime.utcnow(),
                    subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(c); db.session.flush()
        return c

    a = _company("__CFF_A__", "cffa")
    b = _company("__CFF_B__", "cffb")

    def _user(email, company_id=None, role=None, superadmin=False):
        from app.services.legal import get_terms_version
        u = User(email=email,
                 password_hash=generate_password_hash(
                     "x", method="pbkdf2:sha256"),
                 full_name=email.split("@")[0], is_active=True,
                 is_superadmin=superadmin,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        db.session.add(u); db.session.flush()
        if company_id:
            db.session.execute(user_companies.insert().values(
                user_id=u.id, company_id=company_id, role=role))
        return u

    owner = _user("cff-owner@x.test", a.id, "owner")
    viewer = _user("cff-viewer@x.test", a.id, "viewer")
    bowner = _user("cff-bowner@x.test", b.id, "owner")
    admin = _user("cff-admin@x.test", superadmin=True)
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, viewer=viewer.id,
             bowner=bowner.id, admin=admin.id)
    _fixtures()


def _fixtures():
    from app import db
    from app.models import (
        Account, AccountType, NormalSide, Company, Customer, Vendor,
        Invoice, InvoiceStatus, VendorBill, VendorBillStatus,
        JournalEntry, JournalLine)
    from app.models.invoice_installment import InvoiceInstallment
    from app.models.contract import (
        Contract, ContractPayment, ContractStatus, PaymentStatus)
    from app.models.recurring_bill import RecurringBill
    from app.models.recurring_invoice import (
        RecurringInvoice, RecurringInvoiceLog, REC_INV_ACTION_EXECUTE)
    from app.models.journal_extras import (
        JournalTemplate, JournalTemplateLine, RecurringJournal,
        RecurrenceFrequency)
    from app.models.payroll import Employee, EmployeeStatus, EmployeeAccrual
    from app.models.open_item import OpenItem, OpenItemStatus
    from app.models.cashflow import CashflowManualItem

    cid = S["a"]
    company = db.session.get(Company, cid)

    def acc(code, name, typ, side, parent=None, postable=True):
        row = Account(company_id=cid, code=code, name=name, name_ar=name,
                      type=typ, normal_side=side,
                      parent_id=parent.id if parent else None,
                      is_postable=postable, is_active=True)
        db.session.add(row); db.session.flush()
        return row

    cash = acc("1110", "النقدية", AccountType.ASSET, NormalSide.DEBIT)
    banks = acc("1120", "البنوك", AccountType.ASSET, NormalSide.DEBIT,
                postable=False)
    bank = acc("1121", "بنك", AccountType.ASSET, NormalSide.DEBIT,
               parent=banks)
    equity = acc("3300", "أرباح مبقاة", AccountType.EQUITY,
                 NormalSide.CREDIT)
    expense = acc("5100", "مصروف", AccountType.EXPENSE, NormalSide.DEBIT)
    S.update(cash=cash.id, bank=bank.id, equity=equity.id,
             expense=expense.id)

    def entry(when, lines, active=True):
        e = JournalEntry(company_id=cid, date=when, description="cff",
                         is_active=active)
        db.session.add(e); db.session.flush()
        for account_id, debit, credit, debit_base, credit_base in lines:
            db.session.add(JournalLine(
                entry_id=e.id, account_id=account_id, debit=debit,
                credit=credit, debit_base=debit_base,
                credit_base=credit_base))
        db.session.flush()
        return e

    # Opening: cash base 10000 (raw debit deliberately different) +
    # bank base 5000. Paused + future entries must not count.
    entry(TODAY - timedelta(days=1), [
        (cash.id, 999, 0, 10000, 0), (bank.id, 5000, 0, 5000, 0),
        (equity.id, 0, 15000, 0, 15000)])
    entry(TODAY - timedelta(days=1), [
        (cash.id, 777, 0, 777, 0), (equity.id, 0, 777, 0, 777)],
        active=False)
    entry(TODAY + timedelta(days=5), [
        (cash.id, 888, 0, 888, 0), (equity.id, 0, 888, 0, 888)])

    cust = Customer(company_id=cid, name="عميل أ")
    vend = Vendor(company_id=cid, name="مورد أ")
    db.session.add_all([cust, vend]); db.session.flush()
    S.update(customer=cust.id, vendor=vend.id)

    def invoice(number, total, paid, due, status, currency="SAR", **kw):
        inv = Invoice(company_id=cid, customer_id=cust.id, number=number,
                      issue_date=TODAY - timedelta(days=10), due_date=due,
                      currency=currency, total=total, paid_amount=paid,
                      status=status, **kw)
        db.session.add(inv); db.session.flush()
        return inv

    # 1: balance 1000, installments 600+600 -> capped 600+400, pending
    inv1 = invoice("CFF-1", 1200, 200, TODAY + timedelta(days=3),
                   InvoiceStatus.PARTIALLY_PAID,
                   recognition_basis="first_payment", recognized_amount=0)
    # recognition_pending needs no recognized_at; paid>0 would normally
    # recognise, so use a second untouched pending invoice instead:
    inv1.recognition_basis = "accrual"
    inv1p = invoice("CFF-1P", 300, 0, TODAY + timedelta(days=3),
                    InvoiceStatus.SENT,
                    recognition_basis="first_payment",
                    recognized_amount=0, pending_credit_amount=50)
    for seq, days in ((1, 3), (2, 10)):
        db.session.add(InvoiceInstallment(
            invoice_id=inv1.id, sequence_no=seq, amount=600,
            due_date=TODAY + timedelta(days=days), status="PENDING"))
    # 2: EGP overdue; 3: beyond horizon
    invoice("CFF-2", 500, 0, TODAY - timedelta(days=2),
            InvoiceStatus.SENT, currency="EGP",
            recognition_basis="accrual")
    invoice("CFF-3", 300, 0, TODAY + timedelta(days=100),
            InvoiceStatus.SENT, recognition_basis="accrual")

    # Contract: payment behind live invoice / draft invoice / undated
    contract = Contract(company_id=cid, customer_id=cust.id,
                        title="عقد أ", value=10000, currency="SAR",
                        start_date=TODAY, status=ContractStatus.ACTIVE)
    db.session.add(contract); db.session.flush()
    inv4 = invoice("CFF-4", 2000, 0, TODAY + timedelta(days=5),
                   InvoiceStatus.SENT, recognition_basis="accrual")
    inv5 = invoice("CFF-5", 1500, 0, TODAY + timedelta(days=6),
                   InvoiceStatus.DRAFT)
    for title, amount, due, status, inv in (
            ("دفعة مفوترة", 2000, TODAY + timedelta(days=5),
             PaymentStatus.INVOICED, inv4),
            ("دفعة مسودة", 1500, TODAY + timedelta(days=6),
             PaymentStatus.INVOICED, inv5),
            ("دفعة بلا تاريخ", 900, None, PaymentStatus.SCHEDULED, None),
            ("دفعة مستحقة بلا تاريخ", 700, None, PaymentStatus.DUE, None)):
        db.session.add(ContractPayment(
            company_id=cid, contract_id=contract.id, title=title,
            amount=amount, due_date=due, status=status,
            invoice_id=inv.id if inv else None, trigger="fixed_date"))

    def bill(number, total, paid, due, status, **kw):
        row = VendorBill(company_id=cid, vendor_id=vend.id, number=number,
                         issue_date=due, due_date=due, currency="SAR",
                         total=total, paid_amount=paid, status=status, **kw)
        db.session.add(row); db.session.flush()
        return row

    bill("VB-1", 800, 300, TODAY - timedelta(days=1),
         VendorBillStatus.POSTED)
    seed = bill("VB-SEED", 400, 0, TODAY + timedelta(days=20),
                VendorBillStatus.POSTED)
    tpl1 = RecurringBill(company_id=cid, source_bill_id=seed.id,
                         vendor_id=vend.id, amount=400, currency="SAR",
                         interval_unit="MONTH", interval_count=1,
                         start_date=TODAY + timedelta(days=20), active=True)
    db.session.add(tpl1); db.session.flush()
    tpl2 = RecurringBill(company_id=cid, source_bill_id=seed.id,
                         vendor_id=vend.id, amount=250, currency="SAR",
                         interval_unit="MONTH", interval_count=1,
                         start_date=TODAY + timedelta(days=7), active=True)
    db.session.add(tpl2); db.session.flush()
    bill("VB-MAT", 250, 0, TODAY + timedelta(days=7),
         VendorBillStatus.POSTED, recurring_bill_id=tpl2.id,
         recurring_occurrence_date=TODAY + timedelta(days=7))

    # Recurring customer invoice: first period already executed.
    sched = RecurringInvoice(
        company_id=cid, customer_id=cust.id, name="اشتراك شهري",
        items_json='[{"description":"x","quantity":1,"unit_price":1000}]',
        tax_rate=15, frequency="MONTHLY",
        next_run_date=TODAY + timedelta(days=1), is_active=True)
    db.session.add(sched); db.session.flush()
    db.session.add(RecurringInvoiceLog(
        recurring_id=sched.id, action=REC_INV_ACTION_EXECUTE,
        period_posted=TODAY + timedelta(days=1), invoice_id=inv1.id))

    # Recurring journals: one cash, one non-cash.
    for name, lines in (
            ("إيجار نقدي", [(expense.id, 900, 0), (cash.id, 0, 900)]),
            ("إهلاك غير نقدي", [(expense.id, 400, 0), (equity.id, 0, 400)])):
        tpl = JournalTemplate(company_id=cid, name=name, is_active=True)
        db.session.add(tpl); db.session.flush()
        for account_id, debit, credit in lines:
            db.session.add(JournalTemplateLine(
                template_id=tpl.id, account_id=account_id,
                debit=debit, credit=credit))
        db.session.add(RecurringJournal(
            company_id=cid, template_id=tpl.id, name=name,
            frequency=RecurrenceFrequency.MONTHLY,
            next_run_date=TODAY + timedelta(days=2), is_active=True))

    emp = Employee(company_id=cid, name="موظف أ",
                   status=EmployeeStatus.ACTIVE, is_active=True,
                   basic_salary=6000, allowances=500, deductions=500)
    db.session.add(emp); db.session.flush()
    db.session.add(EmployeeAccrual(company_id=cid, employee_id=emp.id,
                                   amount=1000, paid_amount=250))

    for kind, amount, due in (
            ("accrued_expense", 350, TODAY + timedelta(days=4)),
            ("accrued_revenue", 450, TODAY + timedelta(days=4)),
            ("dividend", 200, None),
            ("prepaid", 999, TODAY + timedelta(days=4))):
        db.session.add(OpenItem(
            company_id=cid, kind=kind, description=kind,
            account_id=equity.id, original_amount=amount,
            settled_amount=0, status=OpenItemStatus.OPEN, due_date=due))

    db.session.add_all([
        CashflowManualItem(company_id=cid, title="ضريبة يدوية",
                           direction="out", amount=123, currency="SAR",
                           due_date=TODAY + timedelta(days=1)),
        CashflowManualItem(company_id=cid, title="يدوي جنيه",
                           direction="in", amount=50, currency="EGP",
                           due_date=TODAY + timedelta(days=1)),
        # Company B noise that must never leak into A.
        CashflowManualItem(company_id=S["b"], title="B-SECRET",
                           direction="in", amount=999999, currency="SAR",
                           due_date=TODAY + timedelta(days=1)),
    ])
    db.session.commit()
    S["company_obj"] = company.id


def _forecast():
    from app import db
    from app.models import Company
    from app.services.cashflow_forecast import build_forecast
    return build_forecast(db.session.get(Company, S["a"]), today=TODAY)


def _events(data, source=None, currency="SAR"):
    return [e for e in data["events"]
            if e["currency"] == currency
            and (source is None or e["source"] == source)]


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for cid in (S.get("a"), S.get("b")):
        if cid:
            teardown_company(cid)
    teardown_users("cff-%@x.test")


def _client(uid, cid=None):
    from flask import current_app, g
    for k in ("_login_user", "active_company", "user_companies",
              "impersonating", "_marsoud_perm_cache"):
        g.pop(k, None)
    c = current_app.test_client()
    with c.session_transaction() as sess:
        sess["_user_id"] = str(uid)
        sess["_fresh"] = True
        if cid:
            sess["active_company_id"] = cid
    return c


@check("1. opening balance *_base cash/bank only")
def _():
    data = _forecast()
    assert data["opening"] == 15000.0, data["opening"]
    return "opening 15000 (paused/future/raw excluded)"


@check("2. installments capped at balance + pending-first-payment flag")
def _():
    data = _forecast()
    inst = _events(data, "installment")
    assert [e["amount"] for e in inst] == [600.0, 400.0], inst
    assert not [e for e in _events(data, "invoice")
                if "CFF-1 " in e["label"] or e["label"] == "فاتورة CFF-1"]
    pending = [e for e in data["events"] if e["recognition_pending"]]
    assert len(pending) == 1 and pending[0]["amount"] == 250.0, pending
    sar = data["currencies"]["SAR"]
    assert sar["totals"]["recognition_pending_in"] == 250.0
    return "600+400 capped; pending 300-50 credit=250 flagged"


@check("3. contract payment vs invoice anti-double-count")
def _():
    data = _forecast()
    payments = _events(data, "contract_payment")
    amounts = sorted(e["amount"] for e in payments)
    assert amounts == [700.0, 1500.0], payments
    draft = [e for e in payments if e["amount"] == 1500.0][0]
    assert draft["is_draft"]
    inv4 = [e for e in _events(data, "invoice") if "CFF-4" in e["label"]]
    assert len(inv4) == 1 and inv4[0]["amount"] == 2000.0
    assert len(data["undated"]) == 1 and data["undated"][0]["amount"] == 900.0
    overdue = data["currencies"]["SAR"]["buckets"][0]
    assert any(e["amount"] == 700.0 and e["source"] == "contract_payment"
               for e in overdue["events"])
    return "invoiced once via invoice; draft via payment; undated listed"


@check("4. recurring templates vs materialised documents")
def _():
    data = _forecast()
    rec_vb = _events(data, "recurring_vendor_bill")
    # tpl1: seed occurrence suppressed, next month projected.
    # tpl2: materialised occurrence suppressed, next month projected.
    assert sorted(e["amount"] for e in rec_vb) == [250.0, 250.0, 400.0, 400.0], rec_vb
    bills = _events(data, "vendor_bill")
    assert sorted(e["amount"] for e in bills) == [250.0, 400.0, 500.0], bills
    rec_inv = _events(data, "recurring_invoice")
    assert rec_inv and all(e["amount"] == 1150.0 for e in rec_inv), rec_inv
    assert all(e["date"] > TODAY + timedelta(days=31) for e in rec_inv), rec_inv
    return "materialised/seed/executed counted once; due=issue+30"


@check("5. recurring journals cash-only")
def _():
    data = _forecast()
    rj = _events(data, "recurring_journal")
    assert rj and all(e["amount"] == 900.0 and e["direction"] == "out"
                      for e in rj), rj
    assert not [e for e in data["events"] if "إهلاك" in e["label"]]
    return f"{len(rj)} cash rent events, depreciation excluded"


@check("6. payroll payday clamp + accrual + open-item directions")
def _():
    data = _forecast()
    payroll = _events(data, "payroll")
    assert [e["date"] for e in payroll] == [
        date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)], payroll
    assert all(e["amount"] == 6000.0 for e in payroll)
    accrual = _events(data, "payroll_accrual")
    assert len(accrual) == 1 and accrual[0]["amount"] == 750.0
    overdue = data["currencies"]["SAR"]["buckets"][0]
    assert any(e["source"] == "payroll_accrual" for e in overdue["events"])
    oi = {(e["label"], e["direction"]) for e in _events(data, "open_item")}
    assert oi == {("accrued_expense", "out"), ("accrued_revenue", "in"),
                  ("dividend", "out")}, oi
    assert len(data["excluded"]) == 1
    assert data["excluded"][0]["amount"] == 999.0
    return "payday 31->Feb28, net 6000, accrual 750, prepaid excluded"


@check("7. buckets, closing chain, horizon, currency separation")
def _():
    data = _forecast()
    sar = data["currencies"]["SAR"]
    assert len(sar["buckets"]) == 14
    assert sar["buckets"][0]["is_overdue"]
    running = sar["opening"]
    for bucket in sar["buckets"]:
        assert bucket["net"] == round(bucket["in"] - bucket["out"], 2)
        running = round(running + bucket["net"], 2)
        assert bucket["closing"] == running, bucket
    assert data["beyond_horizon"]["SAR"]["in"] == 300.0
    egp = data["currencies"]["EGP"]
    assert egp["has_opening"] is False and egp["opening"] == 0.0
    assert egp["buckets"][0]["in"] == 500.0  # overdue EGP invoice
    assert egp["totals"]["in"] == 550.0      # + manual 50, never in SAR
    assert sar["first_negative"] is not None, sar["totals"]
    return (f"14 buckets, chain ok, EGP separate, first negative "
            f"{sar['first_negative']['label_ar']} "
            f"{sar['first_negative']['closing']}")


@check("8. tenant isolation")
def _():
    data = _forecast()
    assert not [e for e in data["events"] if "B-SECRET" in e["label"]]
    assert all(e["amount"] != 999999.0 for e in data["events"])
    return "company B manual item absent from A"


@check("9. negative-balance bell dedup")
def _():
    from app import db
    from app.models import Company, Notification
    from app.services.cashflow_forecast import maybe_notify_negative
    company = db.session.get(Company, S["a"])
    data = _forecast()
    first = maybe_notify_negative(company, data)
    second = maybe_notify_negative(company, data)
    assert first >= 1 and second == 0, (first, second)
    count = Notification.query.filter_by(
        company_id=S["a"], kind="CASHFLOW_NEGATIVE").count()
    assert count == first, count
    return f"{first} bell(s), second call deduped"


@check("10. routes, manual items, export, settings, superadmin")
def _():
    from app import db
    from app.models import Company
    from app.models.cashflow import CashflowManualItem
    from app.services.export import export_report
    c = _client(S["owner"], S["a"])
    r = c.get("/reports/cashflow-forecast")
    assert r.status_code == 200, r.status_code
    body = r.get_data(as_text=True)
    assert "توقع التدفق النقدي" in body and "الفواتير الجايّة" in body
    assert "بانتظار أول دفعة" in body
    r = c.post("/reports/cashflow-forecast/manual", data={
        "title": "بند من الشاشة", "direction": "out", "amount": "10",
        "currency": "SAR",
        "due_date": (date.today() + timedelta(days=1)).isoformat()})
    assert r.status_code in (200, 302), r.status_code
    item = CashflowManualItem.query.filter_by(
        company_id=S["a"], title="بند من الشاشة").first()
    assert item is not None
    # Viewer has reports.view but not journals.create.
    v = _client(S["viewer"], S["a"])
    assert v.get("/reports/cashflow-forecast").status_code == 200
    v.post("/reports/cashflow-forecast/manual", data={
        "title": "بند مشاهد", "direction": "out", "amount": "10",
        "currency": "SAR",
        "due_date": (date.today() + timedelta(days=1)).isoformat()})
    assert CashflowManualItem.query.filter_by(
        company_id=S["a"], title="بند مشاهد").first() is None
    c = _client(S["owner"], S["a"])  # fresh perm cache after viewer
    r = c.post(f"/reports/cashflow-forecast/manual/{item.id}/delete",
               follow_redirects=True)
    assert r.status_code == 200, r.status_code
    assert "حُذف البند اليدوي" in r.get_data(as_text=True), \
        r.get_data(as_text=True)[:2000]
    db.session.expire_all()
    assert db.session.get(CashflowManualItem, item.id) is None

    company = db.session.get(Company, S["a"])
    for fmt in ("excel", "pdf"):
        buf, filename, mime = export_report(
            company, "cashflow-forecast", fmt, None, date.today())
        assert buf.getvalue(), fmt
        assert filename.startswith("cashflow-forecast-"), filename

    from app.services.url_ids import encode_id
    r = c.get(f"/companies/{encode_id(S['a'])}/edit")
    assert r.status_code == 200, r.status_code
    assert "payroll_payday_day" in r.get_data(as_text=True)

    admin = _client(S["admin"])
    r = admin.get("/admin/cashflow-forecast")
    assert r.status_code == 200, r.status_code
    assert "__CFF_A__" in r.get_data(as_text=True)
    r = admin.post(f"/admin/cashflow-forecast/{S['a']}/toggle")
    assert r.status_code in (200, 302)
    db.session.expire_all()
    assert db.session.get(
        Company, S["a"]).cashflow_forecast_superadmin_disabled is True
    admin.post(f"/admin/cashflow-forecast/{S['a']}/toggle")
    db.session.expire_all()
    assert db.session.get(
        Company, S["a"]).cashflow_forecast_superadmin_disabled is False
    return "page/manual/viewer/export/settings/superadmin toggle ok"


def main():
    from app import create_app
    app = create_app()
    passed = failed = 0
    with app.app_context():
        _setup()
        try:
            for label, fn in CHECKS:
                try:
                    detail = fn()
                    passed += 1
                    print(f"PASS {label} — {detail}")
                except Exception as e:
                    failed += 1
                    import traceback
                    traceback.print_exc()
                    print(f"FAIL {label} — {e}")
        finally:
            _teardown()
    print(f"\n{passed}/{passed + failed} checks passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
