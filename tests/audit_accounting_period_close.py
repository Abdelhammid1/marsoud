#!/usr/bin/env python3
"""MARSOUD-ACCOUNTING-PERIOD-CLOSE-01 (Abdelhamid 2026-12-17) —
إقفال الفترة المحاسبية (batch B, item 8).

Checks:
  1. NULL lock (default): backdated journal posts fine — no change
     for companies that never close.
  2. Permissions: close = owner/admin/accountant, reopen narrower
     (owner/admin), both in P + PERMISSION_CATALOG.
  3. Close through a past date: log row + balanced snapshot stored.
  4. Locked: backdated post_journal refused (Arabic message),
     today's journal allowed, reversal of an old entry dated today
     allowed.
  5. Tenant isolation: the other company still posts backdated.
  6. Pause AND reactivate inside the locked window refused.
  7. Backdated invoice send refused with no partial state (basis
     not captured); payment dated in the lock refused, paid_amount
     untouched; today's payment works.
  8. Backdated vendor bill refused, stays DRAFT.
  9. Payroll for a locked month refused before any run is created.
 10. Reopen without reason refused; accountant cannot reopen via
     route; owner without confirmation guard changes nothing; owner
     with reason + confirmation reopens (logged), backdated posts
     work again.
 11. Superadmin sees lock state per company; emergency reopen needs
     reason + confirmation and logs SUPERADMIN_REOPEN.
 12. Trial balance balanced before and after.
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
TODAY = date.today()
OLD = TODAY - timedelta(days=40)
LOCK = TODAY - timedelta(days=30)


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _setup():
    from app import db
    from app.models import Company, Customer, Plan, User, user_companies
    from app.services.seed_coa import seed_default_coa
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    for name in ("__PERIOD_A__", "__PERIOD_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("period-%@x.test")
    plan = Plan.query.filter_by(code="__period__").first()
    if not plan:
        plan = Plan(code="__period__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["accounting", "sales", "purchases", "hr",
                      "reports"])
    db.session.flush()

    def _company(name, sub):
        c = Company(name=name, base_currency="SAR", vat_rate=15,
                    subdomain=sub, plan_id=plan.id,
                    intended_plan_id=plan.id,
                    subscription_started_at=datetime.utcnow(),
                    subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(c); db.session.flush()
        seed_default_coa(c.id)
        return c

    a = _company("__PERIOD_A__", "perioda")
    b = _company("__PERIOD_B__", "periodb")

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

    owner = _user("period-owner@x.test", a.id, "owner")
    acct = _user("period-acct@x.test", a.id, "accountant")
    admin = _user("period-admin@x.test", superadmin=True)
    cust = Customer(company_id=a.id, name="Period-Customer",
                    email="pc@x.test", phone="0500000000")
    db.session.add(cust); db.session.commit()
    # System roles so DB-backed permission checks see the new codes.
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, acct=acct.id,
             admin=admin.id, cust=cust.id)


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for cid in (S.get("a"), S.get("b")):
        if cid:
            teardown_company(cid)
    teardown_users("period-%@x.test")


def _client(uid, cid=None):
    # The harness holds an outer app context across test-client
    # requests, so Flask-Login's cached user (g._login_user) would
    # leak the previous client identity into the next request.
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


def _post(cid, when, amount=100, desc="قيد اختبار إقفال"):
    from app.models import Account
    from app.services.ledger import post_journal
    cash = Account.query.filter_by(company_id=cid, code="1110").first()
    rev = Account.query.filter_by(company_id=cid, code="4100").first()
    return post_journal(
        company_id=cid, description=desc, entry_date=when,
        lines=[{"account_id": cash.id, "debit": amount, "credit": 0},
               {"account_id": rev.id, "debit": 0, "credit": amount}])


def _fresh_lock(cid):
    from app import db
    from app.models import Company
    db.session.expire_all()
    return Company.query.get(cid).accounting_locked_through


def _expect_locked(fn):
    from app import db
    from app.services.ledger import LedgerError
    try:
        fn()
    except LedgerError as e:
        db.session.rollback()
        assert "مقفلة" in str(e), str(e)
        return str(e)
    raise AssertionError("expected LedgerError (locked period)")


@check("1. NULL lock: backdated journal posts (no behaviour change)")
def _():
    from app.models import Company
    assert _fresh_lock(S["a"]) is None
    e1 = _post(S["a"], OLD, 100, "قيد قديم قبل الإقفال")
    e2 = _post(S["a"], OLD, 50, "قيد سيُوقف قبل الإقفال")
    e3 = _post(S["a"], OLD, 25, "قيد نشط داخل الفترة")
    _post(S["b"], OLD, 70, "قيد شركة أخرى")
    from app.services.journals import pause_entry
    pause_entry(e2, "إيقاف قبل الإقفال للاختبار", S["owner"])
    S.update(e1=e1.id, e2=e2.id, e3=e3.id)
    return "backdated posts ok while unlocked"


@check("2. permissions: reopen narrower than close, catalogued")
def _():
    from app.services.permissions import P
    from app.services.roles_seed import PERMISSION_CATALOG
    assert P["journals.period_close"] == {"owner", "admin",
                                          "accountant"}
    assert P["journals.period_reopen"] == {"owner", "admin"}
    assert "journals.period_close" in PERMISSION_CATALOG
    assert "journals.period_reopen" in PERMISSION_CATALOG
    return "close owner/admin/accountant; reopen owner/admin"


@check("3. close: log + balanced snapshot; trial balance balanced")
def _():
    import json
    from app.models import AccountingPeriodLockLog, Company
    from app.services.accounting_period import close_period
    from app.services.reports import trial_balance_report
    before = trial_balance_report(S["a"])
    assert before["totals"]["balanced"], before["totals"]
    log = close_period(S["a"], LOCK, S["owner"],
                       "إقفال اختباري بعد مراجعة الميزان")
    assert _fresh_lock(S["a"]) == LOCK
    snap = json.loads(log.snapshot_json)
    assert snap["balanced"] and snap["as_of"] == LOCK.isoformat()
    assert AccountingPeriodLockLog.query.filter_by(
        company_id=S["a"], action="CLOSE").count() == 1
    return f"locked through {LOCK}, snapshot Σ={snap['total_debit_base']}"


@check("4. locked: old refused, today + reversal-today allowed")
def _():
    msg = _expect_locked(lambda: _post(S["a"], OLD, 10))
    _post(S["a"], TODAY, 10, "قيد اليوم بعد الإقفال")
    from app.services.ledger import reverse_journal
    rev = reverse_journal(S["e1"], created_by=S["owner"])
    assert rev.date == TODAY and rev.is_reversal
    return f"refused: {msg[:60]}…; today + reversal ok"


@check("5. tenant isolation: other company posts backdated")
def _():
    _post(S["b"], OLD, 33, "قيد قديم لشركة غير مقفلة")
    return "company B unaffected"


@check("6. pause + reactivate inside lock refused")
def _():
    from app.models import JournalEntry
    from app.services.journals import pause_entry, reactivate_entry
    e3 = JournalEntry.query.get(S["e3"])
    _expect_locked(lambda: pause_entry(e3, "محاولة إيقاف", S["owner"]))
    assert JournalEntry.query.get(S["e3"]).is_active
    e2 = JournalEntry.query.get(S["e2"])
    _expect_locked(
        lambda: reactivate_entry(e2, "محاولة تنشيط", S["owner"]))
    assert not JournalEntry.query.get(S["e2"]).is_active
    return "pause/reactivate both refused in locked window"


@check("7. invoice/payment dated in lock refused, no partial state")
def _():
    from decimal import Decimal
    from app import db
    from app.models import Invoice, InvoiceItem, InvoiceStatus
    from app.services.invoicing import post_invoice_to_ledger, record_payment
    from app.services.numbering import next_number

    def _invoice(issue):
        inv = Invoice(company_id=S["a"],
                      number=next_number(S["a"], "INVOICE"),
                      customer_id=S["cust"], issue_date=issue,
                      due_date=issue + timedelta(days=30),
                      currency="SAR", tax_rate=15,
                      status=InvoiceStatus.DRAFT,
                      created_by_id=S["owner"])
        db.session.add(inv); db.session.flush()
        inv.items.append(InvoiceItem(
            description="خدمة", quantity=Decimal("1"),
            unit_price=Decimal("100")))
        db.session.flush(); inv.recalc(); db.session.commit()
        return inv

    old_inv = _invoice(OLD)
    _expect_locked(lambda: post_invoice_to_ledger(old_inv,
                                                  created_by=S["owner"]))
    db.session.refresh(old_inv)
    assert old_inv.recognition_basis is None, "basis must not capture"
    assert old_inv.status == InvoiceStatus.DRAFT

    inv = _invoice(TODAY)
    post_invoice_to_ledger(inv, created_by=S["owner"])
    inv.status = InvoiceStatus.SENT
    db.session.commit()
    _expect_locked(lambda: record_payment(
        inv, 50, payment_date=OLD, created_by=S["owner"],
        notify=False))
    db.session.refresh(inv)
    assert float(inv.paid_amount or 0) == 0
    record_payment(inv, 50, payment_date=TODAY,
                   created_by=S["owner"], notify=False)
    db.session.refresh(inv)
    assert float(inv.paid_amount) == 50
    return "backdated invoice/payment refused cleanly; today paid"


@check("8. vendor bill dated in lock refused, stays DRAFT")
def _():
    from decimal import Decimal
    from app import db
    from app.models import (
        Account, VendorBill, VendorBillItem, VendorBillPaymentMethod,
        VendorBillStatus,
    )
    from app.services.numbering import next_number
    from app.services.vendor_bills import post_vendor_bill
    exp = (Account.query.filter_by(company_id=S["a"])
           .filter(Account.code.like("5%"))
           .filter_by(is_postable=True).first())
    bill = VendorBill(
        company_id=S["a"], number=next_number(S["a"], "VENDOR_BILL"),
        issue_date=OLD, due_date=OLD,
        payment_method=VendorBillPaymentMethod.CASH, currency="SAR",
        tax_rate=0, status=VendorBillStatus.DRAFT)
    db.session.add(bill); db.session.flush()
    db.session.add(VendorBillItem(
        bill_id=bill.id, description="مصروف", account_id=exp.id,
        quantity=Decimal("1"), unit_price=Decimal("40"),
        line_total=Decimal("40")))
    db.session.commit()
    _expect_locked(lambda: post_vendor_bill(bill,
                                            created_by=S["owner"]))
    db.session.refresh(bill)
    assert bill.status == VendorBillStatus.DRAFT
    assert bill.journal_entry_id is None
    return "vendor bill refused, still DRAFT, no journal"


@check("9. payroll for locked month refused, no run created")
def _():
    from app.models import PayrollRun
    from app.services.payroll import run_payroll
    _expect_locked(lambda: run_payroll(
        S["a"], OLD.year, OLD.month, created_by=S["owner"],
        send_emails=False))
    assert PayrollRun.query.filter_by(company_id=S["a"]).count() == 0
    return "payroll refused before creating a run"


@check("10. reopen guards: reason, permission, confirmation")
def _():
    from app.models import AccountingPeriodLockLog, Company
    from app.services.accounting_period import reopen_period
    from app.services.ledger import LedgerError
    try:
        reopen_period(S["a"], None, S["owner"], "")
        raise AssertionError("reopen without reason must fail")
    except LedgerError:
        pass
    # Accountant lacks journals.period_reopen → route refuses.
    acct = _client(S["acct"], S["a"])
    r = acct.get("/accounting/period/")
    assert r.status_code == 200, r.status_code
    acct.post("/accounting/period/reopen", data={
        "confirm_reopen": "1", "reason": "محاولة محاسب"})
    assert _fresh_lock(S["a"]) == LOCK
    # Owner without confirmation guard → nothing changes.
    owner = _client(S["owner"], S["a"])
    owner.post("/accounting/period/reopen", data={"reason": "بلا تأكيد"})
    assert _fresh_lock(S["a"]) == LOCK
    # Owner with reason + confirmation → reopened and logged.
    owner.post("/accounting/period/reopen", data={
        "confirm_reopen": "1", "reason": "تصحيح قيد سقط سهوًا"})
    assert _fresh_lock(S["a"]) is None
    assert AccountingPeriodLockLog.query.filter_by(
        company_id=S["a"], action="REOPEN").count() == 1
    _post(S["a"], OLD, 5, "قيد قديم بعد الفتح")
    return "reason/permission/confirm guards hold; reopen logged"


@check("11. superadmin sees state; emergency reopen documented")
def _():
    from app.models import AccountingPeriodLockLog, Company
    from app.services.accounting_period import close_period
    close_period(S["a"], LOCK, S["owner"], "إقفال ثانٍ للاختبار")
    admin = _client(S["admin"])
    r = admin.get("/admin/accounting-periods")
    assert r.status_code == 200, r.status_code
    body = r.get_data(as_text=True)
    assert "__PERIOD_A__" in body and LOCK.isoformat() in body
    # No reason → still locked.
    admin.post(f"/admin/accounting-periods/{S['a']}/reopen",
               data={"confirm_reopen": "1", "reason": ""})
    assert _fresh_lock(S["a"]) == LOCK
    admin.post(f"/admin/accounting-periods/{S['a']}/reopen", data={
        "confirm_reopen": "1", "reason": "فتح طارئ بطلب المالك"})
    assert _fresh_lock(S["a"]) is None
    assert AccountingPeriodLockLog.query.filter_by(
        company_id=S["a"], action="SUPERADMIN_REOPEN").count() == 1
    return "superadmin view + documented emergency reopen"


@check("12. trial balance balanced after everything")
def _():
    from app.services.reports import trial_balance_report
    data = trial_balance_report(S["a"])
    assert data["totals"]["balanced"], data["totals"]
    return f"Σd=Σc={data['totals']['debit']}"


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
