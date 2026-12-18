#!/usr/bin/env python3
"""MARSOUD-MOBILE-UX18-01 (Abdelhamid 2026-12-18) audit —
batch 3 of 3, items 13-18.

Backend (throwaway SQLite, no real sends):
  item 13 notifications unread filter / total / read-all isolation.
  item 14 /me access map (treasury/inventory/hr/settings) + badges,
          member hidden from hr/settings.
  item 16 approvals context_ar, next, decided history, PO reject
          records decider.
  item 18 draft invoice PUT edit (draft only, currency frozen,
          isolation), invoice PDF, my/requests + balances + cancel
          guards, payslip PDF ownership.
Flutter (static): items 13-18 surfaces, guided empties + retry,
agents stages/failed-retry, honest nav, footer verbatim.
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
_tmp = tempfile.mkdtemp(prefix="marsoud-mobile-ux18-audit-")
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


def _json(r):
    return json.loads(r.data.decode("utf-8"))


def _no_network(*args, **kwargs):
    raise AssertionError("real network/SMTP attempt in audit")


urllib.request.urlopen = _no_network
smtplib.SMTP = _no_network
smtplib.SMTP_SSL = _no_network


def _call(method, path, token, body=None):
    return getattr(app.test_client(), method)(
        path, json=body or {},
        headers={"Authorization": f"Bearer {token}"})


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
        AdvanceRequest, AdvanceRequestStatus, Company, Customer,
        Employee, EmployeeStatus, Invoice, InvoiceItem,
        InvoiceStatus, LeaveBalance, LeaveRequest,
        LeaveRequestStatus, LeaveType, Notification, PayrollLine,
        PayrollRun, Plan, PurchaseOrder, PurchaseOrderStatus,
        User, Vendor, user_companies,
    )
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles import set_membership_role
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__ux18b3__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["hr", "cash_custody", "purchases", "reports",
                      "crm", "sales", "accounting", "settings",
                      "inventory", "treasury", "whatsapp"])
    db.session.add(plan)
    db.session.flush()

    def make_company(name, sub):
        co = Company(
            name=name, base_currency="SAR", vat_rate=15,
            subdomain=sub, plan_id=plan.id,
            intended_plan_id=plan.id, timezone="Asia/Riyadh",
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

    a = make_company("__UX18B3_A__", "ux18b3a")
    b = make_company("__UX18B3_B__", "ux18b3b")
    owner = make_user("ux18b3-owner@x.test", a.id, "owner")
    member = make_user("ux18b3-member@x.test", a.id, "team_member")
    owner_b = make_user("ux18b3-ownerb@x.test", b.id, "owner")
    db.session.commit()
    tok = generate_token(owner, "audit")[0]
    tok_m = generate_token(member, "audit")[0]
    tok_b = generate_token(owner_b, "audit")[0]
    today = date.today()
    seed_default_coa(a.id)

    # ── fixtures: employees ──────────────────────────────────
    emp_m = Employee(company_id=a.id, name="موظف الطلبات",
                     user_id=member.id, status=EmployeeStatus.ACTIVE)
    emp_o = Employee(company_id=a.id, name="المدير",
                     user_id=owner.id, status=EmployeeStatus.ACTIVE)
    db.session.add_all([emp_m, emp_o])
    db.session.flush()

    # ── item 13: notifications ───────────────────────────────
    n1 = Notification(company_id=a.id, user_id=owner.id,
                      kind="task", title="مهمة جديدة")
    n2 = Notification(company_id=a.id, user_id=owner.id,
                      kind="invoice", title="فاتورة",
                      read_at=datetime.utcnow())
    n3 = Notification(company_id=a.id, user_id=owner.id,
                      kind="lead", title="ليد جديد")
    nm = Notification(company_id=a.id, user_id=member.id,
                      kind="task", title="مهمة الموظف")
    db.session.add_all([n1, n2, n3, nm])
    db.session.commit()
    r = _get(f"/api/v1/notifications?company_id={a.id}", tok)
    d = _json(r)
    check("notifications total + unread_count real",
          r.status_code == 200 and d["total"] == 3
          and d["unread_count"] == 2 and len(d["items"]) == 3)
    r = _get(f"/api/v1/notifications?company_id={a.id}"
             "&unread_only=1", tok)
    d = _json(r)
    check("notifications unread filter",
          len(d["items"]) == 2 and d["unread_count"] == 2
          and all(i["read_at"] is None for i in d["items"]))
    r = _call("post", f"/api/v1/notifications/{nm.id}/read"
              f"?company_id={a.id}", tok, {})
    check("mark-read other user notification 404",
          r.status_code == 404)
    r = _call("post", f"/api/v1/notifications/read-all"
              f"?company_id={a.id}", tok, {})
    check("mark all read updates only own unread",
          r.status_code == 200 and _json(r)["updated"] == 2)
    r = _get(f"/api/v1/notifications?company_id={a.id}", tok_m)
    check("member notification still unread after owner read-all",
          _json(r)["unread_count"] == 1)

    # ── item 14: /me access + badges ─────────────────────────
    r = _get(f"/api/v1/me?company_id={a.id}", tok)
    d = _json(r)
    check("me access has treasury/inventory/hr/settings keys",
          all(k in d["access"] for k in
              ("treasury", "inventory", "hr", "settings")))
    check("owner hr+settings allowed, badges present",
          d["access"]["hr"]["allowed"] is True
          and d["access"]["settings"]["allowed"] is True
          and d["badges"]["notifications"] == 0
          and "approvals" in d["badges"])
    r = _get(f"/api/v1/me?company_id={a.id}", tok_m)
    d = _json(r)
    check("member hr+settings hidden (honest nav)",
          d["access"]["hr"]["allowed"] is False
          and d["access"]["settings"]["allowed"] is False
          and d["badges"]["notifications"] == 1)

    # ── item 16: approvals context/next/decided ──────────────
    lt = LeaveType(company_id=a.id, name="سنوية")
    db.session.add(lt)
    db.session.flush()
    db.session.add(LeaveBalance(
        employee_id=emp_m.id, leave_type_id=lt.id,
        year=today.year, balance_days=Decimal("21"),
        used_days=Decimal("5")))
    leave = LeaveRequest(
        company_id=a.id, employee_id=emp_m.id,
        leave_type_id=lt.id,
        start_date=today + timedelta(days=7),
        end_date=today + timedelta(days=9),
        days_count=Decimal("3"),
        status=LeaveRequestStatus.PENDING,
        created_at=datetime.utcnow() - timedelta(days=2))
    adv = AdvanceRequest(
        company_id=a.id, employee_id=emp_m.id,
        amount=Decimal("2000"), reason="ظرف طارئ",
        status=AdvanceRequestStatus.PENDING,
        created_at=datetime.utcnow() - timedelta(days=1))
    vendor = Vendor(company_id=a.id, name="مورد تجريبي")
    db.session.add_all([leave, adv, vendor])
    db.session.flush()
    po = PurchaseOrder(
        company_id=a.id, number="PO-B3-1", vendor_id=vendor.id,
        status=PurchaseOrderStatus.REQUESTED, currency="SAR",
        total=Decimal("5000"), requested_by_id=member.id,
        created_at=datetime.utcnow())
    db.session.add(po)
    db.session.commit()

    r = _get(f"/api/v1/approvals/leave/{leave.id}"
             f"?company_id={a.id}", tok)
    d = _json(r)
    check("approval detail carries requester context_ar",
          r.status_code == 200
          and len(d["approval"].get("context_ar") or []) > 0)
    check("approval detail next is oldest other pending",
          d.get("next") is not None
          and d["next"]["type"] == "advance"
          and d["next"]["id"] == adv.id)
    r = _get(f"/api/v1/approvals?company_id={a.id}&state=bogus",
             tok)
    check("approvals unknown state 400", r.status_code == 400)
    r = _call("post",
              f"/api/v1/approvals/leave/{leave.id}/decision"
              f"?company_id={a.id}", tok,
              {"decision": "reject", "reason": "ضغط عمل",
               "confirm": True})
    d = _json(r)
    check("decision response carries next",
          r.status_code == 200 and d.get("next") is not None
          and d["next"]["type"] == "advance")
    r = _get(f"/api/v1/approvals?company_id={a.id}"
             "&state=decided", tok)
    items = _json(r)["approvals"]
    check("decided history shows my rejection + note",
          any(i["type"] == "leave" and i["id"] == leave.id
              and i["status_label_ar"] == "مرفوض"
              for i in items))
    r = _call("post",
              f"/api/v1/approvals/purchase_order/{po.id}/decision"
              f"?company_id={a.id}", tok,
              {"decision": "reject", "reason": "سعر مرتفع",
               "confirm": True})
    check("PO reject decision ok", r.status_code == 200)
    db.session.expire_all()
    po2 = db.session.get(PurchaseOrder, po.id)
    check("PO reject records decider + reason",
          po2.approved_by_id == owner.id
          and po2.approved_at is not None
          and (po2.rejected_reason or "") != "")
    r = _get(f"/api/v1/approvals?company_id={a.id}"
             "&state=decided", tok)
    check("decided history includes PO with review note",
          any(i["type"] == "purchase_order" and i["id"] == po.id
              for i in _json(r)["approvals"]))

    # ── item 18: draft invoice edit + PDF ────────────────────
    cust = Customer(company_id=a.id, name="عميل مسودة",
                    phone="0501111111", is_active=True)
    db.session.add(cust)
    db.session.flush()
    draft = Invoice(company_id=a.id, number="INV-B3-DRAFT",
                    customer_id=cust.id, issue_date=today,
                    due_date=today + timedelta(days=5),
                    currency="EGP", total=Decimal("100"),
                    status=InvoiceStatus.DRAFT)
    sent = Invoice(company_id=a.id, number="INV-B3-SENT",
                   customer_id=cust.id, issue_date=today,
                   due_date=today + timedelta(days=5),
                   currency="SAR", total=Decimal("100"),
                   status=InvoiceStatus.SENT)
    db.session.add_all([draft, sent])
    db.session.flush()
    db.session.add(InvoiceItem(
        invoice_id=draft.id, company_id=a.id,
        description="بند أصلي", quantity=Decimal("1"),
        unit_price=Decimal("100"), line_total=Decimal("100")))
    db.session.commit()
    body = {
        "customer_id": cust.id, "currency": "SAR",
        "issue_date": today.isoformat(),
        "due_date": (today + timedelta(days=10)).isoformat(),
        "tax_rate": 0, "notes": "بعد التعديل",
        "use_installments": False,
        "items": [{"description": "بند معدّل", "quantity": 2,
                   "unit_price": 150}],
    }
    r = _call("put", f"/api/v1/invoices/{draft.id}"
              f"?company_id={a.id}", tok, body)
    check("draft invoice PUT edit ok", r.status_code == 200)
    db.session.expire_all()
    inv2 = db.session.get(Invoice, draft.id)
    check("draft edit applied, currency frozen EGP",
          inv2.currency == "EGP"
          and float(inv2.total) == 300.0
          and inv2.items[0].description == "بند معدّل")
    r = _call("put", f"/api/v1/invoices/{sent.id}"
              f"?company_id={a.id}", tok, body)
    check("sent invoice edit refused 422 not_draft",
          r.status_code == 422
          and _json(r).get("code") == "not_draft")
    r = _call("put", f"/api/v1/invoices/{draft.id}"
              f"?company_id={b.id}", tok_b, body)
    check("draft edit isolated across companies",
          r.status_code == 404)
    r = _get(f"/api/v1/invoices/{draft.id}?company_id={a.id}",
             tok)
    d = _json(r)["invoice"]
    check("invoice detail edit prefill fields",
          d.get("can_edit") is True
          and "internal_notes" in d and "pending_plan" in d
          and d["items"][0]["description"] == "بند معدّل")
    r = _get(f"/api/v1/invoices/{draft.id}/pdf"
             f"?company_id={a.id}", tok)
    check("invoice PDF 200 %PDF",
          r.status_code == 200
          and r.data[:4] == b"%PDF")
    r = _get(f"/api/v1/invoices/{draft.id}/pdf"
             f"?company_id={b.id}", tok_b)
    check("invoice PDF isolated", r.status_code == 404)

    # ── item 18: my requests + balances + cancel ─────────────
    leave2 = LeaveRequest(
        company_id=a.id, employee_id=emp_m.id,
        leave_type_id=lt.id,
        start_date=today + timedelta(days=20),
        end_date=today + timedelta(days=21),
        days_count=Decimal("2"),
        status=LeaveRequestStatus.PENDING)
    db.session.add(leave2)
    db.session.commit()
    r = _get(f"/api/v1/my/requests?company_id={a.id}", tok_m)
    d = _json(r)
    reqs = {(x["type"], x["id"]): x for x in d["requests"]}
    check("my requests unified with Arabic status",
          r.status_code == 200
          and reqs[("leave", leave.id)]["status_label_ar"]
          == "تم الرفض"
          and reqs[("leave", leave2.id)]["status_label_ar"]
          == "بانتظار قرار المدير"
          and reqs[("leave", leave2.id)]["can_cancel"] is True
          and reqs[("advance", adv.id)]["can_cancel"] is False)
    check("my requests leave balances remaining",
          len(d["leave_balances"]) == 1
          and d["leave_balances"][0]["remaining"] == 16.0
          and d["leave_balances"][0]["granted"] == 21.0)
    r = _call("post",
              f"/api/v1/my/requests/leave/{leave2.id}/cancel"
              f"?company_id={a.id}", tok_m, {})
    check("cancel my request needs confirm guard",
          r.status_code == 400
          and _json(r).get("code") == "confirmation_required")
    r = _call("post",
              f"/api/v1/my/requests/advance/{adv.id}/cancel"
              f"?company_id={a.id}", tok_m, {"confirm": True})
    check("advance cancel honestly not_cancellable",
          r.status_code == 422
          and _json(r).get("code") == "not_cancellable")
    r = _call("post",
              f"/api/v1/my/requests/leave/{leave.id}/cancel"
              f"?company_id={a.id}", tok_m, {"confirm": True})
    check("decided request cancel refused 422",
          r.status_code == 422
          and _json(r).get("code") == "already_decided")
    r = _call("post",
              f"/api/v1/my/requests/leave/{leave2.id}/cancel"
              f"?company_id={a.id}", tok, {"confirm": True})
    check("other employee request cancel 404",
          r.status_code == 404)
    r = _call("post",
              f"/api/v1/my/requests/leave/{leave2.id}/cancel"
              f"?company_id={a.id}", tok_m, {"confirm": True})
    check("cancel pending leave ok", r.status_code == 200)
    db.session.expire_all()
    check("cancelled status persisted",
          db.session.get(LeaveRequest, leave2.id).status
          == LeaveRequestStatus.CANCELLED)

    # ── item 18: payslip PDF ownership ───────────────────────
    run = PayrollRun(company_id=a.id, period_year=today.year,
                     period_month=today.month)
    db.session.add(run)
    db.session.flush()
    line = PayrollLine(run_id=run.id, employee_id=emp_m.id,
                       basic=Decimal("5000"),
                       allowances=Decimal("500"))
    db.session.add(line)
    db.session.commit()
    r = _get(f"/api/v1/my/payslip/{line.id}?company_id={a.id}",
             tok_m)
    check("payslip PDF own 200 %PDF",
          r.status_code == 200 and r.data[:4] == b"%PDF")
    r = _get(f"/api/v1/my/payslip/{line.id}?company_id={a.id}",
             tok)
    check("payslip PDF other employee 404",
          r.status_code == 404)

# ── Flutter static checks ────────────────────────────────────
def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


notif = read("mobile/lib/features/notifications/"
             "notifications_screen.dart")
check("13 notifications chips/read-all/instant nav/grouping",
      "غير مقروء" in notif and "تحديد الكل كمقروء" in notif
      and "unawaited" in notif and "اليوم" in notif
      and "عرض كل الإشعارات" in notif)
shell = read("mobile/lib/features/home/home_shell.dart")
check("14 drawer gated + company switcher from top name",
      "capKey" in shell and "_pickCompany" in shell)
more = read("mobile/lib/features/company/company_screens.dart")
check("14 More search/badges/web badge/gating",
      "InstantSearchField" in more and "على الويب" in more
      and "badge" in more and "capKey" in more)
dash = read("mobile/lib/features/dashboard/dashboard_screen.dart")
check("14 dashboard gated KPI/tiles",
      "capabilities" in dash.lower() or "caps" in dash)
section = read("mobile/lib/widgets/section_card.dart")
ux = read("mobile/lib/widgets/ux_helpers.dart")
check("15 guided EmptyState action + RetryButton",
      "actionLabel" in section and "RetryButton" in ux
      and "حاول مرة أخرى" in ux)
import glob as _glob
pull = []
for _f in _glob.glob(str(ROOT / "mobile/lib/**/*.dart"),
                     recursive=True):
    if "اسحب للأسفل للمحاولة" in Path(_f).read_text(
            encoding="utf-8"):
        pull.append(_f)
check("15 no pull-to-retry-only error text left", not pull)
appr = read("mobile/lib/features/approvals/approvals_screen.dart")
check("16 approvals tabs/age/context/next/local removal",
      "بانتظار قرارك" in appr and "حسمتها" in appr
      and "ageAr" in appr and "سياق صاحب الطلب" in appr
      and "التالي" in appr and "_decidedLocally" in appr)
agents = read("mobile/lib/features/agents/agents_screen.dart")
check("17 agents stages + failed retry, no bare spinner text",
      "_stages" in agents and "لم تُرسل — اضغط للإعادة" in agents
      and "_retryFailed" in agents
      and "الوكيل بيجهّز الرد" not in agents)
inv_new = read("mobile/lib/features/invoices/"
               "invoice_new_screen.dart")
invoices = read("mobile/lib/features/invoices/invoices_screen.dart")
router = read("mobile/lib/app/router.dart")
check("18 draft edit route/form + invoice PDF share guard",
      "/invoices/:id/edit" in router
      and "editInvoiceId" in inv_new
      and "تعديل مسودة" in inv_new
      and "تعديل المسودة" in invoices
      and "confirmSharePdf" in invoices
      and "/pdf" in invoices)
req = read("mobile/lib/features/requests/requests_screen.dart")
check("18 my requests status/balance/cancel in app",
      "طلباتي وحالتها" in req and "رصيد إجازتي" in req
      and "cancelMyRequest" in req)
acct = read("mobile/lib/features/my_account/"
            "my_account_screen.dart")
check("18 payslip PDF share guard",
      "confirmSharePdf" in acct and "/api/v1/my/payslip/" in acct)
pdf_share = read("mobile/lib/data/pdf_share.dart")
check("18 pdf share never auto-sends wording",
      "لن يُرسل شيء" in pdf_share or "لن يُرسل" in invoices)
fmt = read("mobile/lib/utils/format.dart")
check("16 ageAr helper Arabic ages",
      "ageAr" in fmt and "منذ" in fmt)
theme = read("mobile/lib/app/theme.dart")
check("Rubik kept", "Rubik" in theme)
check("Manasety footer link verbatim",
      "https://manasety.ai/business?utm_source=Marsoudapp"
      in read("mobile/lib/app/env.dart"))

print(f"\n{N[0] - len(FAILURES)}/{N[0]} ✓")
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
