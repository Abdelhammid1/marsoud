#!/usr/bin/env python3
"""MARSOUD-CONTRACTS-SUITE-01 + MARSOUD-AGENT-API-01 (2026-12-17):
dashboard, safe email preview/test, delay analysis, acceptance
minutes, contract templates, company agent API (tenant isolation,
scopes, role permissions, confirmation, audit, rate limit) and the
agent confirmation-bypass fixes."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-contracts-suite-audit-")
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
        ContractPayment, ContractEmailLog, ContractTemplate,
        AcceptanceMinute, SprintAcceptanceItem, SprintStatus,
        PaymentStatus, Plan, AgentApiAuditLog,
    )
    from app.models.user import user_companies
    from app.services import contracts as svc
    from app.services.legal import get_terms_version
    from app.services.agent_api import create_agent_key
    from app.services.api_tokens import generate_token

    plan = Plan(code="__suite_wide__", name="Wide", name_ar="كاملة",
                allowed_subitems=None)
    plan.set_modules(["accounting", "sales", "purchases", "crm", "hr",
                      "reports", "settings", "contracts"])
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
    co2, owner2 = make_company("شركة أخرى", "owner2@x.test")
    cust = Customer(company_id=co.id, name="بلاك صن",
                    email="client@x.test")
    cust2 = Customer(company_id=co2.id, name="عميل آخر",
                     email="other@x.test")
    db.session.add_all([cust, cust2])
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
    s2 = ContractSprint(company_id=co.id, contract_id=c.id, seq=2,
                        title="سبرنت 2 — الأدوار", duration_days=5,
                        created_by_id=owner.id)
    db.session.add_all([s1, s2])
    db.session.flush()
    db.session.add(SprintAcceptanceItem(
        company_id=co.id, sprint_id=s1.id, seq=1,
        text="تسجيل دخول يعمل", is_met=True, created_by_id=owner.id))
    pay = ContractPayment(company_id=co.id, contract_id=c.id,
                          title="دفعة قبول السبرنت 1",
                          amount=Decimal("20000"), percent=Decimal("10"),
                          trigger="on_acceptance", created_by_id=owner.id)
    signing = ContractPayment(company_id=co.id, contract_id=c.id,
                              title="دفعة التوقيع",
                              amount=Decimal("40000"),
                              percent=Decimal("20"), trigger="fixed_date",
                              due_date=start, created_by_id=owner.id)
    db.session.add_all([pay, signing])
    db.session.commit()
    svc.link_payment_sprints(c, pay, [s1.id])
    svc.activate_contract(c, owner.id)
    db.session.commit()

    # 1) Dashboard
    board = svc.contract_dashboard(company_id=co.id)
    check("dashboard counts + responsibility",
          board["stats"]["contracts"] == 1
          and board["rows"][0]["responsibility"]["holder"] in
          ("us", "client"))
    check("dashboard upcoming payments within 30d",
          any(u["payment"].id == pay.id for u in board["upcoming"]))
    check("dashboard tenant isolation",
          svc.contract_dashboard(company_id=co2.id)["stats"]
          ["contracts"] == 0)

    # 3) Safe email preview + test-send + test mode
    logs_before = ContractEmailLog.query.filter_by(
        contract_id=c.id).count()
    preview = svc.preview_contract_email(c, "sprint_delivered",
                                         sprint=s1)
    check("preview renders actual email html",
          "تسليم" in preview["subject"] and len(preview["html"]) > 200
          and preview["recipients"] == ["client@x.test"])
    result = svc.send_test_contract_email(c, "weekly_progress", owner)
    check("test-send only to acting user with tag",
          result["sent_to"] == "owner@x.test"
          and result["subject"].startswith("[تجريبي]"))
    check("preview/test-send write no client log",
          ContractEmailLog.query.filter_by(contract_id=c.id).count()
          == logs_before)
    co.contract_email_test_mode = True
    db.session.commit()
    svc.notify_client(c, "weekly_progress", "ملخص تقدم عقدكم", ["x"])
    db.session.commit()
    last = ContractEmailLog.query.filter_by(
        contract_id=c.id).order_by(ContractEmailLog.id.desc()).first()
    check("company test mode redirects away from client",
          last.status == "test" and last.recipient == "owner@x.test"
          and last.subject.startswith("[تجريبي]"))
    co.contract_email_test_mode = False
    db.session.commit()

    # 4) Delay analysis from events + forecast drift
    svc.log_event(c, "client_review_overdue", "تأخر عميل", sprint=s1,
                  days_impact=3, cause="client_review_overdue")
    svc.log_event(c, "change_request_approved", "تغيير", sprint=s1,
                  days_impact=2, cause="change_request")
    svc.log_event(c, "rework", "إصلاح", sprint=s1, days_impact=1,
                  cause="rework")
    s1.forecast_end = svc.add_business_days(s1.baseline_end, 8,
                                            svc._rest(c))
    db.session.commit()
    delay = svc.delay_analysis(c)
    check("delay split client/change/rework/us",
          delay["totals"]["client"] == 3
          and delay["totals"]["change_request"] == 2
          and delay["totals"]["rework"] == 1
          and delay["totals"]["us"] == 2
          and delay["totals"]["total"] == 8)
    s1.forecast_end = s1.baseline_end
    db.session.commit()

    # 5) Acceptance minute on explicit acceptance + idempotent
    svc.start_sprint(c, s1)
    svc.deliver_sprint(c, s1, force=True)
    db.session.commit()
    svc.record_client_reply(c, s1, "accepted", accepted_by="portal")
    db.session.commit()
    minute = AcceptanceMinute.query.filter_by(
        contract_id=c.id, sprint_id=s1.id).first()
    check("acceptance minute generated with snapshot",
          minute is not None and minute.kind == "portal"
          and minute.number.startswith("ACC-")
          and minute.snapshot["acceptance_items"]
          and minute.snapshot["payments"])
    svc.accept_sprint(c, s1)
    db.session.commit()
    check("minute generation idempotent",
          AcceptanceMinute.query.filter_by(
              contract_id=c.id, sprint_id=s1.id).count() == 1)

    # 6) Templates: save relative, create proportional, no customer data
    tpl = svc.save_contract_as_template(c, "قالب وايت مون",
                                        actor_id=owner.id)
    db.session.commit()
    payload_txt = str(tpl.payload)
    check("template payload has no customer data",
          "بلاك صن" not in payload_txt
          and "client@x.test" not in payload_txt
          and len(tpl.payload["sprints"]) == 2)
    c2 = svc.create_contract_from_template(
        tpl, customer=cust, title="عقد جديد من قالب",
        value=Decimal("100000"), currency="EGP",
        start_date=start + timedelta(days=30), actor_id=owner.id)
    db.session.commit()
    amounts = sorted(str(p.amount) for p in c2.payments)
    check("template creates proportional payments",
          amounts == ["10000.00", "20000.00"]
          and len(c2.sprints) == 2
          and c2.sprints[0].acceptance_items)
    try:
        svc.create_contract_from_template(
            tpl, customer=cust2, title="x", value=Decimal("1"),
            currency="EGP", start_date=start, actor_id=owner.id)
        check("template cross-tenant customer refused", False)
    except svc.ContractError:
        db.session.rollback()
        check("template cross-tenant customer refused", True)

    # 8) Agent API: keys, scopes, tenant isolation, confirm, audit
    raw, tok = create_agent_key(owner, co, "Muse",
                                ["contracts:read", "tasks:read"])
    raw_write, tok_write = create_agent_key(
        owner, co, "Muse write", ["contracts:read", "contracts:write"])
    raw_legacy, _legacy = generate_token(owner, "mobile")
    client = app.test_client()

    def hdr(raw_key):
        return {"Authorization": f"Bearer {raw_key}"}

    resp = client.get("/api/v1/agent/contracts", headers=hdr(raw))
    data = resp.get_json()
    check("agent reads own company contracts",
          resp.status_code == 200 and data["count"] == 2)
    resp = client.get(f"/api/v1/agent/contracts?company_id={co2.id}",
                      headers=hdr(raw))
    check("agent tenant mismatch refused 403", resp.status_code == 403)
    resp = client.get("/api/v1/agent/invoices", headers=hdr(raw))
    check("agent missing scope refused 403", resp.status_code == 403)
    resp = client.get("/api/v1/agent/contracts", headers=hdr(raw_legacy))
    check("legacy broad token refused on agent API",
          resp.status_code == 403)
    resp = client.get("/api/v1/projects", headers=hdr(raw))
    check("scoped agent key refused on broad mobile API",
          resp.status_code == 403)
    # write without confirm -> 422; with confirm+reason guard works
    url = (f"/api/v1/agent/contracts/{c.id}/payments/{pay.id}/due")
    resp = client.post(url, json={}, headers=hdr(raw_write))
    check("agent write without confirm refused 422",
          resp.status_code == 422)
    resp = client.get("/api/v1/agent/openapi.json", headers=hdr(raw))
    check("openapi served with scopes",
          resp.status_code == 200
          and "contracts:read" in resp.get_json()["x-scopes"])
    check("agent calls audit-logged",
          AgentApiAuditLog.query.filter_by(company_id=co.id).count() >= 5)
    # kill switch per company
    co.agent_api_enabled = False
    db.session.commit()
    resp = client.get("/api/v1/agent/contracts", headers=hdr(raw))
    check("company agent kill switch blocks keys",
          resp.status_code == 403)
    co.agent_api_enabled = True
    db.session.commit()
    # rate limit
    raw_rl, _tok_rl = create_agent_key(
        owner, co, "rl", ["contracts:read"], rate_limit_per_minute=2)
    codes = [client.get("/api/v1/agent/me",
                        headers=hdr(raw_rl)).status_code
             for _ in range(3)]
    check("agent rate limit enforced", codes[-1] == 429)

    # Confirmation-bypass fixes in internal agent
    from app.services.agent_safety import WRITE_TOOL_NAMES
    check("record_invoice_payment is a guarded write tool",
          "record_invoice_payment" in WRITE_TOOL_NAMES)
    from app.agent.tools import execute_tool
    res = execute_tool("record_invoice_payment",
                       {"invoice_id": 999999, "amount": 1,
                        "_confirmed_proposal_id": 12345},
                       co.id, owner.id)
    check("model-invented confirmation does not execute payment",
          isinstance(res, dict)
          and res.get("requires_confirmation") is True)

    # HTTP pages render
    web = app.test_client()
    with web.session_transaction() as sess:
        sess["_user_id"] = str(owner.id)
        sess["active_company_id"] = co.id
    from flask import url_for
    with app.test_request_context():
        urls = {name: url_for(name) for name in (
            "contracts.index", "contracts.templates",
            "contracts.delay_analysis", "agent_keys.keys_page")}
        detail_url = url_for("contracts.detail", contract_id=c.id)
        preview_url = url_for("contracts.email_preview",
                              contract_id=c.id, kind="weekly_progress")
    for name, url in urls.items():
        resp = web.get(url)
        check(f"page renders {name}", resp.status_code == 200)
    resp = web.get(detail_url)
    html = resp.get_data(as_text=True)
    check("detail shows preview/test/template/delay/minutes",
          all(x in html for x in ("معاينة الإيميل", "إرسال تجريبي لي",
                                  "حفظ كقالب", "تحليل أسباب التأخير",
                                  "محاضر القبول")))
    resp = web.get(preview_url)
    check("email preview http renders",
          resp.status_code == 200
          and "ملخص" in resp.get_data(as_text=True))

print(f"\n{len(FAILURES)} failures")
sys.exit(1 if FAILURES else 0)
