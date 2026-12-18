#!/usr/bin/env python3
"""MARSOUD-MOBILE-APPROVALS-REPORTS-01 (Abdelhamid 2026-12-17)
audit — batch 4: manager approvals + basic reports on mobile.

Approvals: unified inbox over the SAME web services (leave +
late-permission via hr_required roles, advance requests via
advances.manage, cash/item custody via custody.manage, purchase
orders via purchase_orders.approve), each type gated by
can_access() on its web endpoint (permission + plan + overrides),
company-isolated, detail, approve/reject behind the explicit
confirmation guard, rejection reason mandatory, unauthorized
roles see only what they may decide (and nothing they may not).
The web system does not forbid self-approval, so mobile mirrors
web and flags is_own_request instead of inventing a stricter rule.

Reports: read-only period summary + drill-down item lists,
reusing services/reports.py (income_statement, aging_report) and
services/cashflow_forecast.build_forecast; sales/collection,
receivables overdue, leads + conversion (web own-scope for reps),
tasks + completion (web task visibility), upcoming cashflow.
Every seeded number below is asserted exactly.

NO REAL SENDS: SMTP removed + smtplib/urlopen patched to raise.
Throwaway SQLite DB.
"""
import json
import os
import smtplib
import sys
import tempfile
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-mobile-appr-rep-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []
N = [0]


def check(label, cond):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def _get(path, token):
    return app.test_client().get(
        path, headers={"Authorization": f"Bearer {token}"})


def _post(path, token, body):
    return app.test_client().post(
        path, json=body,
        headers={"Authorization": f"Bearer {token}"})


def _json(r):
    return json.loads(r.data.decode("utf-8"))


def _no_network(*args, **kwargs):
    raise AssertionError("real network/SMTP attempt in audit")


urllib.request.urlopen = _no_network
smtplib.SMTP = _no_network
smtplib.SMTP_SSL = _no_network

with app.app_context():
    db.create_all()
    from sqlalchemy import text as _text
    db.session.execute(_text(
        "CREATE TABLE IF NOT EXISTS api_token_windows ("
        "token_id INTEGER NOT NULL, "
        "window_start_utc DATETIME NOT NULL, "
        "count INTEGER NOT NULL DEFAULT 0, "
        "PRIMARY KEY (token_id, window_start_utc))"))
    db.session.commit()

    from app.models import (
        Account, AdvanceRequest, CashCustodyRequest, Company,
        CustodyHolderType, Customer, Employee, Invoice,
        InvoiceStatus, ItemCustodyRequest, CustodyItem, Lead,
        LeadStatus, LeaveBalance, LeaveRequest, LeaveType,
        LatePermissionRequest, Payment, Plan, PurchaseOrder,
        PurchaseOrderItem, Task, TaskStatus, User, Vendor,
        user_companies,
    )
    from app.models.journal import JournalEntry, JournalLine
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles import set_membership_role
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__mobap__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["hr", "cash_custody", "purchases", "reports",
                      "crm", "sales", "accounting", "settings"])
    plan_min = Plan(code="__mobap_min__", name="P2", name_ar="P2",
                    allowed_subitems=None)
    plan_min.set_modules(["crm", "settings"])
    db.session.add_all([plan, plan_min])
    db.session.flush()

    def make_company(name, sub, plan_row):
        co = Company(
            name=name, base_currency="SAR", vat_rate=15,
            subdomain=sub, plan_id=plan_row.id,
            intended_plan_id=plan_row.id, timezone="Asia/Riyadh",
            weekend_days="4,5",
            subscription_started_at=datetime.utcnow(),
            subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(co)
        db.session.flush()
        ensure_roles_ready_for_company(co.id)
        return co

    def make_user(email, company_id, role):
        u = User(email=email, full_name=email.split("@")[0],
                 is_active=True,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        u.set_password("x-password-123")
        db.session.add(u)
        db.session.flush()
        db.session.execute(user_companies.insert().values(
            user_id=u.id, company_id=company_id, role=role))
        db.session.commit()
        set_membership_role(u.id, company_id, role)
        return u

    a = make_company("__MOBAP_A__", "mobapa", plan)
    b = make_company("__MOBAP_B__", "mobapb", plan)
    c = make_company("__MOBAP_C__", "mobapc", plan_min)
    owner = make_user("mobap-owner@x.test", a.id, "owner")
    hr = make_user("mobap-hr@x.test", a.id, "hr_manager")
    accountant = make_user("mobap-acc@x.test", a.id, "accountant")
    member = make_user("mobap-member@x.test", a.id, "team_member")
    rep = make_user("mobap-rep@x.test", a.id, "sales_rep")
    owner_b = make_user("mobap-ownerb@x.test", b.id, "owner")
    owner_c = make_user("mobap-ownerc@x.test", c.id, "owner")
    db.session.commit()
    tok = {u.id: generate_token(u, "audit")[0] for u in (
        owner, hr, accountant, member, rep, owner_b, owner_c)}

    today = date.today()
    seed_default_coa(a.id)
    seed_default_coa(b.id)

    emp = Employee(company_id=a.id, name="موظف الاختبار",
                   user_id=member.id)
    emp_b = Employee(company_id=b.id, name="موظف شركة أخرى")
    db.session.add_all([emp, emp_b])
    db.session.flush()

    # ── Approval seeds (company A: one pending of each type,
    #    plus a second leave to reject and a second advance to
    #    reject; company B: one leave for isolation) ──────────
    leave_type = LeaveType(company_id=a.id, name="إجازة سنوية",
                           is_paid=True, is_active=True)
    db.session.add(leave_type)
    db.session.flush()
    db.session.add(LeaveBalance(
        employee_id=emp.id, leave_type_id=leave_type.id,
        year=today.year, balance_days=Decimal("30"),
        used_days=Decimal("0")))
    leave_ok = LeaveRequest(
        company_id=a.id, employee_id=emp.id,
        leave_type_id=leave_type.id,
        start_date=today + timedelta(days=7),
        end_date=today + timedelta(days=8),
        days_count=Decimal("2"), reason="ظروف عائلية",
        created_by=member.id)
    leave_reject = LeaveRequest(
        company_id=a.id, employee_id=emp.id,
        leave_type_id=leave_type.id,
        start_date=today + timedelta(days=20),
        end_date=today + timedelta(days=20),
        days_count=Decimal("1"), reason="مشوار",
        created_by=owner.id)  # own-request flag (web allows)
    perm_req = LatePermissionRequest(
        company_id=a.id, employee_id=emp.id,
        request_date=today + timedelta(days=1),
        hours_count=Decimal("2"), reason="موعد طبي",
        created_by=member.id)
    advance_ok = AdvanceRequest(
        company_id=a.id, employee_id=emp.id,
        amount=Decimal("1200"), reason="التزامات",
        created_by=member.id)
    advance_reject = AdvanceRequest(
        company_id=a.id, employee_id=emp.id,
        amount=Decimal("300"), reason="طوارئ",
        created_by=member.id)
    custody_req = CashCustodyRequest(
        company_id=a.id, holder_type=CustodyHolderType.EMPLOYEE,
        employee_id=emp.id, amount=Decimal("800"),
        purpose="مشتريات مكتب", created_by=member.id)
    item = CustodyItem(company_id=a.id, name="لابتوب اختبار",
                       serial_number="SN-1", is_active=True)
    db.session.add(item)
    db.session.flush()
    item_req = ItemCustodyRequest(
        company_id=a.id, item_id=item.id,
        holder_type=CustodyHolderType.EMPLOYEE,
        employee_id=emp.id, purpose="عمل ميداني",
        created_by=member.id)
    vendor = Vendor(company_id=a.id, name="مورد الاختبار",
                    is_active=True)
    db.session.add(vendor)
    db.session.flush()
    po = PurchaseOrder(
        company_id=a.id, number="PO-9001", vendor_id=vendor.id,
        currency="SAR", issue_date=today,
        expected_date=today + timedelta(days=5),
        subtotal=Decimal("1000"), tax_rate=Decimal("15"),
        tax_amount=Decimal("150"), total=Decimal("1150"),
        requested_by_id=member.id)
    db.session.add(po)
    db.session.flush()
    db.session.add(PurchaseOrderItem(
        purchase_order_id=po.id, description="أوراق طباعة",
        quantity=Decimal("10"), unit_price=Decimal("100"),
        line_total=Decimal("1000")))
    leave_type_b = LeaveType(company_id=b.id, name="سنوية",
                             is_paid=True, is_active=True)
    db.session.add(leave_type_b)
    db.session.flush()
    leave_b = LeaveRequest(
        company_id=b.id, employee_id=emp_b.id,
        leave_type_id=leave_type_b.id,
        start_date=today + timedelta(days=3),
        end_date=today + timedelta(days=3),
        days_count=Decimal("1"), created_by=owner_b.id)
    db.session.add_all([leave_ok, leave_reject, perm_req,
                        advance_ok, advance_reject, custody_req,
                        item_req, leave_b])
    db.session.commit()

    # ── Reports seeds (company A) ─────────────────────────────
    cust = Customer(company_id=a.id, name="عميل التقارير",
                    is_active=True)
    db.session.add(cust)
    db.session.flush()
    inv_overdue = Invoice(
        company_id=a.id, number="INV-R1", customer_id=cust.id,
        issue_date=today, due_date=today - timedelta(days=1),
        currency="SAR", total=Decimal("1000"),
        paid_amount=Decimal("400"), status=InvoiceStatus.SENT)
    inv_paid = Invoice(
        company_id=a.id, number="INV-R2", customer_id=cust.id,
        issue_date=today, due_date=today + timedelta(days=10),
        currency="SAR", total=Decimal("500"),
        paid_amount=Decimal("500"), status=InvoiceStatus.PAID)
    inv_draft = Invoice(
        company_id=a.id, number="INV-R3", customer_id=cust.id,
        issue_date=today, due_date=today + timedelta(days=10),
        currency="SAR", total=Decimal("999"),
        paid_amount=Decimal("0"), status=InvoiceStatus.DRAFT)
    db.session.add_all([inv_overdue, inv_paid, inv_draft])
    db.session.flush()
    db.session.add_all([
        Payment(invoice_id=inv_overdue.id, company_id=a.id,
                amount=Decimal("400"), payment_date=today),
        Payment(invoice_id=inv_paid.id, company_id=a.id,
                amount=Decimal("500"), payment_date=today),
    ])
    # Income: revenue 2000, expense 500, cash net +1500.
    def account(code):
        return Account.query.filter_by(
            company_id=a.id, code=code).first()
    entry = JournalEntry(company_id=a.id, date=today,
                         description="قيد تقارير الاختبار",
                         created_by=owner.id)
    db.session.add(entry)
    db.session.flush()
    for code, debit, credit in (("1110", 2000, 0), ("4100", 0, 2000),
                                ("5100", 500, 0), ("1110", 0, 500)):
        db.session.add(JournalLine(
            entry_id=entry.id, account_id=account(code).id,
            debit=Decimal(debit), credit=Decimal(credit),
            debit_base=Decimal(debit), credit_base=Decimal(credit)))
    # Leads: 4 created today (won+converted / new / lost /
    # contacted-by-rep).
    db.session.add_all([
        Lead(company_id=a.id, client_name="ليد رابح",
             phone="0500000001", service_needed="نظام",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=LeadStatus.WON,
             expected_value=Decimal("10000"),
             converted_at=datetime.utcnow()),
        Lead(company_id=a.id, client_name="ليد جديد",
             phone="0500000002", service_needed="نظام",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=LeadStatus.NEW_LEAD,
             expected_value=Decimal("5000")),
        Lead(company_id=a.id, client_name="ليد خاسر",
             phone="0500000003", service_needed="نظام",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=LeadStatus.LOST),
        Lead(company_id=a.id, client_name="ليد المندوب",
             phone="0500000004", service_needed="نظام",
             assigned_to_id=rep.id, created_by_id=rep.id,
             status=LeadStatus.CONTACTED,
             expected_value=Decimal("3000")),
    ])
    # Tasks: 4 created today, 2 completed today, 2 open (1 overdue).
    db.session.add_all([
        Task(company_id=a.id, title="مهمة منجزة",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=TaskStatus.DONE,
             completed_at=datetime.utcnow()),
        Task(company_id=a.id, title="مهمة متأخرة",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=TaskStatus.TODO,
             deadline=today - timedelta(days=1)),
        Task(company_id=a.id, title="مهمة جارية",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=TaskStatus.IN_PROGRESS,
             deadline=today + timedelta(days=1)),
        Task(company_id=a.id, title="مهمة العضو المنجزة",
             assigned_to_id=member.id, created_by_id=owner.id,
             status=TaskStatus.DONE,
             completed_at=datetime.utcnow()),
        Task(company_id=b.id, title="مهمة شركة أخرى",
             assigned_to_id=owner_b.id, created_by_id=owner_b.id,
             status=TaskStatus.TODO),
    ])
    db.session.commit()

    base_a = f"company_id={a.id}"

    # ── 1) Reports summary: exact seeded numbers ──────────────
    r = _get(f"/api/v1/reports/summary?period=month&{base_a}",
             tok[owner.id])
    check("reports summary 200 for owner", r.status_code == 200)
    data = _json(r)
    sc = data["sales_collection"]
    check("sales/collection numbers match seed",
          sc["invoices_count"] == 2 and sc["invoices_total"] == 1500
          and sc["collected_count"] == 2
          and sc["collected_total"] == 900
          # aging_report (web) also ages the 999 draft into
          # "current" — mobile mirrors web exactly, no parallel
          # receivables logic (documented in system-map).
          and sc["outstanding_total"] == 1599
          and sc["overdue_total"] == 600
          and sc["overdue_count"] == 1)
    inc = data["income"]
    check("income numbers match seed",
          inc["revenue"] == 2000 and inc["expenses"] == 500
          and inc["net"] == 1500)
    rec = data["receivables"]
    check("receivables aging matches seed",
          rec["total"] == 1599 and rec["current"] == 999
          and rec["overdue"] == 600 and rec["d30"] == 600
          and rec["customers_count"] == 1)
    leads = data["leads"]
    check("leads + conversion match seed",
          leads["created_count"] == 4 and leads["won_count"] == 1
          and leads["lost_count"] == 1
          and leads["converted_count"] == 1
          and leads["conversion_rate_pct"] == 25.0
          and leads["open_count"] == 2
          and leads["open_expected_value"] == 8000)
    tasks = data["tasks"]
    check("tasks + completion match seed (company B excluded)",
          tasks["created_count"] == 4
          and tasks["completed_count"] == 2
          and tasks["completion_rate_pct"] == 50.0
          and tasks["open_count"] == 2
          and tasks["overdue_count"] == 1
          and tasks["in_progress_count"] == 1)
    cf = data["cashflow"]
    check("upcoming cashflow matches seed",
          cf["opening"] == 1500 and cf["in_total"] == 600
          and cf["out_total"] == 0 and cf["closing"] == 2100
          and cf["buckets"][0]["is_overdue"] is True
          and cf["buckets"][0]["in"] == 600)

    # Drill-down lists behind the numbers.
    r = _get(f"/api/v1/reports/invoices/items?period=month&{base_a}",
             tok[owner.id])
    items = _json(r)["items"]
    check("invoices drill-down lists seeded invoices w/ routes",
          {i["id"] for i in items} == {inv_overdue.id, inv_paid.id}
          and all(i["route"].startswith("/invoices/")
                  for i in items))
    r = _get("/api/v1/reports/invoices/items?period=month"
             f"&kind=overdue&{base_a}", tok[owner.id])
    check("overdue drill-down is only the overdue invoice",
          [i["id"] for i in _json(r)["items"]] == [inv_overdue.id])
    r = _get(f"/api/v1/reports/payments/items?period=month&{base_a}",
             tok[owner.id])
    check("payments drill-down sums to collected",
          sum(i["amount"] for i in _json(r)["items"]) == 900)
    r = _get(f"/api/v1/reports/receivables/items?{base_a}",
             tok[owner.id])
    items = _json(r)["items"]
    check("receivables drill-down is the seeded customer",
          len(items) == 1 and items[0]["id"] == cust.id
          and items[0]["amount"] == 1599
          and items[0]["route"] == f"/customers/{cust.id}")
    r = _get(f"/api/v1/reports/leads/items?period=month&{base_a}",
             tok[owner.id])
    check("leads drill-down lists 4 seeded leads",
          _json(r)["count"] == 4)
    r = _get("/api/v1/reports/tasks/items?period=month"
             f"&kind=overdue&{base_a}", tok[owner.id])
    items = _json(r)["items"]
    check("overdue tasks drill-down lists 1",
          len(items) == 1 and items[0]["title"] == "مهمة متأخرة")
    r = _get(f"/api/v1/reports/cashflow/items?{base_a}", tok[owner.id])
    check("cashflow drill-down has the overdue invoice event",
          any(i["amount"] == 600 for i in _json(r)["items"]))

    # Period filter: custom empty past period -> zeros.
    r = _get("/api/v1/reports/summary?period=custom"
             f"&from=2020-01-01&to=2020-01-31&{base_a}",
             tok[owner.id])
    data = _json(r)
    check("custom past period zeroes period numbers",
          data["sales_collection"]["invoices_count"] == 0
          and data["leads"]["created_count"] == 0
          and data["tasks"]["created_count"] == 0)
    r = _get(f"/api/v1/reports/summary?period=bogus&{base_a}",
             tok[owner.id])
    check("unknown period refused", r.status_code == 400)

    # Section gating: member sees tasks only (own scope),
    # rep sees own leads only, plan-min owner loses financial.
    r = _get(f"/api/v1/reports/summary?period=month&{base_a}",
             tok[member.id])
    data = _json(r)
    check("member: financial/leads/cashflow sections denied",
          r.status_code == 200
          and data["sections"]["financial"]["allowed"] is False
          and data["sections"]["leads"]["allowed"] is False
          and data["sections"]["cashflow"]["allowed"] is False
          and "sales_collection" not in data)
    check("member: tasks scoped to own visibility",
          data["tasks"]["created_count"] == 1
          and data["tasks"]["completed_count"] == 1
          and data["tasks"]["open_count"] == 0)
    r = _get(f"/api/v1/reports/invoices/items?{base_a}",
             tok[member.id])
    check("member: financial drill-down 403", r.status_code == 403)
    r = _get(f"/api/v1/reports/summary?period=month&{base_a}",
             tok[rep.id])
    data = _json(r)
    check("rep: leads scoped to own only",
          data["leads"]["created_count"] == 1
          and data["leads"]["open_count"] == 1
          and data["leads"]["open_expected_value"] == 3000)
    r = _get(f"/api/v1/reports/summary?period=month"
             f"&company_id={c.id}", tok[owner_c.id])
    data = _json(r)
    check("plan without reports module: financial denied, "
          "crm sections stay",
          r.status_code == 200
          and data["sections"]["financial"]["allowed"] is False
          and data["sections"]["cashflow"]["allowed"] is False
          and data["sections"]["leads"]["allowed"] is True)

    # ── 2) Approvals inbox: scope by decision permission ──────
    r = _get(f"/api/v1/approvals?{base_a}", tok[owner.id])
    check("approvals inbox 200 for owner", r.status_code == 200)
    data = _json(r)
    check("owner inbox counts every pending type",
          data["total"] == 8
          and data["counts"] == {
              "leave": 2, "permission": 1, "advance": 2,
              "cash_custody": 1, "item_custody": 1,
              "purchase_order": 1})
    check("company B request never leaks into A inbox",
          all(i["id"] != leave_b.id or i["type"] != "leave"
              for i in data["approvals"])
          and "موظف شركة أخرى" not in json.dumps(
              data, ensure_ascii=False))
    own = next(i for i in data["approvals"]
               if i["type"] == "leave" and i["id"] == leave_reject.id)
    check("own request flagged (web does not forbid it)",
          own["is_own_request"] is True)
    r = _get(f"/api/v1/approvals?type=leave&{base_a}", tok[owner.id])
    check("type filter narrows inbox",
          _json(r)["count"] == 2)
    r = _get(f"/api/v1/approvals?type=bogus&{base_a}", tok[owner.id])
    check("unknown type refused", r.status_code == 400)

    r = _get(f"/api/v1/approvals?{base_a}", tok[hr.id])
    data = _json(r)
    check("hr_manager sees only leave + permission",
          data["total"] == 3
          and data["types"]["leave"]["allowed"] is True
          and data["types"]["advance"]["allowed"] is False
          and data["types"]["purchase_order"]["allowed"] is False)
    r = _get(f"/api/v1/approvals?{base_a}", tok[accountant.id])
    data = _json(r)
    check("accountant sees money types, not HR leave",
          data["types"]["leave"]["allowed"] is False
          and data["types"]["advance"]["allowed"] is True
          and data["types"]["cash_custody"]["allowed"] is True
          and data["types"]["purchase_order"]["allowed"] is True
          and data["total"] == 5)
    r = _get(f"/api/v1/approvals?{base_a}", tok[member.id])
    check("team member has no approvals inbox",
          r.status_code == 403)
    r = _get(f"/api/v1/approvals?company_id={c.id}", tok[owner_c.id])
    check("plan without hr/purchases/custody: inbox denied",
          r.status_code == 403)

    # Detail + isolation + unauthorized detail.
    r = _get(f"/api/v1/approvals/purchase_order/{po.id}?{base_a}",
             tok[owner.id])
    detail = _json(r)["approval"]
    check("PO detail carries items + totals",
          r.status_code == 200 and detail["amount"] == 1150
          and len(detail["items"]) == 1
          and detail["detail_rows"])
    r = _get(f"/api/v1/approvals/leave/{leave_b.id}?{base_a}",
             tok[owner.id])
    check("other company's request is 404", r.status_code == 404)
    r = _get(f"/api/v1/approvals/advance/{advance_ok.id}?{base_a}",
             tok[hr.id])
    check("hr_manager cannot open advance detail",
          r.status_code == 403)
    r = _get(f"/api/v1/approvals/leave/{leave_ok.id}?{base_a}",
             tok[member.id])
    check("member cannot open leave detail", r.status_code == 403)

    # ── 3) Guard: no confirm -> nothing happens ───────────────
    r = _post(f"/api/v1/approvals/leave/{leave_ok.id}/decision"
              f"?{base_a}", tok[owner.id], {"decision": "approve"})
    body = _json(r)
    check("decision without confirm refused with summary",
          r.status_code == 400
          and body.get("code") == "confirmation_required"
          and bool(body.get("summary")))
    db.session.refresh(leave_ok)
    check("unconfirmed decision changed nothing",
          leave_ok.status.value == "PENDING")
    # Reject without reason refused even with confirm.
    r = _post(f"/api/v1/approvals/leave/{leave_reject.id}/decision"
              f"?{base_a}", tok[owner.id],
              {"decision": "reject", "confirm": True})
    check("rejection without reason refused",
          r.status_code == 400
          and _json(r).get("code") == "reason_required")
    # Unauthorized decision refused.
    r = _post(f"/api/v1/approvals/advance/{advance_ok.id}/decision"
              f"?{base_a}", tok[hr.id],
              {"decision": "approve", "confirm": True, "months": 3})
    check("unauthorized approver refused", r.status_code == 403)
    r = _post(f"/api/v1/approvals/leave/{leave_b.id}/decision"
              f"?{base_a}", tok[owner.id],
              {"decision": "approve", "confirm": True})
    check("cross-company decision is 404", r.status_code == 404)

    # ── 4) Decisions through the web services ─────────────────
    r = _post(f"/api/v1/approvals/leave/{leave_ok.id}/decision"
              f"?{base_a}", tok[hr.id],
              {"decision": "approve", "confirm": True})
    check("leave approved by hr_manager",
          r.status_code == 200
          and _json(r)["approval"]["status"] == "APPROVED")
    r = _post(f"/api/v1/approvals/leave/{leave_ok.id}/decision"
              f"?{base_a}", tok[hr.id],
              {"decision": "approve", "confirm": True})
    check("already-decided request refused",
          r.status_code == 422
          and _json(r).get("code") == "already_decided")
    r = _post(f"/api/v1/approvals/leave/{leave_reject.id}/decision"
              f"?{base_a}", tok[owner.id],
              {"decision": "reject", "confirm": True,
               "reason": "ضغط عمل في تلك الفترة"})
    check("leave rejected with documented reason",
          r.status_code == 200
          and _json(r)["approval"]["status"] == "REJECTED")
    db.session.refresh(leave_reject)
    check("rejection reason stored on the request",
          leave_reject.review_note == "ضغط عمل في تلك الفترة")

    r = _post(f"/api/v1/approvals/permission/{perm_req.id}/decision"
              f"?{base_a}", tok[hr.id],
              {"decision": "approve", "confirm": True})
    check("late permission approved",
          r.status_code == 200
          and _json(r)["approval"]["status"] == "APPROVED")

    r = _post(f"/api/v1/approvals/advance/{advance_ok.id}/decision"
              f"?{base_a}", tok[accountant.id],
              {"decision": "approve", "confirm": True, "months": 4})
    body = _json(r)
    check("advance approved + disbursed in 4 installments",
          r.status_code == 200
          and body["approval"]["status"] == "APPROVED"
          and body["result"]["monthly_installment"] == 300
          and body["result"]["advance_id"])
    r = _post(
        f"/api/v1/approvals/advance/{advance_reject.id}/decision"
        f"?{base_a}", tok[accountant.id],
        {"decision": "reject", "confirm": True,
         "reason": "لديك سلفة نشطة"})
    check("advance rejected with reason",
          r.status_code == 200
          and _json(r)["approval"]["status"] == "REJECTED")

    r = _post(
        f"/api/v1/approvals/cash_custody/{custody_req.id}/decision"
        f"?{base_a}", tok[accountant.id],
        {"decision": "approve", "confirm": True})
    body = _json(r)
    check("cash custody approved + issued",
          r.status_code == 200
          and body["approval"]["status"] == "APPROVED"
          and body["result"]["amount_issued"] == 800)

    r = _post(
        f"/api/v1/approvals/item_custody/{item_req.id}/decision"
        f"?{base_a}", tok[owner.id],
        {"decision": "approve", "confirm": True,
         "condition_at_handover": "سليم"})
    check("item custody approved + handed over",
          r.status_code == 200
          and _json(r)["approval"]["status"] == "APPROVED")

    r = _post(
        f"/api/v1/approvals/purchase_order/{po.id}/decision"
        f"?{base_a}", tok[accountant.id],
        {"decision": "approve", "confirm": True})
    check("purchase order approved",
          r.status_code == 200
          and _json(r)["approval"]["status"] == "APPROVED")

    r = _get(f"/api/v1/approvals?{base_a}", tok[owner.id])
    check("inbox empties after all decisions",
          _json(r)["total"] == 0)

    # /me access map advertises both surfaces honestly.
    r = _get(f"/api/v1/me?{base_a}", tok[owner.id])
    access = _json(r)["access"]
    check("/me access: owner approvals+reports allowed",
          access["approvals"]["allowed"] is True
          and access["reports"]["allowed"] is True)
    r = _get(f"/api/v1/me?{base_a}", tok[member.id])
    access = _json(r)["access"]
    check("/me access: member approvals denied, reports allowed "
          "(tasks section)",
          access["approvals"]["allowed"] is False
          and access["reports"]["allowed"] is True)

    # ── 5) Mobile static surface ──────────────────────────────
    mobile = ROOT / "mobile" / "lib"
    appr = (mobile / "features" / "approvals"
            / "approvals_screen.dart").read_text(encoding="utf-8")
    reps = (mobile / "features" / "reports"
            / "reports_screen.dart").read_text(encoding="utf-8")
    repo_dart = (mobile / "data"
                 / "approvals_reports_repository.dart").read_text(
                     encoding="utf-8")
    router = (mobile / "app" / "router.dart").read_text(
        encoding="utf-8")
    more = (mobile / "features" / "company"
            / "company_screens.dart").read_text(encoding="utf-8")
    env = (mobile / "app" / "env.dart").read_text(encoding="utf-8")
    check("flutter routes for approvals + reports are real",
          "'/approvals'" in router and "'/reports'" in router
          and "/approvals/:type/:id" in router)
    check("repository hits the new API with confirm guard",
          "/api/v1/approvals" in repo_dart
          and "/api/v1/reports/summary" in repo_dart
          and "'confirm': true" in repo_dart)
    check("screens: Arabic labels, guided empty states, no footer (item 17)",
          "الموافقات" in appr and "لا شيء ينتظر قرارك" in appr
          and "التقارير" in reps and "DeveloperFooter" not in appr
          and "DeveloperFooter" not in reps)
    check("more screen cards open real approvals/reports",
          "'/approvals'" in more and "'/reports'" in more)
    check("developer footer link unchanged",
          "https://manasety.ai/business?utm_source=Marsoudapp"
          in env)
    emoji = [ch for ch in appr + reps if ord(ch) > 0x1F000]
    check("no emoji icons in approvals/reports screens",
          not emoji)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} checks passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
