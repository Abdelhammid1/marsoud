#!/usr/bin/env python3
"""MARSOUD-WHATSAPP-AUTOMATION-01 (Abdelhamid 2026-12-17) — batch 3:
scheduled follow-ups + event automation + button actions. Mocked
Graph API only; nothing is ever sent for real.

Checks:
  1. Follow-up dedupe + due send (approved template w/ buttons,
     params resolved) exactly once.
  2. Customer reply cancels pending follow-ups automatically.
  3. Opt-out cancels, marketing needs recorded opt-in, work
     hours/weekend postpones, daily cap postpones.
  4. Rules: invoice-due sweep, lead-created hook, sprint-delivered
     hook, condition skip, execution ledger + dedup.
  5. Button actions: accept/reject/call/opt-out/transfer via
     webhook payloads, stage updates, idempotent replay.
  6. Invoice PDF + existing payment link in conversation;
     payment-receipt confirmation template on settlement.
  7. Convert conversation to client support ticket + draft quote
     with summary.
  8. Tenant isolation, company master switch, platform kill
     switch, superadmin view, registry/nav ≤6, automation screen.
"""
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []
S = {}
CALLS = []
# Monday 2026-12-21 10:00 Asia/Riyadh = 07:00 UTC (work hours).
NOW = datetime(2026, 12, 21, 7, 0)


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def fake_opener(method, url, payload, token):
    CALLS.append((method, url, payload))
    if url.endswith("/media"):
        return {"id": "media-mock-auto"}
    if url.endswith("/messages"):
        return {"messages": [{"id": f"wamid.auto{len(CALLS)}"}]}
    return {}


def _setup():
    from app import db
    from app.models import (Company, Customer, Invoice, InvoiceStatus,
                            Lead, Plan, User, WhatsAppConversation,
                            WhatsAppIntegration, WhatsAppTemplate,
                            user_companies)
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    for name in ("__WA3_A__", "__WA3_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("wa3-%@x.test")
    plan = Plan.query.filter_by(code="__wa3__").first()
    if not plan:
        plan = Plan(code="__wa3__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["accounting", "sales", "crm", "whatsapp"])
    db.session.flush()

    def _company(name, sub):
        c = Company(name=name, base_currency="SAR", vat_rate=15,
                    subdomain=sub, plan_id=plan.id,
                    intended_plan_id=plan.id, timezone="Asia/Riyadh",
                    weekend_days="4,5",
                    subscription_started_at=datetime.utcnow(),
                    subscription_expires_at=datetime(2999, 1, 1),
                    whatsapp_payment_link_url=(
                        "https://pay.example.test/i/"
                        "{invoice_number}?a={amount}"))
        db.session.add(c)
        db.session.flush()
        return c

    a = _company("__WA3_A__", "wa3a")
    b = _company("__WA3_B__", "wa3b")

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
        db.session.add(u)
        db.session.flush()
        if company_id:
            db.session.execute(user_companies.insert().values(
                user_id=u.id, company_id=company_id, role=role))
        return u

    owner = _user("wa3-owner@x.test", a.id, "owner")
    rep = _user("wa3-rep@x.test", a.id, "sales_rep")
    bowner = _user("wa3-bowner@x.test", b.id, "owner")
    admin = _user("wa3-admin@x.test", superadmin=True)

    def _integration(company_id, phone_id):
        cfg = WhatsAppIntegration(
            company_id=company_id, label="مبيعات", is_default=True,
            is_cloud_enabled=True, phone_number_id=phone_id,
            waba_id=f"waba-{phone_id}", auto_create_lead=True,
            max_per_minute=600, work_start="09:00",
            work_end="18:00", default_assignee_id=owner.id
            if company_id == a.id else bowner.id)
        cfg.set_access_token("mock-token")
        cfg.set_app_secret("mock-secret")
        cfg.ensure_webhook_identity()
        db.session.add(cfg)
        db.session.flush()
        return cfg

    ia = _integration(a.id, "555000555")
    ib = _integration(b.id, "666000666")

    def _template(company_id, integration_id, name, category,
                  body):
        tpl = WhatsAppTemplate(
            company_id=company_id, integration_id=integration_id,
            name=name, language="ar", category=category,
            status="APPROVED",
            components_json=json.dumps([
                {"type": "BODY", "text": body},
                {"type": "BUTTONS", "buttons": [
                    {"type": "QUICK_REPLY", "text": "قبول"},
                    {"type": "QUICK_REPLY", "text": "طلب مكالمة"},
                    {"type": "QUICK_REPLY",
                     "text": "إيقاف الرسائل"}]}],
                ensure_ascii=False),
            variables_json=json.dumps([
                {"index": 1, "label_ar": "الاسم"},
                {"index": 2, "label_ar": "المرجع"}],
                ensure_ascii=False))
        db.session.add(tpl)
        db.session.flush()
        return tpl

    tpl = _template(a.id, ia.id, "followup_utility", "UTILITY",
                    "أهلًا {{1}}، بخصوص {{2}} ننتظر ردك.")
    tpl_mkt = _template(a.id, ia.id, "promo_marketing", "MARKETING",
                        "أهلًا {{1}}، عرض خاص {{2}}.")
    tpl_pay = _template(a.id, ia.id, "payment_received", "UTILITY",
                        "أهلًا {{1}}، استلمنا دفعتك عن {{2}} شكرًا.")
    tpl_b = _template(b.id, ib.id, "followup_utility", "UTILITY",
                      "أهلًا {{1}} {{2}}")
    a.whatsapp_payment_template_id = tpl_pay.id

    lead = Lead(company_id=a.id, client_name="ليد المتابعة",
                phone="0555000111", service_needed="خدمة",
                source="WEBSITE", assigned_to_id=rep.id)
    customer = Customer(company_id=a.id, name="عميل الأتمتة",
                        phone="+966 555 000 222")
    db.session.add_all([lead, customer])
    db.session.flush()
    conv_lead = WhatsAppConversation(
        company_id=a.id, integration_id=ia.id,
        wa_id="966555000111", lead_id=lead.id,
        assigned_to_id=rep.id, last_inbound_at=NOW,
        last_message_at=NOW, profile_name="ليد المتابعة")
    conv_cust = WhatsAppConversation(
        company_id=a.id, integration_id=ia.id,
        wa_id="966555000222", customer_id=customer.id,
        assigned_to_id=rep.id, last_inbound_at=NOW,
        last_message_at=NOW, profile_name="عميل الأتمتة")
    invoice = Invoice(
        company_id=a.id, number="WA3-INV-1",
        customer_id=customer.id, issue_date=date(2026, 12, 20),
        due_date=date(2026, 12, 22), currency="SAR",
        subtotal=1000, total=1000, paid_amount=0,
        status=InvoiceStatus.SENT, created_by_id=owner.id)
    db.session.add_all([conv_lead, conv_cust, invoice])
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, rep=rep.id,
             bowner=bowner.id, admin=admin.id, ia=ia.id, ib=ib.id,
             tpl=tpl.id, tpl_mkt=tpl_mkt.id, tpl_pay=tpl_pay.id,
             tpl_b=tpl_b.id, lead=lead.id, customer=customer.id,
             conv_lead=conv_lead.id, conv_cust=conv_cust.id,
             invoice=invoice.id)


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for key in ("a", "b"):
        if S.get(key):
            teardown_company(S[key])
    teardown_users("wa3-%@x.test")


def _client(uid=None, cid=None):
    from flask import g as _g
    for k in ("_login_user", "active_company", "user_companies",
              "impersonating", "_marsoud_perm_cache"):
        _g.pop(k, None)
    c = S["app"].test_client()
    if uid:
        with c.session_transaction() as s:
            s["_user_id"] = str(uid)
            s["_fresh"] = True
            if cid:
                s["active_company_id"] = cid
    return c


def _get(model, row_id):
    return model.query.get(row_id)


def _payload(wa_id, msg):
    return {"entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": "555000555"},
        "contacts": [{"wa_id": wa_id,
                      "profile": {"name": "عميل"}}],
        "messages": [msg]}}]}]}


@check("1. follow-up dedupe + due send once (template+buttons)")
def _():
    from app import db
    from app.models import WhatsAppFollowup, WhatsAppTemplate
    from app.services.whatsapp_automation import (
        process_due_followups, schedule_followup)
    from app.models import Lead
    tpl = _get(WhatsAppTemplate, S["tpl"])
    lead = _get(Lead, S["lead"])
    row, created = schedule_followup(
        S["a"], tpl, NOW, dedupe_key="test:1", lead=lead,
        params=["{name}", "طلبك"], actor_id=S["rep"])
    assert created
    again, created2 = schedule_followup(
        S["a"], tpl, NOW, dedupe_key="test:1", lead=lead)
    assert not created2 and again.id == row.id
    db.session.commit()
    stats = process_due_followups(now=NOW, opener=fake_opener)
    assert stats["sent"] == 1, stats
    row = _get(WhatsAppFollowup, row.id)
    assert row.status == "sent" and row.message_id
    sent_payloads = [p for (_m, u, p) in CALLS
                     if u.endswith("/messages")]
    assert sent_payloads[-1]["type"] == "template"
    params = sent_payloads[-1]["template"]["components"][0][
        "parameters"]
    assert params[0]["text"] == "ليد المتابعة", params
    stats = process_due_followups(now=NOW, opener=fake_opener)
    assert stats["sent"] == 0
    return "deduped, sent once with resolved params"


@check("2. customer reply cancels pending follow-ups")
def _():
    from app import db
    from app.models import (Lead, WhatsAppConversation,
                            WhatsAppFollowup, WhatsAppIntegration,
                            WhatsAppTemplate)
    from app.services.whatsapp_automation import schedule_followup
    from app.services.whatsapp_foundation import process_payload
    tpl = _get(WhatsAppTemplate, S["tpl"])
    row, _c = schedule_followup(
        S["a"], tpl, NOW + timedelta(days=1),
        dedupe_key="test:cancel-reply",
        lead=_get(Lead, S["lead"]))
    db.session.commit()
    integration = _get(WhatsAppIntegration, S["ia"])
    process_payload(integration, _payload("966555000111", {
        "from": "966555000111", "id": "wamid.reply1",
        "timestamp": str(int(NOW.timestamp())), "type": "text",
        "text": {"body": "تمام، شكرًا"}}))
    row = _get(WhatsAppFollowup, row.id)
    assert row.status == "cancelled", row.status
    assert row.cancel_reason == "customer_reply"
    return "reply cancelled the scheduled follow-up"


@check("3. opt-out / marketing opt-in / work hours / daily cap")
def _():
    from app import db
    from app.models import (Company, Customer, WhatsAppConversation,
                            WhatsAppFollowup, WhatsAppTemplate)
    from app.services.whatsapp_automation import (
        process_due_followups, schedule_followup)
    from app.services.whatsapp_foundation import record_opt
    tpl = _get(WhatsAppTemplate, S["tpl"])
    tpl_mkt = _get(WhatsAppTemplate, S["tpl_mkt"])
    customer = _get(Customer, S["customer"])
    conv = _get(WhatsAppConversation, S["conv_cust"])
    # Marketing without opt-in → skipped.
    row, _c = schedule_followup(
        S["a"], tpl_mkt, NOW, dedupe_key="test:mkt-no-optin",
        customer=customer, conversation=conv)
    db.session.commit()
    process_due_followups(now=NOW, opener=fake_opener)
    row = _get(WhatsAppFollowup, row.id)
    assert row.status == "skipped" and \
        row.cancel_reason == "marketing_no_optin", row.status
    # With recorded opt-in → sent.
    record_opt(S["a"], conv.wa_id, "opt_in", source="manual",
               conversation=conv)
    db.session.commit()
    row, _c = schedule_followup(
        S["a"], tpl_mkt, NOW, dedupe_key="test:mkt-optin",
        customer=customer, conversation=conv)
    db.session.commit()
    process_due_followups(now=NOW, opener=fake_opener)
    assert _get(WhatsAppFollowup, row.id).status == "sent"
    # Opt-out → cancelled, never sent.
    record_opt(S["a"], conv.wa_id, "opt_out", source="keyword",
               conversation=conv)
    db.session.commit()
    row, _c = schedule_followup(
        S["a"], tpl, NOW, dedupe_key="test:optout",
        customer=customer, conversation=conv)
    db.session.commit()
    process_due_followups(now=NOW, opener=fake_opener)
    row = _get(WhatsAppFollowup, row.id)
    assert row.status == "cancelled" and \
        row.cancel_reason == "opt_out"
    record_opt(S["a"], conv.wa_id, "opt_in", source="manual",
               conversation=conv)
    db.session.commit()
    # Weekend (Friday 2026-12-25) → postponed, not sent.
    row, _c = schedule_followup(
        S["a"], tpl, NOW, dedupe_key="test:weekend",
        customer=customer, conversation=conv)
    db.session.commit()
    friday = datetime(2026, 12, 25, 7, 0)
    stats = process_due_followups(now=friday, opener=fake_opener)
    row = _get(WhatsAppFollowup, row.id)
    assert row.status == "scheduled" and \
        row.scheduled_at > friday, (row.status, row.scheduled_at)
    assert stats["postponed"] >= 1
    # Daily cap reached → postponed.
    company = _get(Company, S["a"])
    company.whatsapp_auto_daily_limit = 1
    db.session.commit()
    row2, _c = schedule_followup(
        S["a"], tpl, NOW, dedupe_key="test:daily-cap",
        customer=customer, conversation=conv)
    db.session.commit()
    process_due_followups(now=NOW, opener=fake_opener)
    row2 = _get(WhatsAppFollowup, row2.id)
    assert row2.status == "scheduled" and \
        row2.scheduled_at > NOW, (row2.status, row2.scheduled_at)
    company.whatsapp_auto_daily_limit = 100
    db.session.commit()
    return "opt-out/marketing/work-hours/cap all respected"


@check("4. rules: invoice sweep + lead hook + sprint hook + ledger")
def _():
    from app import db
    from app.models import (Contract, ContractSprint, Lead,
                            SprintStatus, WhatsAppAutomationExecution,
                            WhatsAppAutomationRule, WhatsAppFollowup,
                            WhatsAppTemplate)
    from app.services.whatsapp_automation import sweep_time_events
    tpl = _get(WhatsAppTemplate, S["tpl"])

    def _rule(name, event, condition=None):
        rule = WhatsAppAutomationRule(
            company_id=S["a"], name=name, event_type=event,
            template_id=tpl.id, integration_id=S["ia"],
            delay_minutes=0,
            condition_json=json.dumps(condition or {}),
            is_enabled=True, created_by_id=S["owner"])
        db.session.add(rule)
        db.session.commit()
        return rule

    _rule("قاعدة فاتورة أ", "invoice_due", {"days_before": 1})
    stats = sweep_time_events(now=NOW)
    assert stats.get("invoice_due") == 1, stats
    execution = WhatsAppAutomationExecution.query.filter_by(
        company_id=S["a"], event_type="invoice_due").first()
    assert execution is not None and execution.followup_id
    followup = _get(WhatsAppFollowup, execution.followup_id)
    assert followup.customer_id == S["customer"]
    # Sweep again → dedup, no second follow-up.
    sweep_time_events(now=NOW)
    assert WhatsAppAutomationExecution.query.filter_by(
        company_id=S["a"], event_type="invoice_due").count() == 1

    _rule("ترحيب ليد", "lead_created")
    new_lead = Lead(company_id=S["a"], client_name="ليد جديد",
                    phone="0555000333", service_needed="خدمة",
                    source="WHATSAPP", assigned_to_id=S["rep"])
    db.session.add(new_lead)
    db.session.commit()  # host operation must succeed
    execution = WhatsAppAutomationExecution.query.filter_by(
        company_id=S["a"], event_type="lead_created",
        lead_id=new_lead.id).first()
    assert execution is not None and execution.followup_id, \
        "lead_created hook did not schedule"
    S["lead2"] = new_lead.id

    contract = Contract(
        company_id=S["a"], customer_id=S["customer"],
        title="عقد اختبار", value=5000, currency="SAR",
        start_date=date(2026, 12, 1), created_by_id=S["owner"])
    db.session.add(contract)
    db.session.flush()
    sprint = ContractSprint(
        company_id=S["a"], contract_id=contract.id, seq=1,
        title="المرحلة الأولى", status=SprintStatus.IN_PROGRESS,
        created_by_id=S["owner"])
    db.session.add(sprint)
    db.session.commit()
    _rule("تسليم مرحلة", "sprint_delivered")
    sprint.status = SprintStatus.DELIVERED
    db.session.commit()
    execution = WhatsAppAutomationExecution.query.filter_by(
        company_id=S["a"], event_type="sprint_delivered").first()
    assert execution is not None and execution.followup_id
    S["sprint"] = sprint.id
    S["contract"] = contract.id
    return "invoice/lead/sprint rules scheduled + ledger deduped"


@check("5. button actions x5 via webhook, idempotent")
def _():
    from app import db
    from app.models import (Lead, LeadStatus, WhatsAppButtonAction,
                            WhatsAppConversation,
                            WhatsAppIntegration)
    from app.services.whatsapp_foundation import process_payload
    integration = _get(WhatsAppIntegration, S["ia"])

    def _press(wa_id, payload_id, title, wamid):
        process_payload(integration, _payload(wa_id, {
            "from": wa_id, "id": wamid,
            "timestamp": str(int(NOW.timestamp())),
            "type": "button",
            "button": {"payload": payload_id, "text": title}}))

    lead = _get(Lead, S["lead"])
    lead.status = LeadStatus.PROPOSAL_SENT
    db.session.commit()
    _press("966555000111", "accept", "قبول", "wamid.btn-accept")
    assert _get(Lead, S["lead"]).status == LeadStatus.WON
    # Replay same wamid → no second action row.
    _press("966555000111", "accept", "قبول", "wamid.btn-accept")
    assert WhatsAppButtonAction.query.filter_by(
        company_id=S["a"], action="accept").count() == 1

    _press("966555000333", "reject", "رفض", "wamid.btn-reject")
    assert _get(Lead, S["lead2"]).status == LeadStatus.LOST

    _press("966555000222", "call_request", "طلب مكالمة",
           "wamid.btn-call")
    conv = _get(WhatsAppConversation, S["conv_cust"])
    assert "طلب مكالمة" in conv.tags and conv.status == "open"

    _press("966555000222", "transfer", "تحويل لموظف",
           "wamid.btn-transfer")
    conv = _get(WhatsAppConversation, S["conv_cust"])
    assert "تحويل لموظف" in conv.tags
    assert conv.assigned_to_id is not None

    _press("966555000222", "opt_out", "إيقاف الرسائل",
           "wamid.btn-optout")
    conv = _get(WhatsAppConversation, S["conv_cust"])
    assert conv.opt_out_at is not None
    actions = {a.action for a in WhatsAppButtonAction.query
               .filter_by(company_id=S["a"]).all()}
    assert actions == {"accept", "reject", "call_request",
                       "transfer", "opt_out"}, actions
    # Restore opt-in for later checks.
    from app.services.whatsapp_foundation import record_opt
    record_opt(S["a"], conv.wa_id, "opt_in", source="manual",
               conversation=conv)
    db.session.commit()
    return "accept/reject/call/transfer/opt-out acted + logged"


@check("6. invoice PDF + payment link; payment confirmation")
def _():
    from app import db
    from app.models import (Invoice, Payment, WhatsAppConversation,
                            WhatsAppFollowup, WhatsAppIntegration)
    from app.services.whatsapp_automation import (
        process_due_followups, send_invoice_pdf)
    conv = _get(WhatsAppConversation, S["conv_cust"])
    conv.last_inbound_at = datetime.utcnow()
    db.session.commit()
    message, link = send_invoice_pdf(
        conv, _get(WhatsAppIntegration, S["ia"]),
        _get(Invoice, S["invoice"]), actor_id=S["rep"],
        opener=fake_opener)
    assert message.msg_type == "document"
    assert message.media_filename.endswith(".pdf")
    assert link and "WA3-INV-1" in link, link
    assert link in (message.body or "")
    # Settlement → confirmation follow-up via company default tpl.
    payment = Payment(invoice_id=S["invoice"], company_id=S["a"],
                      amount=1000, method="cash")
    db.session.add(payment)
    db.session.commit()
    followup = WhatsAppFollowup.query.filter_by(
        company_id=S["a"], source="payment_confirmation").first()
    assert followup is not None, "no payment confirmation scheduled"
    assert followup.template_id == S["tpl_pay"]
    process_due_followups(now=datetime.utcnow(),
                          opener=fake_opener)
    followup = _get(WhatsAppFollowup, followup.id)
    # Work-hours may postpone outside 09-18 Riyadh; either sent or
    # still scheduled for next work start — never lost/failed.
    assert followup.status in ("sent", "scheduled"), \
        followup.status
    return "PDF+link sent; confirmation scheduled on payment"


@check("7. convert conversation to support ticket + quote")
def _():
    from app.models import WhatsAppConversation
    from app.services.whatsapp_automation import (
        convert_to_quote, convert_to_support_ticket)
    conv = _get(WhatsAppConversation, S["conv_cust"])
    ticket = convert_to_support_ticket(conv, S["rep"],
                                       title="مشكلة دفع")
    assert ticket.customer_id == S["customer"]
    assert "ملخص المحادثة" in (ticket.description or "")
    quote = convert_to_quote(conv, S["rep"], title="باقة سنوية")
    assert quote.customer_id == S["customer"]
    assert quote.status.value == "DRAFT"
    assert "ملخص المحادثة" in (quote.internal_notes or "")
    assert quote.items and quote.items[0].description == \
        "باقة سنوية"
    return "ticket + draft quote created with summary"


@check("8. isolation + master/platform switches + superadmin + UI")
def _():
    from app import db
    from app.models import (Company, Customer, WhatsAppFollowup,
                            WhatsAppTemplate)
    from app.services.whatsapp_automation import (
        process_due_followups, schedule_followup)
    from app.services.whatsapp_foundation import WhatsAppError
    # Cross-company template refused.
    try:
        schedule_followup(
            S["a"], _get(WhatsAppTemplate, S["tpl_b"]), NOW,
            dedupe_key="test:xcompany",
            customer=_get(Customer, S["customer"]))
        raise AssertionError("cross-company template scheduled")
    except WhatsAppError:
        pass
    # Company master switch stops sends.
    company = _get(Company, S["a"])
    company.whatsapp_automation_enabled = False
    db.session.commit()
    row, _c = schedule_followup(
        S["a"], _get(WhatsAppTemplate, S["tpl"]), NOW,
        dedupe_key="test:master-off",
        customer=_get(Customer, S["customer"]))
    db.session.commit()
    process_due_followups(now=NOW, opener=fake_opener)
    row = _get(WhatsAppFollowup, row.id)
    assert row.status == "skipped" and \
        row.cancel_reason == "automation_off"
    company.whatsapp_automation_enabled = True
    # Platform kill switch stops sends, company cannot override.
    company.whatsapp_automation_superadmin_disabled = True
    db.session.commit()
    row, _c = schedule_followup(
        S["a"], _get(WhatsAppTemplate, S["tpl"]), NOW,
        dedupe_key="test:platform-off",
        customer=_get(Customer, S["customer"]))
    db.session.commit()
    process_due_followups(now=NOW, opener=fake_opener)
    row = _get(WhatsAppFollowup, row.id)
    assert row.status == "skipped" and \
        row.cancel_reason == "platform_off"
    company.whatsapp_automation_superadmin_disabled = False
    db.session.commit()
    # Automation screen + rule create via route; B sees none of A.
    owner_client = _client(S["owner"], S["a"])
    html = owner_client.get(
        "/whatsapp/automation").get_data(as_text=True)
    assert "قاعدة جديدة" in html and "قاعدة فاتورة أ" in html
    r = owner_client.post("/whatsapp/automation/rules/create",
                          data={"event_type": "payment_received",
                                "template_id": S["tpl_pay"],
                                "delay_value": "0",
                                "delay_unit": "minutes",
                                "respect_work_hours": "1"})
    assert r.status_code == 302
    b_html = _client(S["bowner"], S["b"]).get(
        "/whatsapp/automation").get_data(as_text=True)
    assert "قاعدة فاتورة أ" not in b_html
    assert _client(S["bowner"], S["b"]).post(
        f"/whatsapp/automation/followups/{row.id}/cancel"
    ).status_code == 404
    # Superadmin sees automation + can toggle platform switch.
    admin_client = _client(S["admin"])
    html = admin_client.get("/admin/whatsapp").get_data(as_text=True)
    assert "الأتمتة والمتابعات المجدولة" in html
    r = admin_client.post(
        f"/admin/whatsapp/{S['a']}/automation-toggle")
    assert r.status_code == 302
    assert _get(Company, S["a"]).\
        whatsapp_automation_superadmin_disabled is True
    admin_client.post(f"/admin/whatsapp/{S['a']}/automation-toggle")
    assert _get(Company, S["a"]).\
        whatsapp_automation_superadmin_disabled is False
    # Registry + nav ≤6 (no new sidebar link).
    from app.services.feature_registry import _FEATURES
    assert any(f.code == "whatsapp_automation" for f in _FEATURES)
    base = (ROOT / "app/templates/base.html").read_text(
        encoding="utf-8")
    crm_section = base.split("إدارة علاقات العملاء")[1] \
        .split("إدارة العمل")[0]
    import re as _re
    links = _re.findall(r"\('[a-z_]+\\.[a-z_]+',", crm_section)
    assert len(links) <= 6, links
    return "isolation + switches + superadmin + UI + nav ≤6"


def main():
    from app import create_app
    app = create_app()
    S["app"] = app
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
