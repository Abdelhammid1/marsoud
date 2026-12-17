#!/usr/bin/env python3
"""MARSOUD-MOBILE-CONTRACTS-01 (Abdelhamid 2026-12-17) audit.

Batch 3: contracts on mobile. Backend: /api/v1/contracts board
(indicators, waiting client review / in execution with us /
waiting payment buckets, upcoming payments), list/search/
filters, detail with sprints + task progress + acceptance
items + deliveries, payments with their invoices, acceptance
minutes and change requests; recording a client reply
(accepted / defect issues / change request) and delivering a
sprint, both behind the explicit-confirmation manual-action
guard with a documented reason required for overrides
(acceptance before delivery or with unmet acceptance items,
delivery past the delivery gate) — undocumented overrides are
refused and change nothing. Acceptance makes linked payments
due and generates draft invoices due within 5 business days
of issue, exactly like web (same services/contracts.py).

NO REAL SENDS: SMTP_HOST is removed so client emails land as
log_only (the existing proof-of-notice log), smtplib.SMTP and
urllib urlopen are patched to raise, so any real send/network
attempt fails the audit loudly. Tenant isolation, permission
(contracts.view vs contracts.manage) and plan gating via
can_access("contracts.index") are covered. Mobile static: real
routes, prototype labels, guard dialogs, developer footer
link, no emoji icons in the contracts surface. Throwaway
SQLite DB.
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
_tmp = tempfile.mkdtemp(prefix="marsoud-mobile-contracts-audit-")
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
        AcceptanceMinute, Company, Contract, ContractChangeRequest,
        ContractDelivery, ContractEmailLog, ContractEvent,
        ContractPayment, ContractSprint, ContractStatus, Customer,
        DeliveryStatus, Invoice, InvoiceStatus, PaymentStatus, Plan,
        SprintAcceptanceItem, SprintStatus, Task, TaskStatus, User,
        user_companies,
    )
    from app.services import contracts as svc
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles_seed import ensure_roles_ready_for_company

    plan = Plan(code="__mobct__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["contracts", "crm", "settings"])
    plan_no_ct = Plan(code="__mobct_noct__", name="P2",
                      name_ar="P2", allowed_subitems=None)
    plan_no_ct.set_modules(["crm", "settings"])
    db.session.add_all([plan, plan_no_ct])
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
        return u

    a = make_company("__MOBCT_A__", "mobcta", plan)
    b = make_company("__MOBCT_B__", "mobctb", plan)
    c = make_company("__MOBCT_C__", "mobctc", plan_no_ct)
    owner = make_user("mobct-owner@x.test", a.id, "owner")
    ceo = make_user("mobct-ceo@x.test", a.id, "ceo")
    employee = make_user("mobct-emp@x.test", a.id, "employee")
    owner_b = make_user("mobct-ownerb@x.test", b.id, "owner")
    owner_c = make_user("mobct-ownerc@x.test", c.id, "owner")
    db.session.commit()
    tok = {u.id: generate_token(u, "audit")[0]
           for u in (owner, ceo, employee, owner_b, owner_c)}

    today = date.today()

    def make_contract(company, title, customer_name, **kw):
        cust = Customer(company_id=company.id, name=customer_name,
                        email="client@x.test")
        db.session.add(cust)
        db.session.flush()
        contract = Contract(
            company_id=company.id, customer_id=cust.id, title=title,
            value=Decimal("100000"), currency="SAR",
            start_date=today - timedelta(days=20),
            status=ContractStatus.ACTIVE, review_days=5,
            rereview_days=3, created_by_id=owner.id, **kw)
        db.session.add(contract)
        db.session.flush()
        svc.ensure_project(contract, owner.id)
        return contract

    def make_sprint(contract, seq, title, status, *,
                    forecast_end=None, items=()):
        sprint = ContractSprint(
            company_id=contract.company_id, contract_id=contract.id,
            seq=seq, title=title, goal=f"هدف {title}",
            duration_days=5, status=status,
            forecast_start=today - timedelta(days=5),
            forecast_end=forecast_end or today + timedelta(days=2),
            created_by_id=owner.id)
        db.session.add(sprint)
        db.session.flush()
        svc.ensure_milestone(contract, sprint)
        for i, (text, met) in enumerate(items, 1):
            db.session.add(SprintAcceptanceItem(
                company_id=contract.company_id, sprint_id=sprint.id,
                seq=i, text=text, is_met=met,
                created_by_id=owner.id))
        db.session.flush()
        return sprint

    def make_task(contract, sprint, title, done=False):
        task = Task(
            company_id=contract.company_id, title=title,
            project_id=contract.project_id,
            milestone_id=sprint.milestone_id,
            assigned_to_id=owner.id, created_by_id=owner.id,
            status=(TaskStatus.DONE if done else TaskStatus.TODO))
        db.session.add(task)
        db.session.flush()
        return task

    def make_payment(contract, sprint, title, amount, **kw):
        payment = ContractPayment(
            company_id=contract.company_id, contract_id=contract.id,
            sprint_id=sprint.id if sprint else None, title=title,
            amount=Decimal(amount), trigger="on_acceptance",
            created_by_id=owner.id, **kw)
        db.session.add(payment)
        db.session.flush()
        return payment

    def open_review(contract, sprint):
        delivery = ContractDelivery(
            company_id=contract.company_id, sprint_id=sprint.id,
            cycle_no=1, delivered_at=datetime.utcnow(),
            review_deadline=svc.add_business_days(today, 5, {4, 5}),
            status=DeliveryStatus.IN_REVIEW)
        db.session.add(delivery)
        db.session.flush()
        return delivery

    # A1: sprint 1 in client review (acceptance flow), sprint 2
    # in progress with an unmet item (documented-override flow).
    a1 = make_contract(a, "عقد منصة التجارة", "شركة الأفق",
                       contract_number="CT-100")
    a1s1 = make_sprint(a1, 1, "الأساسيات", SprintStatus.IN_REVIEW,
                       items=[("تسجيل الدخول يعمل", True),
                              ("لوحة التحكم تظهر", True)])
    open_review(a1, a1s1)
    make_task(a1, a1s1, "مهمة منجزة", done=True)
    a1s2 = make_sprint(a1, 2, "المدفوعات", SprintStatus.IN_PROGRESS,
                       items=[("الدفع بالبطاقة يعمل", False)])
    a1p1 = make_payment(a1, a1s1, "دفعة قبول الأساسيات", "30000")
    a1p2 = make_payment(a1, a1s2, "دفعة قبول المدفوعات", "40000")
    db.session.add(ContractChangeRequest(
        company_id=a.id, contract_id=a1.id, sprint_id=a1s2.id,
        title="إضافة دفع عند الاستلام", days_impact=2,
        value_impact=Decimal("5000"), created_by_id=owner.id))

    # A2: in execution with us, overdue forecast, unfinished
    # task -> delivery gate flow.
    a2 = make_contract(a, "عقد تطبيق التوصيل", "مطاعم النور")
    a2s1 = make_sprint(a2, 1, "التتبع", SprintStatus.IN_PROGRESS,
                       forecast_end=today - timedelta(days=1),
                       items=[("خريطة التتبع تظهر", True)])
    make_task(a2, a2s1, "مهمة تتبع غير منتهية")
    make_payment(a2, a2s1, "دفعة قبول التتبع", "20000")

    # A3: waiting payment (accepted sprint, due payment, minute).
    a3 = make_contract(a, "عقد موقع الشركة", "مكتب الرواد")
    a3s1 = make_sprint(a3, 1, "الموقع", SprintStatus.ACCEPTED,
                       items=[("الموقع منشور", True)])
    a3s1.accepted_at = datetime.utcnow()
    a3p1 = make_payment(a3, a3s1, "دفعة قبول الموقع", "15000",
                        status=PaymentStatus.DUE,
                        due_date=today + timedelta(days=3))
    db.session.add(AcceptanceMinute(
        company_id=a.id, contract_id=a3.id, sprint_id=a3s1.id,
        number="ACC-9001", kind="explicit",
        accepted_at=datetime.utcnow(), snapshot={},
        created_by_id=owner.id))

    # A4: in review -> defect issues, redelivery gate, then a
    # change-request reply.
    a4 = make_contract(a, "عقد نظام الحجوزات", "عيادات الشفا")
    a4s1 = make_sprint(a4, 1, "الحجز", SprintStatus.IN_REVIEW,
                       items=[("حجز موعد يعمل", True)])
    open_review(a4, a4s1)
    make_task(a4, a4s1, "مهمة حجز منجزة", done=True)
    make_payment(a4, a4s1, "دفعة قبول الحجز", "25000")

    # B: another tenant's contract (isolation).
    b1 = make_contract(b, "عقد شركة أخرى", "عميل بيتا")
    make_sprint(b1, 1, "سبرنت بيتا", SprintStatus.IN_PROGRESS)
    db.session.commit()

    base = f"/api/v1/contracts?company_id={a.id}"

    def contract_url(contract, suffix=""):
        return (f"/api/v1/contracts/{contract.id}{suffix}"
                f"?company_id={a.id}")

    def sprint_url(contract, sprint, action):
        return contract_url(
            contract, f"/sprints/{sprint.id}/{action}")

    # 1) Board: company-scoped, indicators, buckets, upcoming.
    r = _get(base, tok[owner.id])
    check("board 200 for owner", r.status_code == 200)
    data = _json(r)
    ids = {x["id"] for x in data["contracts"]}
    check("board shows only company A contracts",
          ids == {a1.id, a2.id, a3.id, a4.id}
          and data["total"] == 4)
    counts = data["filter_counts"]
    check("filter counts review/us/payment/overdue",
          counts["all"] == 4 and counts["waiting_client"] == 2
          and counts["waiting_us"] == 1
          and counts["waiting_payment"] == 1
          and counts["overdue"] == 1)
    stats = data["stats"]
    check("board indicators",
          stats["active"] == 4
          and stats["waiting_client_review"] == 2
          and stats["waiting_us"] == 1
          and stats["waiting_payment"] == 1
          and stats["due_payments"] >= 1)
    upcoming_ids = {u["payment"]["id"]
                    for u in data["upcoming_payments"]}
    check("upcoming payments include due + expected",
          a3p1.id in upcoming_ids and a1p1.id in upcoming_ids)
    check("can_manage true for owner", data["can_manage"] is True)
    a1_brief = next(x for x in data["contracts"] if x["id"] == a1.id)
    check("brief bucket + responsibility + progress",
          a1_brief["bucket"] == "waiting_client"
          and a1_brief["responsibility"]["short_ar"]
          == "بانتظار مراجعة العميل"
          and a1_brief["customer_name"] == "شركة الأفق")

    def filtered(key, extra=""):
        rr = _get(f"{base}&filter={key}{extra}", tok[owner.id])
        return {x["id"] for x in _json(rr)["contracts"]}

    check("filter waiting_client", filtered("waiting_client")
          == {a1.id, a4.id})
    check("filter waiting_us", filtered("waiting_us") == {a2.id})
    check("filter waiting_payment",
          filtered("waiting_payment") == {a3.id})
    check("filter overdue", filtered("overdue") == {a2.id})
    check("search by title", filtered("all", "&q=منصة") == {a1.id})
    check("search by customer",
          filtered("all", "&q=الشفا") == {a4.id})
    check("status filter", filtered("all", "&status=active")
          == {a1.id, a2.id, a3.id, a4.id}
          and filtered("all", "&status=draft") == set())
    r = _get(f"{base}&filter=bogus", tok[owner.id])
    check("unknown filter refused", r.status_code == 400)

    # 2) Detail: sprints/items/progress/payments/minutes/changes.
    r = _get(contract_url(a1), tok[owner.id])
    check("detail 200", r.status_code == 200)
    detail = _json(r)
    check("detail payment terms 5 business days",
          detail["payment_terms_business_days"] == 5)
    s1 = next(s for s in detail["sprints"] if s["id"] == a1s1.id)
    check("sprint detail progress + items + review",
          s1["progress_pct"] == 100 and s1["tasks_done"] == 1
          and len(s1["acceptance_items"]) == 2
          and all(i["is_met"] for i in s1["acceptance_items"])
          and s1["can_reply"] is True
          and s1["review_deadline"] is not None
          and len(s1["deliveries"]) == 1)
    s2 = next(s for s in detail["sprints"] if s["id"] == a1s2.id)
    check("sprint 2 blockers + can_deliver",
          s2["can_deliver"] is True and s2["can_reply"] is False
          and any("بند قبول" in b
                  for b in s2["delivery_blockers"]))
    p1 = next(p for p in detail["payments"] if p["id"] == a1p1.id)
    check("payment detail trigger + no invoice yet",
          p1["trigger"] == "on_acceptance"
          and p1["status"] == "scheduled"
          and p1["invoice"] is None
          and p1["sprint_ids"] == [a1s1.id])
    check("change requests listed",
          len(detail["change_requests"]) == 1
          and detail["change_requests"][0]["title"]
          == "إضافة دفع عند الاستلام")
    r = _get(contract_url(a3), tok[owner.id])
    check("acceptance minutes listed",
          [m["number"] for m in _json(r)["minutes"]] == ["ACC-9001"])

    # 3) Isolation + permission + plan.
    r = _get(contract_url(b1), tok[owner.id])
    check("other tenant contract 404", r.status_code == 404)
    r = _get(f"/api/v1/contracts?company_id={b.id}", tok[owner_b.id])
    check("company B board only its contract",
          {x["id"] for x in _json(r)["contracts"]} == {b1.id})
    r = _get(base, tok[ceo.id])
    check("ceo can view, cannot manage",
          r.status_code == 200
          and _json(r)["can_manage"] is False)
    r = _get(base, tok[employee.id])
    check("employee without contracts.view refused 403",
          r.status_code == 403)
    r = _get(f"/api/v1/contracts?company_id={c.id}", tok[owner_c.id])
    check("plan without contracts module refused 403",
          r.status_code == 403
          and _json(r).get("reason") in ("plan_module",
                                         "plan_feature"))
    r = _post(sprint_url(a1, a1s1, "reply"), tok[ceo.id],
              {"reply_type": "accepted", "confirm": True})
    check("ceo write refused (contracts.manage)", r.status_code == 403)
    r = _post(sprint_url(a1, a1s1, "reply"), tok[employee.id],
              {"reply_type": "accepted", "confirm": True})
    check("employee write refused", r.status_code == 403)
    r = _post(sprint_url(b1, b1.sprints[0], "deliver"),
              tok[owner.id], {"confirm": True})
    check("cross-tenant write 404", r.status_code == 404)

    # 4) Confirmation guard: nothing runs without confirm:true.
    r = _post(sprint_url(a1, a1s1, "reply"), tok[owner.id],
              {"reply_type": "accepted"})
    body = _json(r)
    db.session.expire_all()
    check("acceptance without confirm refused + summary",
          r.status_code == 400
          and body.get("code") == "confirmation_required"
          and "قبول العميل" in (body.get("summary") or "")
          and db.session.get(ContractSprint, a1s1.id).status
          == SprintStatus.IN_REVIEW)
    r = _post(sprint_url(a2, a2s1, "deliver"), tok[owner.id], {})
    check("delivery without confirm refused",
          r.status_code == 400
          and _json(r).get("code") == "confirmation_required")

    # 5) Delivery gate: refuse, undocumented force refuse,
    #    documented force delivers + event.
    r = _post(sprint_url(a2, a2s1, "deliver"), tok[owner.id],
              {"confirm": True})
    check("delivery gate refuses unfinished tasks",
          r.status_code == 422
          and _json(r).get("code") == "delivery_gate"
          and _json(r).get("blockers"))
    r = _post(sprint_url(a2, a2s1, "deliver"), tok[owner.id],
              {"confirm": True, "force": True})
    db.session.expire_all()
    check("undocumented delivery override refused, unchanged",
          r.status_code == 422
          and _json(r).get("code") == "override_reason_required"
          and db.session.get(ContractSprint, a2s1.id).status
          == SprintStatus.IN_PROGRESS)
    r = _post(sprint_url(a2, a2s1, "deliver"), tok[owner.id],
              {"confirm": True, "force": True,
               "guard_reason": "العميل طلب المعاينة المبكرة"})
    body = _json(r)
    db.session.expire_all()
    forced = ContractEvent.query.filter_by(
        contract_id=a2.id, event_type="delivery_forced").first()
    check("documented delivery override delivers + event",
          r.status_code == 200
          and body["sprint"]["status"] == "in_review"
          and body["sprint"]["review_deadline"] is not None
          and forced is not None
          and "المعاينة المبكرة" in forced.summary)

    # 6) Defect issues reply -> rework + fix task; redelivery
    #    gate; change-request reply classification.
    r = _post(sprint_url(a4, a4s1, "reply"), tok[owner.id],
              {"reply_type": "issues", "confirm": True,
               "issues_text": "الحجز يفشل عند اختيار يوم الجمعة",
               "fix_days": 2})
    body = _json(r)
    db.session.expire_all()
    fix_tasks = Task.query.filter_by(
        milestone_id=a4s1.milestone_id, task_type="bug").count()
    check("defect issues recorded -> rework + fix task",
          r.status_code == 200
          and body["sprint"]["status"] == "rework"
          and fix_tasks == 1)
    r = _post(sprint_url(a4, a4s1, "reply"), tok[owner.id],
              {"reply_type": "issues", "confirm": True,
               "issues_text": "ملاحظة أخرى"})
    check("issues without open review refused",
          r.status_code == 422
          and _json(r).get("code") == "no_open_review")
    r = _post(sprint_url(a4, a4s1, "deliver"), tok[owner.id],
              {"confirm": True, "force": True,
               "guard_reason": "إعادة تسليم للمعاينة"})
    check("redelivery after rework opens new cycle",
          r.status_code == 200
          and _json(r)["sprint"]["can_reply"] is True
          and len(_json(r)["sprint"]["deliveries"]) == 2)
    r = _post(sprint_url(a4, a4s1, "reply"), tok[owner.id],
              {"reply_type": "change_request", "confirm": True,
               "issues_text": "إضافة حجز جماعي", "fix_days": 3})
    db.session.expire_all()
    delivery = (ContractDelivery.query
                .filter_by(sprint_id=a4s1.id)
                .order_by(ContractDelivery.cycle_no.desc()).first())
    check("change request reply classified",
          r.status_code == 200
          and delivery.classification == "change_request"
          and delivery.issues_text == "إضافة حجز جماعي")

    # 7) Acceptance in review -> payment due at acceptance +
    #    draft invoice due within 5 business days + minute.
    r = _post(sprint_url(a1, a1s1, "reply"), tok[owner.id],
              {"reply_type": "accepted", "confirm": True})
    body = _json(r)
    db.session.expire_all()
    payment = db.session.get(ContractPayment, a1p1.id)
    invoice = (db.session.get(Invoice, payment.invoice_id)
               if payment.invoice_id else None)
    check("acceptance accepted + minute issued",
          r.status_code == 200
          and body["sprint"]["status"] == "accepted"
          and body["minute"] is not None
          and body["minute"]["number"].startswith("ACC-"))
    check("payment due at acceptance with draft invoice",
          payment.status == PaymentStatus.INVOICED
          and payment.due_date is not None
          and invoice is not None
          and invoice.status == InvoiceStatus.DRAFT
          and float(invoice.total or 0) == 30000)
    check("invoice due within 5 business days of issue",
          invoice is not None
          and invoice.due_date == svc.add_business_days(
              invoice.issue_date, 5, {4, 5}))
    due_ids = {p["id"] for p in body["due_payments"]}
    check("response reports due payment + invoice",
          a1p1.id in due_ids
          and next(p for p in body["due_payments"]
                   if p["id"] == a1p1.id)["invoice"]["number"]
          == invoice.number)
    r = _post(sprint_url(a1, a1s1, "reply"), tok[owner.id],
              {"reply_type": "accepted", "confirm": True})
    check("re-accepting settled sprint refused",
          r.status_code == 422)

    # 8) Override acceptance (before delivery + unmet item):
    #    undocumented refused unchanged, documented accepted.
    r = _post(sprint_url(a1, a1s2, "reply"), tok[owner.id],
              {"reply_type": "accepted", "confirm": True})
    body = _json(r)
    db.session.expire_all()
    check("undocumented acceptance override refused",
          r.status_code == 422
          and body.get("code") == "override_reason_required"
          and len(body.get("override_reasons") or []) == 2
          and db.session.get(ContractSprint, a1s2.id).status
          == SprintStatus.IN_PROGRESS
          and db.session.get(ContractPayment, a1p2.id).status
          == PaymentStatus.SCHEDULED)
    r = _post(sprint_url(a1, a1s2, "reply"), tok[owner.id],
              {"reply_type": "accepted", "confirm": True,
               "guard_reason": "العميل اعتمد كتابيًا قبل التسليم"})
    body = _json(r)
    db.session.expire_all()
    payment2 = db.session.get(ContractPayment, a1p2.id)
    override_event = ContractEvent.query.filter_by(
        contract_id=a1.id,
        event_type="acceptance_override").first()
    check("documented acceptance override accepted + due",
          r.status_code == 200
          and body["sprint"]["status"] == "accepted"
          and payment2.status == PaymentStatus.INVOICED
          and payment2.invoice_id is not None)
    check("override reason documented in event log",
          override_event is not None
          and "اعتمد كتابيًا" in override_event.summary)

    # 9) No real sends: every client email is log_only.
    logs = ContractEmailLog.query.all()
    check("client emails simulated/log_only only",
          len(logs) > 0
          and all(l.status == "log_only" for l in logs))

    # 10) Mobile static surface.
    live = "\n".join(
        p.read_text() for p in (ROOT / "mobile/lib").rglob("*.dart")
        if "features_new" not in str(p))
    ct_dart = (ROOT / "mobile/lib/features/contracts/"
               "contracts_screen.dart").read_text()
    repo_dart = (ROOT / "mobile/lib/data/"
                 "contracts_repository.dart").read_text()
    check("real contracts routes wired",
          "'/contracts'" in live and "'/contracts/:id'" in live
          and "ContractsScreen" in live
          and "ContractDetailScreen" in live)
    check("prototype chips + guard labels present",
          all(label in ct_dart for label in (
              "بانتظار مراجعة العميل", "قيد التنفيذ لدينا",
              "بانتظار سداد", "دفعات قادمة", "بنود القبول",
              "الدفعات وفواتيرها", "محاضر القبول",
              "تسليم السبرنت للعميل", "قبول العميل",
              "ملاحظات عيوب", "طلب تغيير",
              "تجاوز بوابة التسليم", "سبب موثق")))
    check("repository sends explicit confirm on every action",
          repo_dart.count("'confirm': true") >= 2
          and "/api/v1/contracts" in repo_dart)
    check("developer footer link verbatim",
          "تطوير " in live and "منصتي" in live
          and "https://manasety.ai/business?utm_source=Marsoudapp"
          in live)
    emoji = [ch for ch in ct_dart + repo_dart if ord(ch) >= 0x1F300]
    check("no emoji icons in contracts surface", not emoji)
    check("guided contracts placeholder removed",
          "شاشات الموبايل في دفعة العقود" not in live)

    print(f"\n{N[0]} checks, {len(FAILURES)} failures")
    if FAILURES:
        print("FAILED:", *FAILURES, sep="\n - ")
        sys.exit(1)
