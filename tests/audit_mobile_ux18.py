#!/usr/bin/env python3
"""MARSOUD-MOBILE-UX18-01 (Abdelhamid 2026-12-18) audit —
batch 1 of 3, items 1-6.

Backend (throwaway SQLite, no real sends):
  item 2  GET /api/v1/search grouped tasks/leads/customers/
          projects/invoices, company-isolated, same gates.
  item 3  GET /api/v1/me/my-day real counts (overdue / due
          today / follow-ups missed+today / approvals).
  item 4  limit/offset/total on me/tasks, leads, projects,
          approvals, reports items; SQL aggregates in reports
          summary (exact seeded numbers).
Flutter (static): stale-refresh (RefreshingBar + SkeletonList
+ PageStorageKey), InstantSearchField with clear button on
every list, LoadMoreFooter, WhatsApp fixed composer + quick
replies that only fill the field (send still confirm-guarded),
task quick-complete, lead call/WhatsApp + missed follow-up,
global search route + top-bar icon, «يومي» on home, Manasety
footer link verbatim and only in drawer/More (unchanged),
Rubik + integrated bottom bar untouched.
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
        Company, Customer, Employee, Invoice, InvoiceStatus, Lead,
        LeadStatus, LeaveRequest, LeaveType, Payment, Plan, Project,
        Task, TaskStatus, User, user_companies,
    )
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles import set_membership_role
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__ux18__", name="P", name_ar="P",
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

    a = make_company("__UX18_A__", "ux18a")
    b = make_company("__UX18_B__", "ux18b")
    owner = make_user("ux18-owner@x.test", a.id, "owner")
    owner_b = make_user("ux18-ownerb@x.test", b.id, "owner")
    db.session.commit()
    tok = generate_token(owner, "audit")[0]
    tok_b = generate_token(owner_b, "audit")[0]
    today = date.today()
    seed_default_coa(a.id)

    cust = Customer(company_id=a.id, name="عميل البحث المميز",
                    phone="0501111111", is_active=True)
    db.session.add(cust)
    db.session.flush()
    proj = Project(company_id=a.id, name="مشروع البحث المميز",
                   customer_id=cust.id, type="مشروع", manager_id=owner.id, start_date=today, end_date=today + timedelta(days=30))
    db.session.add(proj)
    db.session.flush()
    db.session.add_all([
        Task(company_id=a.id, title="مهمة البحث المميز متأخرة",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=TaskStatus.TODO,
             deadline=today - timedelta(days=2)),
        Task(company_id=a.id, title="مهمة اليوم",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=TaskStatus.IN_PROGRESS, deadline=today),
        Task(company_id=a.id, title="مهمة منجزة قديمة",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=TaskStatus.DONE,
             deadline=today - timedelta(days=5),
             completed_at=datetime.utcnow()),
        Task(company_id=b.id, title="مهمة البحث المميز شركة أخرى",
             assigned_to_id=owner_b.id, created_by_id=owner_b.id,
             status=TaskStatus.TODO,
             deadline=today - timedelta(days=1)),
        Lead(company_id=a.id, client_name="ليد البحث المميز",
             phone="0502222222", service_needed="نظام",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=LeadStatus.CONTACTED,
             next_meeting=datetime.combine(
                 today - timedelta(days=1), datetime.min.time())),
        Lead(company_id=a.id, client_name="ليد متابعة اليوم",
             phone="0503333333", service_needed="نظام",
             assigned_to_id=owner.id, created_by_id=owner.id,
             status=LeadStatus.NEW_LEAD,
             next_meeting=datetime.combine(
                 today, datetime.min.time()) + timedelta(hours=10)),
        Invoice(company_id=a.id, number="INV-UX18-1",
                customer_id=cust.id, issue_date=today,
                due_date=today - timedelta(days=1), currency="SAR",
                total=Decimal("1000"), paid_amount=Decimal("400"),
                status=InvoiceStatus.SENT),
        Invoice(company_id=a.id, number="INV-UX18-2",
                customer_id=cust.id, issue_date=today,
                due_date=today + timedelta(days=9), currency="SAR",
                total=Decimal("500"), paid_amount=Decimal("500"),
                status=InvoiceStatus.PAID),
    ])
    db.session.flush()
    inv1 = Invoice.query.filter_by(number="INV-UX18-1").first()
    db.session.add(Payment(invoice_id=inv1.id, company_id=a.id,
                           amount=Decimal("400"),
                           payment_date=today))
    emp = Employee(company_id=a.id, name="موظف الاختبار")
    db.session.add(emp)
    db.session.flush()
    lt = LeaveType(company_id=a.id, name="إجازة سنوية",
                   is_paid=True, is_active=True)
    db.session.add(lt)
    db.session.flush()
    for i in range(3):
        db.session.add(LeaveRequest(
            company_id=a.id, employee_id=emp.id,
            leave_type_id=lt.id,
            start_date=today + timedelta(days=7 + i),
            end_date=today + timedelta(days=7 + i),
            days_count=Decimal("1"), created_by=owner.id))
    db.session.commit()

    # ── item 2: global search ────────────────────────────────
    r = _get(f"/api/v1/search?q=المميز&company_id={a.id}", tok)
    check("search 200", r.status_code == 200)
    data = _json(r)
    groups = {g["type"]: g for g in data["groups"]}
    check("search groups tasks/leads/customers/projects",
          {"tasks", "leads", "customers", "projects"} <= set(groups))
    check("search task isolated to company A",
          groups["tasks"]["total"] == 1
          and "شركة أخرى" not in json.dumps(data, ensure_ascii=False))
    check("search rows carry real routes",
          all(i["route"].startswith("/")
              for g in data["groups"] for i in g["items"]))
    r = _get(f"/api/v1/search?q=INV-UX18&company_id={a.id}", tok)
    groups = {g["type"]: g for g in _json(r)["groups"]}
    check("search invoices by number",
          groups.get("invoices", {}).get("total") == 2)
    r = _get(f"/api/v1/search?q=المميز&company_id={b.id}", tok_b)
    data_b = _json(r)
    check("search company B sees only its own task",
          data_b["total"] == 1)
    r = _get(f"/api/v1/search?q=م&company_id={a.id}", tok)
    check("search short query returns empty, not everything",
          _json(r)["total"] == 0)

    # ── item 3: my-day ───────────────────────────────────────
    r = _get(f"/api/v1/me/my-day?company_id={a.id}", tok)
    check("my-day 200", r.status_code == 200)
    secs = {s["key"]: s for s in _json(r)["sections"]}
    check("my-day overdue tasks = 1 (done excluded)",
          secs["overdue_tasks"]["count"] == 1)
    check("my-day due today = 1",
          secs["due_today_tasks"]["count"] == 1)
    check("my-day follow-ups missed = 1",
          secs["followups_missed"]["count"] == 1)
    check("my-day follow-ups today = 1",
          secs["followups_today"]["count"] == 1)
    check("my-day approvals waiting = 3 leaves",
          secs["approvals_waiting"]["count"] == 3)
    check("my-day items open real places",
          all(i["route"].startswith("/")
              for s in secs.values() for i in s["items"]))

    # ── item 4: pagination + totals ──────────────────────────
    r = _get(f"/api/v1/me/tasks?company_id={a.id}&limit=2&offset=0",
             tok)
    d = _json(r)
    check("me/tasks total + page",
          d["total"] == 3 and d["count"] == 2)
    r = _get(f"/api/v1/me/tasks?company_id={a.id}&limit=2&offset=2",
             tok)
    check("me/tasks second page", _json(r)["count"] == 1)
    r = _get(f"/api/v1/me/tasks?company_id={a.id}&q=اليوم", tok)
    check("me/tasks instant search q", _json(r)["total"] == 1)
    r = _get(f"/api/v1/my/leads?company_id={a.id}&limit=1&offset=1",
             tok)
    d = _json(r)
    check("leads total + offset", d["total"] == 2 and d["count"] == 1)
    r = _get(f"/api/v1/projects?company_id={a.id}&limit=1", tok)
    d = _json(r)
    check("projects total", d["total"] == 1 and d["count"] == 1)
    r = _get(f"/api/v1/approvals?company_id={a.id}&type=leave"
             "&limit=2&offset=0", tok)
    d = _json(r)
    check("approvals SQL count + page",
          d["total"] == 3 and d["count"] == 2
          and d["counts"]["leave"] == 3)
    r = _get(f"/api/v1/approvals?company_id={a.id}&type=leave"
             "&limit=2&offset=2", tok)
    check("approvals second page", _json(r)["count"] == 1)
    r = _get(f"/api/v1/reports/invoices/items?company_id={a.id}"
             "&period=month&limit=1&offset=1", tok)
    d = _json(r)
    check("report items total + offset (no silent 100)",
          d["total"] == 2 and d["count"] == 1)
    r = _get(f"/api/v1/reports/summary?company_id={a.id}"
             "&period=month", tok)
    d = _json(r)
    sc = d.get("sales_collection", {})
    check("reports summary SQL aggregates exact",
          sc.get("invoices_count") == 2
          and sc.get("invoices_total") == 1500.0
          and sc.get("collected_total") == 400.0
          and sc.get("overdue_count") == 1)
    check("reports leads SQL aggregates exact",
          d.get("leads", {}).get("open_count") == 2)

# ── Flutter static checks ────────────────────────────────────
def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


ux = read("mobile/lib/widgets/ux_helpers.dart")
check("InstantSearchField debounce + clear button",
      "Duration(milliseconds: 350)" in ux
      and "مسح البحث" in ux and "Icons.close" in ux)
check("RefreshingBar + SkeletonList + LoadMoreFooter",
      all(x in ux for x in ("RefreshingBar", "SkeletonList",
                            "LoadMoreFooter", "عرض $shown من $total")))
for rel, key in (
        ("mobile/lib/features/tasks/tasks_screen.dart", "tasks-list"),
        ("mobile/lib/features/leads/leads_screen.dart", "leads-list"),
        ("mobile/lib/features/whatsapp/whatsapp_screen.dart",
         "whatsapp-list"),
        ("mobile/lib/features/invoices/invoices_screen.dart",
         "invoices-list"),
        ("mobile/lib/features/contracts/contracts_screen.dart",
         "contracts-list"),
        ("mobile/lib/features/approvals/approvals_screen.dart",
         "approvals-list"),
        ("mobile/lib/features/projects/projects_screen.dart",
         "projects-list"),
        ("mobile/lib/features/dashboard/dashboard_screen.dart",
         "dashboard-list")):
    src = read(rel)
    check(f"{key}: stale data + scroll place + instant search",
          "RefreshingBar" in src and "PageStorageKey" in src
          and ("InstantSearchField" in src or key == "dashboard-list"))
    check(f"{key}: load-more footer",
          "LoadMoreFooter" in src or key == "dashboard-list")

wa = read("mobile/lib/features/whatsapp/whatsapp_screen.dart")
check("whatsapp fixed composer below thread",
      "_composer(canReply: canReply, windowOpen: windowOpen)" in wa
      and "Expanded(" in wa)
check("quick replies fill field only, send confirm-guarded",
      "_quickReplies" in wa and "_replyCtrl.text" in wa
      and "_confirmSend" in wa)
check("whatsapp card max two tags + translated error",
      "at most two tags" in wa
      and "تعذّر تسليم هذه الرسالة" in wa
      and "قالب: ${" not in wa)

tasks = read("mobile/lib/features/tasks/tasks_screen.dart")
check("task quick-complete from card + badge high/urgent only",
      "_complete" in tasks and "إتمام المهمة" in tasks
      and "priority == 'HIGH' || priority == 'URGENT'" in tasks)
leads = read("mobile/lib/features/leads/leads_screen.dart")
check("lead call/whatsapp from card + missed follow-up red",
      "_call" in leads and "_whatsapp" in leads
      and "متابعة فاتت" in leads and "BrandColors.red700" in leads)
check("whatsapp quick action confirms before opening",
      "فتح واتساب؟" in leads and "لن تُرسل أي رسالة" in leads)

router = read("mobile/lib/app/router.dart")
shell = read("mobile/lib/features/home/home_shell.dart")
dash = read("mobile/lib/features/dashboard/dashboard_screen.dart")
check("global search route + top-bar icon",
      "'/search'" in router and "Icons.search" in shell
      and "context.push('/search')" in shell)
check("my-day section on home from one endpoint",
      "_MyDaySection" in dash and "myDay()" in dash
      and "يومي" in dash)
check("new lead quick action opens the form",
      "/leads?new=1" in dash and "openCreate" in leads)
env = read("mobile/lib/app/env.dart")
check("Manasety footer link verbatim, drawer/More only",
      "https://manasety.ai/business?utm_source=Marsoudapp" in env
      and "DeveloperFooter" in shell
      and "DeveloperFooter" not in dash
      and "DeveloperFooter" not in wa)
theme = read("mobile/lib/app/theme.dart")
check("Rubik kept", "Rubik" in theme)
check("integrated bottom bar untouched",
      "MARSOUD-MOBILE-BOTTOM-BAR-01" in shell
      and "AnimatedSlide" in shell)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} ✓")
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
