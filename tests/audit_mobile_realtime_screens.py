#!/usr/bin/env python3
"""MARSOUD-MOBILE-REALTIME-SCREENS-01 (Abdelhamid 2026-12-18)
audit — batch (ب) realtime/speed screens.

Root causes pinned here so they cannot regress silently:
1. Invoices/customers "don't open": SkeletonList was a ListView
   nested inside the screen ListView (unbounded height) for the
   whole first load — now a Column, plus instant cache paint.
2. Daily reports: owner without an Employee row got a raw 404
   loop; list was unbounded .all(); draft detail rebuilt the
   digest on every GET; submit was save+submit+refetch.
3. Relative time read naive UTC stamps as local (Riyadh showed
   fresh items as «منذ 3 ساعات»).

Backend: CRM counts one request (visibility = lists, null when
not allowed), invoice save+send one guarded request (no save
without confirm, first-payment recognition untouched), daily
list limit/total, submit carries notes, custody request returns
its brief, agent proposals declare realtime surfaces, agent
conversations carry latest messages. Mobile static: surfaces,
drafts, builders, background attachments, R8/arm64 wiring, no
cupertino_icons. Throwaway SQLite; no real sends.
"""
import json
import os
import smtplib
import sys
import tempfile
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-realtime-screens-audit-")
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


def _req(method, path, token, body=None):
    return getattr(app.test_client(), method)(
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
        Company, Customer, Employee, Invoice, InvoiceItem,
        InvoiceStatus, Lead, LeadStatus, Plan, User,
        user_companies,
    )
    from app.models.employee_reports import (
        DailyReportStatus, EmployeeDailyReport)
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.numbering import next_number
    from app.services.roles import set_membership_role
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__rt__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["hr", "cash_custody", "crm", "sales",
                      "accounting", "settings", "reports"])
    plan_min = Plan(code="__rt_min__", name="P2", name_ar="P2",
                    allowed_subitems=None)
    plan_min.set_modules(["settings"])
    db.session.add_all([plan, plan_min])
    db.session.flush()

    def make_company(name, sub, plan_row):
        co = Company(
            name=name, base_currency="SAR", vat_rate=15,
            subdomain=sub, plan_id=plan_row.id,
            intended_plan_id=plan_row.id, timezone="Asia/Riyadh",
            weekend_days="4,5",
            invoice_recognition_basis="first_payment",
            subscription_started_at=datetime.utcnow(),
            subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(co)
        db.session.flush()
        seed_default_coa(co.id)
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

    a = make_company("__RT_A__", "rta", plan)
    b = make_company("__RT_B__", "rtb", plan)
    c = make_company("__RT_C__", "rtc", plan_min)
    owner = make_user("rt-owner@x.test", a.id, "owner")
    member = make_user("rt-member@x.test", a.id, "team_member")
    owner_b = make_user("rt-ownerb@x.test", b.id, "owner")
    owner_c = make_user("rt-ownerc@x.test", c.id, "owner")
    emp = Employee(company_id=a.id, name="موظف الاختبار",
                   user_id=member.id)
    cust = Customer(company_id=a.id, name="عميل الريل تايم")
    cust_b = Customer(company_id=b.id, name="عميل شركة أخرى")
    db.session.add_all([emp, cust, cust_b])
    db.session.flush()
    for i in range(3):
        db.session.add(Lead(
            company_id=a.id, client_name=f"ليد {i}",
            phone="01000000000", service_needed="خدمة",
            status=LeadStatus.NEW_LEAD,
            assigned_to_id=member.id, created_by_id=owner.id))
    db.session.add(Lead(
        company_id=b.id, client_name="ليد شركة أخرى",
        phone="01000000001", service_needed="خدمة",
        status=LeadStatus.NEW_LEAD, assigned_to_id=owner_b.id,
        created_by_id=owner_b.id))
    db.session.commit()
    tok = {u.id: generate_token(u, "audit")[0]
           for u in (owner, member, owner_b, owner_c)}

    # ── ب3 CRM counts: one request, tenant-scoped, null-safe ──
    r = _req("get", f"/api/v1/crm/counts?company_id={a.id}",
             tok[owner.id])
    d = _json(r)
    check("crm counts 200 one request", r.status_code == 200)
    check("crm counts tenant-scoped (3 leads, 1 customer)",
          d.get("leads") == 3 and d.get("customers") == 1)
    r = _req("get", f"/api/v1/crm/counts?company_id={c.id}",
             tok[owner_c.id])
    d = _json(r)
    check("crm counts null (no leak) without module access",
          r.status_code == 200 and d.get("leads") is None
          and d.get("customers") is None)

    # ── أ5 invoice save+send one request, guarded ──
    inv = Invoice(company_id=a.id,
                  number=next_number(a.id, "INVOICE"),
                  customer_id=cust.id, issue_date=date.today(),
                  due_date=date.today() + timedelta(days=30),
                  currency="SAR", tax_rate=15,
                  status=InvoiceStatus.DRAFT,
                  created_by_id=owner.id)
    db.session.add(inv)
    db.session.flush()
    db.session.add(InvoiceItem(
        invoice_id=inv.id, company_id=a.id,
        description="خدمة", quantity=1, unit_price=1000,
        line_total=1000))
    inv.recalc()
    db.session.commit()
    body = {
        "customer_id": cust.id, "currency": "SAR",
        "issue_date": date.today().isoformat(),
        "due_date": (date.today() + timedelta(days=30)).isoformat(),
        "items": [{"description": "خدمة معدلة", "quantity": 1,
                   "unit_price": 1200}],
        "send": True,
    }
    r = _req("put", f"/api/v1/invoices/{inv.id}?company_id={a.id}",
             tok[owner.id], body)
    check("save+send without confirm refused 400",
          r.status_code == 400
          and _json(r).get("code") == "confirmation_required")
    db.session.refresh(inv)
    check("refused save+send saved nothing (still draft, old total)",
          inv.status == InvoiceStatus.DRAFT
          and abs(float(inv.total) - 1150) < 0.01)
    r = _req("put", f"/api/v1/invoices/{inv.id}?company_id={a.id}",
             tok[owner.id], {**body, "confirm": True})
    d = _json(r)
    check("save+send one request sent with edited total",
          r.status_code == 200 and d.get("sent") is True
          and abs(float(d["invoice"]["total"]) - 1380) < 0.01)
    db.session.refresh(inv)
    check("invoice SENT, recognition still pending first payment",
          inv.status == InvoiceStatus.SENT
          and getattr(inv, "recognized_at", None) is None)
    r = _req("put", f"/api/v1/invoices/{inv.id}?company_id={a.id}",
             tok[owner.id], {**body, "confirm": True})
    check("sent invoice cannot be edited/sent again",
          r.status_code == 422)

    # ── Daily reports: no-employee, limit, submit+notes ──
    r = _req("get", f"/api/v1/my/daily-reports?company_id={a.id}",
             tok[owner.id])
    # Merge integration: backend guided-empty (200) wins over
    # the screens batch's coded 404 — same guidance, no error.
    check("owner without employee row: guided empty, no raw loop",
          r.status_code == 200
          and _json(r).get("has_employee_record") is False
          and bool(_json(r).get("message_ar"))
          and _json(r).get("reports") == [])
    reports = []
    for i in range(5):
        rep = EmployeeDailyReport(
            company_id=a.id, employee_id=emp.id,
            report_date=date.today() - timedelta(days=i + 2),
            title=f"تقرير {i}", body="ملخص جاهز",
            status=DailyReportStatus.DRAFT)
        db.session.add(rep)
        reports.append(rep)
    db.session.commit()
    r = _req("get",
             f"/api/v1/my/daily-reports?company_id={a.id}&limit=2",
             tok[member.id])
    d = _json(r)
    check("daily list bounded with total",
          r.status_code == 200 and d.get("count") == 2
          and d.get("total") == 5 and d.get("limit") == 2)
    target = reports[0]
    r = _req("post",
             f"/api/v1/my/daily-reports/{target.id}/submit"
             f"?company_id={a.id}",
             tok[member.id], {"employee_notes": "ملاحظة مع الإرسال"})
    d = _json(r)
    db.session.refresh(target)
    check("submit carries notes in the same request",
          r.status_code == 200
          and target.status == DailyReportStatus.SUBMITTED
          and target.employee_notes == "ملاحظة مع الإرسال")

    # ── Custody request returns its brief for local merge ──
    r = _req("post", f"/api/v1/my/custody/request?company_id={a.id}",
             tok[member.id],
             {"amount": 500, "purpose": "مشتريات مكتب"})
    d = _json(r)
    check("custody request returns created brief",
          r.status_code == 201
          and (d.get("request") or {}).get("id") is not None)

    # ── أ6/ب3 agent surfaces + latest messages (static contract) ──
    api = (ROOT / "app/routes/api_v1.py").read_text()
    check("proposal brief declares realtime surfaces",
          '"surfaces": surfaces' in api
          and '"record_invoice_payment": [' in api)
    check("conversations list carries latest messages",
          '"latest": latest' in api)

    # ── Mobile static contracts ──
    def read(rel):
        return (ROOT / rel).read_text()

    ux = read("mobile/lib/widgets/ux_helpers.dart")
    check("SkeletonList is a Column (nested-ListView root cause)",
          "class SkeletonList" in ux and "Column(" in ux)
    fmt = read("mobile/lib/utils/format.dart")
    check("naive server stamps parsed as UTC then local",
          "'Z'" in fmt and ".toLocal()" in fmt)
    surfaces = read("mobile/lib/data/realtime_surfaces.dart")
    # Merge integration: canonical keys identical to the
    # central layer / backend feed (my_day, daily_reports).
    check("plan surface keys present (canonical)",
          all(k in surfaces for k in (
              "'tasks'", "'leads'", "'customers'", "'invoices'",
              "'contracts'", "'whatsapp'", "'approvals'",
              "'my_day'", "'badges'", "'notifications'",
              "'daily_reports'", "'crm'")))
    realtime = read("mobile/lib/data/realtime.dart")
    check("SurfaceBus bridged both ways with central layer",
          "surfaceBusBridgeProvider" in realtime
          and "bumpFromCentral" in realtime
          and "canonicalSurfaces" in realtime
          and "onBump" in surfaces)
    dash = read("mobile/lib/features/dashboard/dashboard_screen.dart")
    check("dashboard loads aggregated /home with fallback",
          "repo.home()" in dash and "404" in dash
          and "meetings_week" in dash)
    wa = read("mobile/lib/features/whatsapp/whatsapp_screen.dart")
    notif = read(
        "mobile/lib/features/notifications/notifications_screen.dart")
    check("whatsapp + notifications lazy builders",
          "SliverList.builder" in wa
          and "SliverList.builder" in notif)
    lead = read("mobile/lib/features/leads/lead_detail_screen.dart")
    check("lead activity optimistic with rollback",
          "_pendingActivitiesProvider" in lead
          and "onOptimisticFailed" in lead)
    drafts = read("mobile/lib/data/form_drafts.dart")
    check("drafts keyed user+company+entity with expiry",
          "userId" in drafts and "companyId" in drafts
          and "Duration(days: 7)" in drafts)
    task_new = read("mobile/lib/features/tasks/task_new_screen.dart")
    check("task create closes before background attachments",
          "في الخلفية" in task_new and "unawaited" in task_new)
    pubspec = read("mobile/pubspec.yaml")
    check("cupertino_icons removed (unused)",
          "cupertino_icons" not in pubspec)
    gradle = read("mobile/android/app/build.gradle.kts")
    check("R8 + shrink + opt-in arm64 split wired",
          "isMinifyEnabled = true" in gradle
          and "isShrinkResources = true" in gradle
          and "marsoudTrialArm64" in gradle)
    check("proguard keep rules exist",
          (ROOT / "mobile/android/app/proguard-rules.pro").exists())
    main_dart = read("mobile/lib/main.dart")
    check("Firebase init after first frame",
          "addPostFrameCallback" in main_dart)
    login = read("mobile/lib/features/auth/login_screen.dart")
    check("login autofill group + hints",
          "AutofillGroup" in login
          and "AutofillHints.email" in login
          and "AutofillHints.password" in login)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
