#!/usr/bin/env python3
"""MARSOUD-CONTRACTS-DIGEST-01 + MARSOUD-AGENT-API-02 (2026-12-17):
internal morning digest (settings, preview/test, cron dedupe, roles,
time/weekday gates) and expanded agent actions (tasks write, client
reply, weekly digest, templates, delay analysis, scopes, guard)."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-digest-agent-audit-")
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
        ContractPayment, SprintAcceptanceItem, Plan, ContractDigestSent,
        Task, AgentApiAuditLog,
    )
    from app.models.user import user_companies
    from app.services import contracts as svc
    from app.services.legal import get_terms_version
    from app.services.agent_api import create_agent_key

    plan = Plan(code="__digest_wide__", name="Wide", name_ar="كاملة",
                allowed_subitems=None)
    plan.set_modules(["accounting", "sales", "crm", "settings",
                      "contracts"])
    db.session.add(plan)
    db.session.flush()

    def make_company(name, email):
        co = Company(name=name, base_currency="EGP", weekend_days="4,5",
                     plan_id=plan.id, intended_plan_id=plan.id)
        db.session.add(co)
        db.session.flush()
        owner = User(email=email, full_name="Owner", is_active=True,
                     status=UserStatus.ACTIVE.value,
                     email_verified_at=datetime.utcnow(),
                     password_hash="x",
                     terms_version=get_terms_version(),
                     terms_accepted_at=datetime.utcnow())
        db.session.add(owner)
        db.session.flush()
        db.session.execute(user_companies.insert().values(
            user_id=owner.id, company_id=co.id, role="owner"))
        return co, owner

    co, owner = make_company("منصتي", "owner@x.test")
    co2, owner2 = make_company("أخرى", "owner2@x.test")
    # sales manager member: not a default digest recipient
    sales = User(email="sales@x.test", full_name="Sales", is_active=True,
                 status=UserStatus.ACTIVE.value,
                 email_verified_at=datetime.utcnow(), password_hash="x",
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
    db.session.add(sales)
    db.session.flush()
    db.session.execute(user_companies.insert().values(
        user_id=sales.id, company_id=co.id, role="sales_manager"))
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
    s1 = ContractSprint(company_id=co.id, contract_id=c.id, seq=1,
                        title="سبرنت 1 — الأساس", duration_days=5,
                        created_by_id=owner.id)
    db.session.add(s1)
    db.session.flush()
    db.session.add(SprintAcceptanceItem(
        company_id=co.id, sprint_id=s1.id, seq=1, text="دخول يعمل",
        is_met=True, created_by_id=owner.id))
    pay = ContractPayment(company_id=co.id, contract_id=c.id,
                          title="دفعة قبول", amount=Decimal("20000"),
                          percent=Decimal("10"), trigger="on_acceptance",
                          created_by_id=owner.id)
    db.session.add(pay)
    db.session.commit()
    svc.link_payment_sprints(c, pay, [s1.id])
    svc.activate_contract(c, owner.id)
    db.session.commit()

    # ── 3) Morning digest ──────────────────────────────────────────
    recips = [u.email for u in svc.digest_recipients(co)]
    check("digest recipients are internal roles only",
          recips == ["owner@x.test"])
    preview = svc.preview_contract_digest(co)
    check("digest preview renders internal content",
          "ملخص العقود الصباحي" in preview["html"]
          and "وايت مون" in preview["html"]
          and preview["recipients"] == ["owner@x.test"])
    check("preview writes no dedupe row",
          ContractDigestSent.query.count() == 0)

    sent_to = []
    import app.services.email as email_svc
    orig_send = email_svc.send_email
    email_svc.send_email = lambda to, subject, html, **kw: (
        sent_to.append((to, subject)) or True)
    orig_smtp = svc._smtp_will_send
    svc._smtp_will_send = lambda company_id: True
    try:
        result = svc.send_test_contract_digest(co, owner)
        check("digest test-send goes to acting user only, tagged",
              result["sent_to"] == "owner@x.test"
              and sent_to[-1][0] == "owner@x.test"
              and sent_to[-1][1].startswith("[تجريبي]")
              and ContractDigestSent.query.count() == 0)
        # cron: disabled -> skip; enabled before time -> skip
        monday_9 = datetime.combine(start, datetime.min.time()) \
            .replace(hour=9)
        out = svc.process_contract_digests(now_local=monday_9)
        check("digest cron skips disabled company", out["sent"] == 0)
        co.contract_digest_enabled = True
        co.contract_digest_time = "08:00"
        db.session.commit()
        out = svc.process_contract_digests(
            now_local=monday_9.replace(hour=7))
        check("digest cron respects configured time", out["sent"] == 0)
        friday_9 = monday_9 + timedelta(days=4)
        out = svc.process_contract_digests(now_local=friday_9)
        check("digest cron skips company rest weekday",
              out["sent"] == 0)
        n_before = len(sent_to)
        out = svc.process_contract_digests(now_local=monday_9)
        check("digest cron sends once to internal recipients",
              out["sent"] == 1 and len(sent_to) == n_before + 1
              and sent_to[-1][0] == "owner@x.test"
              and co.contract_digest_last_sent_on == start)
        out = svc.process_contract_digests(now_local=monday_9)
        check("digest cron dedupes same local day", out["sent"] == 0)
        # log-only SMTP must not burn the day
        svc._smtp_will_send = lambda company_id: False
        out = svc.process_contract_digests(
            now_local=monday_9 + timedelta(days=1))
        check("log-only smtp does not mark digest sent",
              out["sent"] == 0
              and ContractDigestSent.query.filter_by(
                  company_id=co.id,
                  digest_date=start + timedelta(days=1)).count() == 0)
    finally:
        email_svc.send_email = orig_send
        svc._smtp_will_send = orig_smtp

    # ── 6) Expanded agent API ──────────────────────────────────────
    tpl = svc.save_contract_as_template(c, "قالب وايت مون",
                                        actor_id=owner.id)
    db.session.commit()
    raw, _tok = create_agent_key(owner, co, "Muse expanded", [
        "contracts:read", "contracts:write", "contracts:create",
        "tasks:read", "tasks:write"])
    raw_read, _ = create_agent_key(owner, co, "read only",
                                   ["contracts:read", "tasks:read"])
    client = app.test_client()

    def hdr(k):
        return {"Authorization": f"Bearer {k}"}

    resp = client.get(f"/api/v1/agent/contracts/{c.id}/delay-analysis",
                      headers=hdr(raw))
    check("agent delay analysis per contract",
          resp.status_code == 200
          and "totals" in resp.get_json())
    resp = client.get("/api/v1/agent/contracts/delay-analysis",
                      headers=hdr(raw))
    check("agent delay analysis aggregate",
          resp.status_code == 200
          and len(resp.get_json()["contracts"]) >= 1)
    resp = client.get("/api/v1/agent/contracts/templates",
                      headers=hdr(raw))
    data = resp.get_json()
    check("agent templates list without payload",
          resp.status_code == 200 and data["count"] == 1
          and "payload" not in data["templates"][0])
    resp = client.post(
        f"/api/v1/agent/contracts/templates/{tpl.id}/create-contract",
        json={"customer_id": cust.id, "title": "عقد من وكيل",
              "value": 50000, "currency": "EGP",
              "start_date": str(start)}, headers=hdr(raw))
    check("agent create-from-template needs confirm 422",
          resp.status_code == 422)
    resp = client.post(
        f"/api/v1/agent/contracts/templates/{tpl.id}/create-contract",
        json={"confirm": True, "customer_id": cust.id,
              "title": "عقد من وكيل", "value": 50000,
              "currency": "EGP", "start_date": str(start),
              "company_id": co2.id}, headers=hdr(raw))
    check("agent body company mismatch refused 403",
          resp.status_code == 403)
    resp = client.post(
        f"/api/v1/agent/contracts/templates/{tpl.id}/create-contract",
        json={"confirm": True, "customer_id": cust.id,
              "title": "عقد من وكيل", "value": 50000,
              "currency": "EGP", "start_date": str(start)},
        headers=hdr(raw_read))
    check("agent create scope missing refused 403",
          resp.status_code == 403)
    resp = client.post(
        f"/api/v1/agent/contracts/templates/{tpl.id}/create-contract",
        json={"confirm": True, "customer_id": cust.id,
              "title": "عقد من وكيل", "value": 50000,
              "currency": "EGP", "start_date": str(start)},
        headers=hdr(raw))
    check("agent creates draft contract from template",
          resp.status_code == 201
          and resp.get_json()["contract"]["status"] == "draft")

    # tasks write
    resp = client.post("/api/v1/agent/tasks",
                       json={"title": "مهمة وكيل"}, headers=hdr(raw))
    check("agent task create needs confirm", resp.status_code == 422)
    resp = client.post("/api/v1/agent/tasks",
                       json={"confirm": True, "title": "مهمة وكيل",
                             "project_id": c.project_id},
                       headers=hdr(raw))
    check("agent creates task", resp.status_code == 201)
    task_id = resp.get_json()["task"]["id"]
    resp = client.patch(f"/api/v1/agent/tasks/{task_id}",
                        json={"confirm": True, "title": "مهمة معدلة"},
                        headers=hdr(raw))
    check("agent updates task",
          resp.status_code == 200
          and resp.get_json()["task"]["title"] == "مهمة معدلة")
    resp = client.post(f"/api/v1/agent/tasks/{task_id}/status",
                       json={"confirm": True, "status": "DONE"},
                       headers=hdr(raw))
    check("agent sets task status",
          resp.status_code == 200
          and resp.get_json()["task"]["status"] == "DONE")
    resp = client.post("/api/v1/agent/tasks",
                       json={"confirm": True, "title": "x"},
                       headers=hdr(raw_read))
    check("agent tasks:write scope enforced", resp.status_code == 403)

    # client reply + weekly digest: deliver sprint first (force)
    svc.start_sprint(c, s1)
    db.session.commit()
    svc.deliver_sprint(c, s1, force=True)
    db.session.commit()
    url = f"/api/v1/agent/contracts/{c.id}/sprints/{s1.id}/reply"
    resp = client.post(url, json={"confirm": True,
                                  "reply_type": "bogus"},
                       headers=hdr(raw))
    check("agent reply validates reply_type", resp.status_code == 422)
    resp = client.post(url, json={"confirm": True,
                                  "reply_type": "issues"},
                       headers=hdr(raw))
    check("agent reply issues needs text", resp.status_code == 422)
    resp = client.post(url, json={
        "confirm": True, "reply_type": "issues",
        "issues_text": "زر الدخول لا يعمل", "classification": "defect",
        "fix_days": 2}, headers=hdr(raw))
    check("agent records client issues reply",
          resp.status_code == 200)
    db.session.refresh(s1)
    svc.deliver_sprint(c, s1, force=True)
    db.session.commit()
    resp = client.post(url, json={"confirm": True,
                                  "reply_type": "accepted"},
                       headers=hdr(raw))
    check("agent records client acceptance", resp.status_code == 200)
    resp = client.post(f"/api/v1/agent/contracts/{c.id}/weekly-digest",
                       json={"confirm": True}, headers=hdr(raw))
    check("agent sends weekly progress digest with logs",
          resp.status_code == 200
          and len(resp.get_json()["email_logs"]) >= 1)
    resp = client.get("/api/v1/agent/contracts/dashboard",
                      headers=hdr(raw))
    check("agent dashboard expanded serializer",
          resp.status_code == 200
          and "upcoming_totals" in resp.get_json()
          and "next_action" in resp.get_json()["contracts"][0])
    resp = client.get("/api/v1/agent/openapi.json", headers=hdr(raw))
    spec = resp.get_json()
    check("openapi documents expanded actions and scopes",
          "/api/v1/agent/tasks" in spec["paths"]
          and "tasks:write" in spec["x-scopes"]
          and "contracts:create" in spec["x-scopes"])
    check("expanded agent calls audit-logged",
          AgentApiAuditLog.query.filter_by(
              company_id=co.id, action="tasks.create").count() >= 1)

    # digest settings page renders for owner
    web = app.test_client()
    with web.session_transaction() as sess:
        sess["_user_id"] = str(owner.id)
        sess["active_company_id"] = co.id
    resp = web.get("/contracts/")
    check("contracts board shows digest settings card",
          resp.status_code == 200
          and "الملخص الصباحي الداخلي" in resp.get_data(as_text=True))
    resp = web.get("/contracts/digest-preview")
    check("digest preview page renders",
          resp.status_code == 200
          and "ملخص العقود الصباحي" in resp.get_data(as_text=True))

print(f"\n{len(FAILURES)} failures")
sys.exit(1 if FAILURES else 0)
