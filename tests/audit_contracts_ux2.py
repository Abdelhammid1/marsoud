#!/usr/bin/env python3
"""MARSOUD-CONTRACTS-UX-02 (Abdelhamid 2026-12-17) — round-2 UX audit:
professional responsibility wording (no ball metaphor), AJAX actions
return JSON fragments (no redirect), acceptance/task inline CRUD,
Arabic currency formatting, clean sprint names, structured email
render for every event type, branded progress PDF render."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-contracts-ux2-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []


def check(label, cond):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


with app.app_context():
    db.create_all()
    from app.models import (
        Company, User, UserStatus, Customer, Contract, ContractSprint,
        ContractPayment, SprintAcceptanceItem, SprintStatus, Task,
        TaskStatus,
    )
    from app.models.user import user_companies
    from app.services import contracts as svc

    from app.models import Plan
    from app.services.legal import get_terms_version
    plan = Plan(code="__ux2_wide__", name="Wide", name_ar="كاملة",
                allowed_subitems=None)
    plan.set_modules(["accounting", "sales", "purchases", "crm", "hr",
                      "reports", "settings", "contracts"])
    db.session.add(plan)
    db.session.flush()
    co = Company(name="منصتي", base_currency="EGP", weekend_days="4,5",
                 invoice_brand_color="#0E7490", plan_id=plan.id,
                 intended_plan_id=plan.id)
    db.session.add(co)
    db.session.flush()
    owner = User(email="owner@x.test", full_name="Owner", is_active=True,
                 status=UserStatus.ACTIVE.value,
                 email_verified_at=datetime.utcnow(), password_hash="x",
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
    db.session.add(owner)
    db.session.flush()
    db.session.execute(user_companies.insert().values(
        user_id=owner.id, company_id=co.id, role="owner"))
    cust = Customer(company_id=co.id, name="بلاك صن",
                    email="client@x.test")
    db.session.add(cust)
    db.session.flush()
    start = date.today()
    while start.weekday() != 0:
        start += timedelta(days=1)
    c = Contract(company_id=co.id, customer_id=cust.id, title="وايت مون",
                 value=Decimal("200000"), currency="EGP",
                 start_date=start, created_by_id=owner.id)
    db.session.add(c)
    db.session.flush()
    svc.ensure_project(c, owner.id)
    s = ContractSprint(company_id=co.id, contract_id=c.id, seq=1,
                       title="سبرنت 1 — الأساس والمحركات",
                       duration_days=10, created_by_id=owner.id)
    db.session.add(s)
    db.session.flush()
    svc.ensure_milestone(c, s)
    item = SprintAcceptanceItem(company_id=co.id, sprint_id=s.id, seq=1,
                                text="بند قبول أ", created_by_id=owner.id)
    item2 = SprintAcceptanceItem(company_id=co.id, sprint_id=s.id, seq=2,
                                 text="بند قبول ب", created_by_id=owner.id)
    task = Task(company_id=co.id, title="[S1-01] مهمة",
                project_id=c.project_id, milestone_id=s.milestone_id,
                assigned_to_id=owner.id, created_by_id=owner.id,
                task_type="feature")
    pay = ContractPayment(company_id=co.id, contract_id=c.id,
                          title="دفعة قبول السبرنت 1",
                          amount=Decimal("20000"), trigger="on_acceptance",
                          created_by_id=owner.id)
    db.session.add_all([item, item2, task, pay])
    db.session.commit()
    svc.link_payment_sprints(c, pay, [s.id])
    svc.activate_contract(c, owner.id)
    db.session.commit()

    # 1) Professional wording + clean names + Arabic money.
    s.status = SprintStatus.IN_PROGRESS
    r = svc.responsibility(c)
    check("responsibility in-progress wording",
          r["short"] == "قيد التنفيذ لدينا" and "كرة" not in r["label"]
          and "كورة" not in r["label"])
    s.status = SprintStatus.IN_REVIEW
    r = svc.responsibility(c)
    check("responsibility review wording",
          r["short"] == "بانتظار مراجعة العميل")
    s.status = SprintStatus.IN_PROGRESS
    check("clean sprint name", svc.sprint_name(s) == "الأساس والمحركات")
    check("arabic money", svc.money_ar(200000, "EGP") == "200,000 جنيه مصري")
    check("arabic money cents",
          svc.money_ar(Decimal("1500.50"), "SAR") == "1,500.5 ريال سعودي")
    check("event label ar",
          svc.event_label_ar("sprint_delivered") == "تم تسليم السبرنت")
    check("email status ar", svc.EMAIL_STATUS_AR["sent"] == "أُرسل")
    db.session.commit()

    # 2) AJAX endpoints: JSON fragment, no redirect; CRUD works.
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(owner.id)
        sess["active_company_id"] = co.id
    hdr = {"X-Requested-With": "XMLHttpRequest"}
    from flask import url_for
    def U(name, **kw):
        with app.test_request_context():
            return url_for(name, contract_id=c.id, **kw)
    base = U("contracts.detail")
    resp = client.get(base)
    check("detail page 200 + compact cards",
          resp.status_code == 200 and "cx-cards" in resp.get_data(as_text=True)
          and "كورة" not in resp.get_data(as_text=True))
    resp = client.post(U("contracts.acceptance_toggle", item_id=item.id), headers=hdr)
    j = resp.get_json()
    check("ajax acceptance toggle json no redirect",
          resp.status_code == 200 and j["ok"] and "cx-cards" in j["html"])
    db.session.expire_all()
    check("acceptance toggled in db",
          db.session.get(SprintAcceptanceItem, item.id).is_met)
    resp = client.post(U("contracts.acceptance_edit", item_id=item.id),
                       data={"text": "بند معدّل"}, headers=hdr)
    check("ajax acceptance edit", resp.get_json()["ok"])
    resp = client.post(U("contracts.acceptance_move", item_id=item2.id),
                       data={"dir": "up"}, headers=hdr)
    db.session.expire_all()
    check("ajax acceptance reorder",
          db.session.get(SprintAcceptanceItem, item2.id).seq == 1)
    resp = client.post(U("contracts.sprint_task_edit", task_id=task.id),
                       data={"status": "DONE", "title": "مهمة معدّلة",
                             "task_type": "bug"}, headers=hdr)
    db.session.expire_all()
    t = db.session.get(Task, task.id)
    check("ajax task edit/status",
          resp.get_json()["ok"] and t.status == TaskStatus.DONE
          and t.title == "مهمة معدّلة" and t.task_type == "bug")
    resp = client.post(U("contracts.sprint_task_new", sprint_id=s.id),
                       data={"title": "مهمة جديدة", "task_type": "task",
                             "assigned_to_id": owner.id}, headers=hdr)
    check("ajax task add", resp.get_json()["ok"]
          and "مهمة جديدة" in resp.get_json()["html"])
    resp = client.post(U("contracts.contract_settings"),
                       data={"currency": "SAR", "invoice_mode": "draft"},
                       headers=hdr)
    db.session.expire_all()
    check("ajax settings currency from catalog",
          db.session.get(Contract, c.id).currency == "SAR")
    resp = client.post(U("contracts.contract_settings"),
                       data={"currency": "XXX", "invoice_mode": "draft"},
                       headers=hdr)
    db.session.expire_all()
    check("invalid currency falls back to company base",
          db.session.get(Contract, c.id).currency == "EGP")
    resp = client.post(U("contracts.acceptance_delete", item_id=item2.id), headers=hdr)
    check("ajax acceptance delete", resp.get_json()["ok"])
    resp = client.post(U("contracts.sprint_task_delete", task_id=task.id), headers=hdr)
    db.session.expire_all()
    check("ajax task delete archives",
          db.session.get(Task, task.id).archived_at is not None)
    # Non-AJAX still redirects (progressive enhancement).
    resp = client.post(U("contracts.pause"))
    check("non-ajax still redirects", resp.status_code in (301, 302))

    # 3) Email render for every event type: branded, tables, clean.
    from flask import render_template
    events = ["contract_activated", "sprint_started", "sprint_delivered",
              "feedback_received", "sprint_accepted", "payment_due",
              "change_request_approved", "weekly_progress",
              "review_reminder_1d", "review_overdue", "portal_link"]
    ok_all = True
    for ev in events:
        ctx = svc._email_context(c, ev, sprint=s)
        html = render_template(
            "emails/contract_event.html", contract=c, sprint=s,
            subject="عنوان الحدث", lines=["سطر توضيحي"],
            cta_url="https://example.test/portal", cta_label="فتح البوابة",
            **ctx)
        if ("كورة" in html or "الكرة" in html or "EGP" in html
                or "سبرنت: سبرنت" in html or "#0E7490" not in html
                or "جنيه مصري" not in html):
            ok_all = False
            print("  email issue:", ev)
    check("email render all events branded/clean/arabic currency", ok_all)

    # 4) Progress PDF on invoice shell (brand color + logo slot).
    pdf = svc.progress_pdf(c)
    if pdf is not None and hasattr(pdf, "getvalue"):
        pdf = pdf.getvalue()
    check("progress pdf renders", bool(pdf) and len(pdf) > 5000)
    ctx = svc._email_context(c, "weekly_progress")
    html = render_template("pdfs/contract_progress.html", contract=c,
                           company_logo_data_uri=None, BRAND="#0E7490",
                           **ctx)
    check("pdf html branded shell + arabic currency",
          "#0E7490" in html and "جنيه مصري" in html
          and "كورة" not in html and "EGP" not in html)

print(f"\n{len(FAILURES)} failures")
sys.exit(1 if FAILURES else 0)
