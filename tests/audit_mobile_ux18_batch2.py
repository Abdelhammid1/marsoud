#!/usr/bin/env python3
"""MARSOUD-MOBILE-UX18-01 (Abdelhamid 2026-12-18) audit —
batch 2 of 3, items 7-12.

Backend (throwaway SQLite, no real sends):
  item 9  meeting edit/cancel (confirm guard, creator/leadership
          only, company isolation), schedule toggle + detail,
          custody settlement line + receipt photo (holder only,
          confirm guard, over-settlement refused), support
          ticket conversation + reply isolation.
  item 11 reports by_currency lines; invoice base_currency.
  item 12 role_label_ar on me/companies.
Flutter (static): quick-create folded options + sticky save
(task/lead/invoice/request), contract next-action strip +
folded sprints, lead tabs, live cards, in-dialog validation,
Arabic numerals everywhere, payment lock/full summary/quick
chips, relative dates, Arabic role, AI quota percent bar.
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
        Account, AccountType, CalendarEvent, CashCustody, Company,
        CustodyHolderType, CustodyStatus, Customer, Employee,
        Invoice, InvoiceStatus, Payment, Plan, TaskSchedule, User,
        user_companies,
    )
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles import set_membership_role
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__ux18b2__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["hr", "cash_custody", "purchases", "reports",
                      "crm", "sales", "accounting", "settings"])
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

    a = make_company("__UX18B2_A__", "ux18b2a")
    b = make_company("__UX18B2_B__", "ux18b2b")
    owner = make_user("ux18b2-owner@x.test", a.id, "owner")
    member = make_user("ux18b2-member@x.test", a.id, "team_member")
    owner_b = make_user("ux18b2-ownerb@x.test", b.id, "owner")
    db.session.commit()
    tok = generate_token(owner, "audit")[0]
    tok_m = generate_token(member, "audit")[0]
    tok_b = generate_token(owner_b, "audit")[0]
    today = date.today()
    seed_default_coa(a.id)

    # ── item 9: meetings edit/cancel ─────────────────────────
    ev = CalendarEvent(
        company_id=a.id, created_by_id=owner.id,
        title="اجتماع أصلي",
        starts_at=datetime.combine(today + timedelta(days=1),
                                   datetime.min.time())
        + timedelta(hours=10),
        location="المكتب")
    db.session.add(ev)
    db.session.commit()
    r = _call("patch", f"/api/v1/my/meetings/{ev.id}?company_id={a.id}",
              tok_m, {"title": "تعديل غير مصرح"})
    check("meeting edit forbidden for non-creator member",
          r.status_code == 403)
    r = _call("patch", f"/api/v1/my/meetings/{ev.id}?company_id={a.id}",
              tok, {"title": "اجتماع معدّل", "location": "عن بُعد"})
    check("meeting edit by creator",
          r.status_code == 200
          and _json(r)["meeting"]["title"] == "اجتماع معدّل"
          and _json(r)["meeting"]["can_edit"] is True)
    r = _call("patch", f"/api/v1/my/meetings/{ev.id}?company_id={b.id}",
              tok_b, {"title": "شركة أخرى"})
    check("meeting edit isolated across companies",
          r.status_code == 404)
    r = _call("post",
              f"/api/v1/my/meetings/{ev.id}/cancel?company_id={a.id}",
              tok, {})
    check("meeting cancel needs confirm guard",
          r.status_code == 400
          and _json(r).get("error") == "confirmation_required")
    r = _call("post",
              f"/api/v1/my/meetings/{ev.id}/cancel?company_id={a.id}",
              tok, {"confirm": True})
    check("meeting cancel with confirm", r.status_code == 200)
    r = _get(f"/api/v1/my/meetings?company_id={a.id}&days=30", tok)
    check("cancelled meeting gone from list",
          all(m["id"] != ev.id for m in _json(r)["meetings"]))

    # ── item 9: schedule detail/toggle ───────────────────────
    sched = TaskSchedule(
        company_id=a.id, title="مهمة يومية", recurrence="DAILY",
        start_date=today, end_date=today + timedelta(days=30),
        assigned_to_id=owner.id, created_by_id=owner.id,
        active=True)
    db.session.add(sched)
    db.session.commit()
    r = _get(f"/api/v1/my/schedules/{sched.id}?company_id={a.id}", tok)
    check("schedule detail 200 (schedule_id column fix)",
          r.status_code == 200
          and _json(r)["schedule"]["active"] is True)
    r = _call("post",
              f"/api/v1/my/schedules/{sched.id}/toggle"
              f"?company_id={a.id}", tok, {})
    check("schedule toggle needs confirm guard",
          r.status_code == 400)
    r = _call("post",
              f"/api/v1/my/schedules/{sched.id}/toggle"
              f"?company_id={a.id}", tok, {"confirm": True})
    check("schedule pause", r.status_code == 200
          and _json(r)["schedule"]["active"] is False)
    r = _call("post",
              f"/api/v1/my/schedules/{sched.id}/toggle"
              f"?company_id={b.id}", tok_b, {"confirm": True})
    check("schedule toggle isolated", r.status_code == 404)
    r = _call("post",
              f"/api/v1/my/schedules/{sched.id}/toggle"
              f"?company_id={a.id}", tok, {"confirm": True})
    check("schedule resume", _json(r)["schedule"]["active"] is True)

    # ── item 9: custody settlement ───────────────────────────
    emp = Employee(company_id=a.id, name="حامل العهدة",
                   user_id=owner.id)
    db.session.add(emp)
    db.session.flush()
    custody = CashCustody(
        company_id=a.id, holder_type=CustodyHolderType.EMPLOYEE,
        employee_id=emp.id, amount_issued=Decimal("1000"),
        amount_settled=Decimal("0"), status=CustodyStatus.ISSUED,
        purpose="مصاريف سفر", issued_on=today,
        settlement_due_date=today + timedelta(days=7))
    db.session.add(custody)
    db.session.commit()
    r = _get(f"/api/v1/my/custody/{custody.id}?company_id={a.id}", tok)
    d = _json(r)
    check("custody detail lines + expense accounts",
          r.status_code == 200 and d["settlement_lines"] == []
          and len(d["expense_accounts"]) > 0)
    acct_id = d["expense_accounts"][0]["id"]
    r = _call("post",
              f"/api/v1/my/custody/{custody.id}/settlement-lines"
              f"?company_id={a.id}", tok,
              {"amount": 150, "expense_account_id": acct_id})
    check("settlement line needs confirm guard",
          r.status_code == 400)
    r = _call("post",
              f"/api/v1/my/custody/{custody.id}/settlement-lines"
              f"?company_id={a.id}", tok,
              {"amount": 150, "expense_account_id": acct_id,
               "receipt_note": "بنزين", "confirm": True})
    d = _json(r)
    check("settlement line saved, status partially settled",
          r.status_code == 201 and len(d["settlement_lines"]) == 1
          and d["custody"]["amount_settled"] == 150.0)
    line_id = d["line_id"]
    r = _call("post",
              f"/api/v1/my/custody/{custody.id}/settlement-lines"
              f"?company_id={a.id}", tok,
              {"amount": 900, "expense_account_id": acct_id,
               "confirm": True})
    check("over-settlement refused", r.status_code == 400)
    r = _call("post",
              f"/api/v1/my/custody/{custody.id}/settlement-lines"
              f"?company_id={a.id}", tok_m,
              {"amount": 10, "expense_account_id": acct_id,
               "confirm": True})
    check("settlement holder-only (no employee row = 404)",
          r.status_code == 404)
    # receipt photo upload (tiny PNG), then clean the file up
    import io as _io
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
           b"\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
           b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01"
           b"\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
    r = app.test_client().post(
        f"/api/v1/my/custody/{custody.id}/settlement-lines/"
        f"{line_id}/receipt?company_id={a.id}",
        data={"file": (_io.BytesIO(png), "receipt.png")},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {tok}"})
    check("receipt photo attached to settlement line",
          r.status_code == 201 and _json(r)["receipt"]["id"] > 0)
    from app.models import Document
    doc = Document.query.get(_json(r)["receipt"]["id"])
    if doc is not None and doc.file_path:
        _p = ROOT / "app" / doc.file_path.lstrip("/")
        if _p.exists():
            _p.unlink()
        db.session.delete(doc)
        db.session.commit()

    # ── item 9: support conversation ─────────────────────────
    r = _call("post", f"/api/v1/misc/support/tickets?company_id={a.id}",
              tok, {"title": "مشكلة تجريبية",
                    "description": "وصف المشكلة", "priority": "HIGH"})
    check("support ticket created", r.status_code == 201)
    ticket_id = _json(r)["ticket"]["id"]
    r = _call("post",
              f"/api/v1/misc/support/tickets/{ticket_id}/comments"
              f"?company_id={a.id}", tok,
              {"content": "رد إضافي مني"})
    check("support reply saved in conversation",
          r.status_code == 201
          and len(_json(r)["ticket"]["comments"]) == 1)
    r = _get(f"/api/v1/misc/support/tickets/{ticket_id}"
             f"?company_id={b.id}", tok_b)
    check("support ticket isolated across companies",
          r.status_code == 404)

    # ── items 11+12: by_currency, base_currency, role label ──
    cust = Customer(company_id=a.id, name="عميل عملات",
                    phone="0509999999", is_active=True)
    db.session.add(cust)
    db.session.flush()
    inv_sar = Invoice(company_id=a.id, number="INV-B2-SAR",
                      customer_id=cust.id, issue_date=today,
                      due_date=today + timedelta(days=5),
                      currency="SAR", total=Decimal("1000"),
                      paid_amount=Decimal("400"),
                      status=InvoiceStatus.SENT)
    inv_egp = Invoice(company_id=a.id, number="INV-B2-EGP",
                      customer_id=cust.id, issue_date=today,
                      due_date=today + timedelta(days=5),
                      currency="EGP", total=Decimal("2000"),
                      paid_amount=Decimal("500"),
                      status=InvoiceStatus.SENT)
    db.session.add_all([inv_sar, inv_egp])
    db.session.flush()
    db.session.add_all([
        Payment(invoice_id=inv_sar.id, company_id=a.id,
                amount=Decimal("400"), payment_date=today),
        Payment(invoice_id=inv_egp.id, company_id=a.id,
                amount=Decimal("500"), payment_date=today),
    ])
    db.session.commit()
    r = _get(f"/api/v1/reports/summary?company_id={a.id}"
             "&period=month", tok)
    by_cur = {row["currency"]: row for row in
              _json(r)["sales_collection"]["by_currency"]}
    check("reports one line per currency exact",
          by_cur["SAR"]["invoices_total"] == 1000.0
          and by_cur["SAR"]["collected_total"] == 400.0
          and by_cur["EGP"]["invoices_total"] == 2000.0
          and by_cur["EGP"]["collected_total"] == 500.0)
    r = _get(f"/api/v1/invoices/{inv_egp.id}?company_id={a.id}", tok)
    check("invoice detail carries base_currency for FX summary",
          _json(r)["invoice"]["base_currency"] == "SAR"
          and _json(r)["invoice"]["is_foreign_currency"] is True)
    r = _get(f"/api/v1/me/companies?company_id={a.id}", tok)
    companies = _json(r)["companies"]
    check("role_label_ar in Arabic, never raw code",
          companies and companies[0]["role_label_ar"] == "مالك")

# ── Flutter static checks ────────────────────────────────────
def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


ux = read("mobile/lib/widgets/ux_helpers.dart")
check("MoreOptionsTile + StickySaveBar primitives",
      "MoreOptionsTile" in ux and "خيارات إضافية" in ux
      and "StickySaveBar" in ux)
fmt = read("mobile/lib/utils/format.dart")
check("Arabic numerals + relative dates + Arabic role helpers",
      all(x in fmt for x in ("parseArabicNumber", "relativeDateTimeAr",
                             "dateAr", "roleLabelAr", "١")))
task_new = read("mobile/lib/features/tasks/task_new_screen.dart")
check("task quick create: me default + folded + sticky save",
      "_meDefaulted" in task_new and "MoreOptionsTile" in task_new
      and "StickySaveBar" in task_new and "_titleError" in task_new)
leads = read("mobile/lib/features/leads/leads_screen.dart")
check("lead quick create folded + sticky save + Arabic amount",
      "MoreOptionsTile" in leads and "StickySaveBar" in leads
      and "parseArabicNumber(_expectedCtl.text)" in leads)
inv_new = read("mobile/lib/features/invoices/invoice_new_screen.dart")
check("invoice quick create folded + sticky total + preserve form",
      "StickySaveBar" in inv_new and "الإجمالي" in inv_new
      and "preserveForm: true" in inv_new
      and "nameError" in inv_new)
req = read("mobile/lib/features/requests/requests_screen.dart")
check("requests type-first single form",
      "_type == 'leave'" in req and "ChoiceChip" in req)
contracts = read("mobile/lib/features/contracts/contracts_screen.dart")
check("contract next-action strip + folded sprints + KPI filter",
      "_nextActionStrip" in contracts
      and "سبرنتات منتهية" in contracts
      and "سبرنتات قادمة" in contracts
      and "'waiting_client'" in contracts
      and "اضغط لعرضها" in contracts)
lead_detail = read("mobile/lib/features/leads/lead_detail_screen.dart")
check("lead detail tabs نظرة/نشاط/ملفات",
      "DefaultTabController" in lead_detail
      and "نظرة عامة" in lead_detail and "النشاط" in lead_detail
      and "الملفات" in lead_detail)
support = read("mobile/lib/features/support/support_screen.dart")
check("support card opens conversation + reply confirm",
      "_TicketDetailSheet" in support
      and "تأكيد إرسال الرد" in support
      and "supportComment" in support)
meetings = read("mobile/lib/features/meetings/meetings_screen.dart")
check("meetings grouped + live edit/cancel + lead opens",
      "_groupMeetings" in meetings and "اليوم" in meetings
      and "cancelMeeting" in meetings
      and "context.push('/leads/$leadId')" in meetings)
schedule = read("mobile/lib/features/schedule/schedule_screen.dart")
check("schedule detail + pause/resume confirm",
      "_ScheduleDetailSheet" in schedule
      and "toggleSchedule" in schedule
      and "إيقاف الجدولة" in schedule)
custody = read("mobile/lib/features/custody/custody_screen.dart")
check("custody settle with receipt from mobile",
      "_CustodyDetailSheet" in custody
      and "addCustodySettlementLine" in custody
      and "uploadCustodyReceipt" in custody
      and "تأكيد بند التسوية" in custody
      and "_attachReceiptToLine" in custody)
wa = read("mobile/lib/features/whatsapp/whatsapp_screen.dart")
check("whatsapp template prefill name + in-dialog validation",
      "customerName" in wa and "القيمة مطلوبة" in wa)
invoices = read("mobile/lib/features/invoices/invoices_screen.dart")
check("payment lock + quick chips + full confirm summary",
      "_paying" in invoices and "المبلغ الكامل" in invoices
      and "طريقة الدفع: $methodName" in invoices
      and "إشعار البريد للعميل" in invoices
      and "سعر الصرف:" in invoices
      and "parseArabicNumber(amountCtrl.text)" in invoices)
reports = read("mobile/lib/features/reports/reports_screen.dart")
check("reports per-currency lines + overdue opens filter",
      "by_currency" in reports and "kind: 'overdue'" in reports)
agents = read("mobile/lib/features/agents/agents_screen.dart")
check("AI quota percent + progress bar, no raw tokens",
      "من حصة الذكاء" in agents and "_quotaBar" in agents
      and "توكنات" not in agents)
shell = read("mobile/lib/features/home/home_shell.dart")
check("company role shown in Arabic",
      "roleLabelAr" in shell)
import glob as _glob
raw_iso = []
for _f in _glob.glob(str(ROOT / "mobile/lib/features/**/*.dart"),
                     recursive=True):
    if "substring(0, 10)" in Path(_f).read_text(encoding="utf-8"):
        raw_iso.append(_f)
check("no raw ISO date slicing left in features", not raw_iso)
theme = read("mobile/lib/app/theme.dart")
check("Rubik kept", "Rubik" in theme)
check("Manasety footer link verbatim, drawer/More only",
      "https://manasety.ai/business?utm_source=Marsoudapp"
      in read("mobile/lib/app/env.dart")
      and "DeveloperFooter" in shell)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} ✓")
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
