#!/usr/bin/env python3
"""MARSOUD-WHATSAPP-REPORTS-01 (Abdelhamid 2026-12-17) — batch 6
(final): reports + superadmin completion. Mocked Graph API only;
nothing is ever sent for real.

Checks:
  1. Company report: volume/failure states, first-response time,
     SLA met/breached + breach-risk forecast, estimated cost per
     category/template/employee/external system/ad campaign,
     Excel + PDF export.
  2. CSAT buttons after close → answer recorded → per-employee /
     per-department report.
  3. Safe segmented broadcast: opt-in only, confirm guard +
     documented reason, gradual batches + daily cap, A/B two
     templates, auto-stop on opt-out/complaint rate.
  4. Catalog from Marsoud inventory → customer pick → draft
     order → confirm-guarded draft invoice; WhatsApp Flow draft
     refused, published (simulated) sent, nfm_reply → draft order.
  5. Unified identity: phone + username + external merge into one
     profile; duplicate-lead prevention.
  6. Customer data export + deletion behind guard + reason.
  7. Mobile push deep link + SLA breach-risk warning before due.
  8. Tenant isolation across reports/broadcast/orders/data.
  9. Superadmin completion stats + export + broadcast kill
     switch, settings UI, registry, nav ≤6.
"""
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []
S = {}
GRAPH_CALLS = []


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def fake_graph(method, url, payload, token):
    GRAPH_CALLS.append((method, url, payload))
    if url.endswith("/messages"):
        return {"messages": [{"id": f"wamid.rep{len(GRAPH_CALLS)}"}]}
    return {}


def _setup():
    from app import db
    from app.models import (Company, Customer, Lead, Plan, Product,
                            User, WhatsAppExternalSystem,
                            WhatsAppIntegration, WhatsAppTemplate,
                            user_companies)
    from app.services import whatsapp_reports as reports
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    reports.GRAPH_OPENER = fake_graph
    for name in ("__WA6_A__", "__WA6_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("wa6-%@x.test")
    plan = Plan.query.filter_by(code="__wa6__").first()
    if not plan:
        plan = Plan(code="__wa6__", name="P", name_ar="P",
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
                    subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(c)
        db.session.flush()
        return c

    a = _company("__WA6_A__", "wa6a")
    b = _company("__WA6_B__", "wa6b")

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

    owner = _user("wa6-owner@x.test", a.id, "owner")
    rep = _user("wa6-rep@x.test", a.id, "sales_rep")
    bowner = _user("wa6-bowner@x.test", b.id, "owner")
    admin = _user("wa6-admin@x.test", superadmin=True)

    def _integration(company_id, phone_id, assignee):
        cfg = WhatsAppIntegration(
            company_id=company_id, label="رقم الشركة",
            is_default=True, is_cloud_enabled=True,
            phone_number_id=phone_id, waba_id=f"waba-{phone_id}",
            source_system="marsoud", auto_create_lead=True,
            max_per_minute=600, work_start="09:00",
            work_end="18:00", default_assignee_id=assignee,
            quality_rating="GREEN",
            messaging_limit_tier="TIER_1K")
        cfg.set_access_token("mock-token")
        cfg.set_app_secret("mock-secret")
        cfg.ensure_webhook_identity()
        db.session.add(cfg)
        db.session.flush()
        return cfg

    ia = _integration(a.id, "555600555", rep.id)
    ib = _integration(b.id, "666600666", bowner.id)
    customer = Customer(company_id=a.id, name="عميل الكتالوج",
                        phone="0555000111",
                        whatsapp_username="catalog.customer")
    lead = Lead(company_id=a.id, client_name="ليد الهوية",
                phone="0555000222", service_needed="استشارة",
                source="WHATSAPP", assigned_to_id=rep.id,
                whatsapp_username="identity.lead")
    db.session.add_all([customer, lead])
    db.session.flush()
    system = WhatsAppExternalSystem(
        company_id=a.id, name="متجر ألفا", source_key="shop6",
        is_enabled=True)
    db.session.add(system)
    db.session.flush()

    def _template(name, category):
        row = WhatsAppTemplate(
            company_id=a.id, integration_id=ia.id, name=name,
            language="ar", category=category, status="APPROVED",
            components_json=json.dumps(
                [{"type": "BODY", "text": "عرض خاص لعملائنا"}],
                ensure_ascii=False),
            variables_json="[]")
        db.session.add(row)
        db.session.flush()
        return row

    tpl_util = _template("order_update6", "UTILITY")
    tpl_mkt_a = _template("promo_a6", "MARKETING")
    tpl_mkt_b = _template("promo_b6", "MARKETING")
    product = Product(company_id=a.id, name="منتج الكتالوج",
                      description="وصف قصير", default_price=150,
                      is_active=True, is_tracked=False)
    product_b = Product(company_id=b.id, name="منتج بيتا",
                        default_price=99, is_active=True,
                        is_tracked=False)
    db.session.add_all([product, product_b])
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, rep=rep.id,
             bowner=bowner.id, admin=admin.id, ia=ia.id, ib=ib.id,
             customer=customer.id, lead=lead.id, system=system.id,
             tpl_util=tpl_util.id, tpl_a=tpl_mkt_a.id,
             tpl_b=tpl_mkt_b.id, product=product.id,
             product_b=product_b.id)


def _teardown():
    from app.services import whatsapp_reports as reports
    reports.GRAPH_OPENER = None
    from tests._teardown import teardown_company, teardown_users
    for key in ("a", "b"):
        if S.get(key):
            teardown_company(S[key])
    teardown_users("wa6-%@x.test")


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
    from app import db
    return db.session.get(model, row_id)


def _conv(company_id, integration_id, wa_id, **kw):
    from app import db
    from app.models import WhatsAppConversation
    conv = WhatsAppConversation(
        company_id=company_id, integration_id=integration_id,
        wa_id=wa_id, status=kw.pop("status", "open"), **kw)
    db.session.add(conv)
    db.session.flush()
    return conv


def _msg(conv, direction, status, **kw):
    from app import db
    from app.models import WhatsAppMessage
    msg = WhatsAppMessage(
        company_id=conv.company_id, conversation_id=conv.id,
        integration_id=conv.integration_id, direction=direction,
        status=status, msg_type=kw.pop("msg_type", "text"),
        body=kw.pop("body", "نص"), source=kw.pop("source", "manual"),
        **kw)
    db.session.add(msg)
    db.session.flush()
    return msg


def _inbound_payload(wa_id, button_id, title, wamid, phone_id,
                     interactive_type="button_reply", extra=None):
    inter = {"type": interactive_type}
    if extra:
        inter.update(extra)
    else:
        inter[interactive_type] = {"id": button_id, "title": title}
    return {"entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": phone_id},
        "contacts": [{"wa_id": wa_id,
                      "profile": {"name": "عميل"}}],
        "messages": [{
            "from": wa_id, "id": wamid, "type": "interactive",
            "timestamp": str(int(datetime.utcnow().timestamp())),
            "interactive": inter}],
    }}]}]}


@check("1. report volume/failures/first-response/SLA/cost + export")
def _():
    from app import db
    from app.models import WhatsAppTemplate
    from app.services import whatsapp_reports as reports
    now = datetime.utcnow()
    conv = _conv(
        S["a"], S["ia"], "966555100001", assigned_to_id=S["rep"],
        department="المبيعات", referral_campaign="حملة رمضان",
        referral_cost=40, first_inbound_at=now - timedelta(hours=2),
        first_response_at=now - timedelta(hours=2, minutes=-30),
        sla_due_at=now - timedelta(hours=1),
        last_inbound_at=now - timedelta(minutes=5),
        last_message_at=now)
    S["conv_report"] = conv.id
    _msg(conv, "in", "received", source="webhook")
    _msg(conv, "out", "read", template_name="order_update6",
         msg_type="template", sent_by_id=S["rep"])
    _msg(conv, "out", "delivered", template_name="promo_a6",
         msg_type="template", sent_by_id=S["rep"],
         external_system_id=S["system"], source="external")
    _msg(conv, "out", "sent", body="رد حر", sent_by_id=S["owner"])
    _msg(conv, "out", "failed", template_name="promo_a6",
         msg_type="template", error_code="131047",
         error_message="خارج النافذة")
    # SLA breached (no reply, due passed) + at-risk (due in 5m).
    _conv(S["a"], S["ia"], "966555100002",
          first_inbound_at=now - timedelta(hours=3),
          sla_due_at=now - timedelta(hours=2),
          last_inbound_at=now - timedelta(hours=3))
    risk = _conv(S["a"], S["ia"], "966555100003",
                 assigned_to_id=S["rep"],
                 first_inbound_at=now - timedelta(minutes=55),
                 sla_due_at=now + timedelta(minutes=5),
                 last_inbound_at=now - timedelta(minutes=55))
    S["conv_risk"] = risk.id
    db.session.commit()
    reports.set_cost_rates(
        S["a"], {"UTILITY": 0.05, "MARKETING": 0.10,
                 "SERVICE": 0.01}, actor_id=S["owner"])
    report = reports.company_report(S["a"], days=30, now=now)
    assert report["inbound"] == 1 and report["outbound"] == 4
    assert report["failed"] == 1
    assert report["failure_reasons"] == {"131047": 1}
    assert report["first_response"]["avg_minutes"] == 30.0
    assert report["sla"]["met"] == 1
    assert report["sla"]["breached"] == 1
    levels = {r["conversation"].wa_id: r["level"]
              for r in report["sla"]["at_risk"]}
    assert levels.get("966555100003") == "at_risk", levels
    assert levels.get("966555100002") == "breached", levels
    # 0.05 utility + 0.10 marketing + 0.01 service = 0.16
    assert report["cost"]["total"] == 0.16, report["cost"]
    assert report["cost"]["by_template"]["promo_a6"]["count"] == 1
    assert report["cost"]["by_external"]["متجر ألفا"]["cost"] == 0.10
    assert report["cost"]["by_campaign"]["حملة رمضان"]["count"] == 3
    assert report["cost"]["referral_cost_by_campaign"][
        "حملة رمضان"] == 40.0
    assert any("wa6-rep" in k
               for k in report["cost"]["by_employee"])
    xlsx = reports.export_report_excel(report).getvalue()
    assert xlsx[:2] == b"PK" and len(xlsx) > 1000
    pdf = reports.export_report_pdf(report).getvalue()
    assert pdf[:4] == b"%PDF" and len(pdf) > 1000
    # Route export works for the owner.
    c = _client(S["owner"], S["a"])
    assert c.get("/whatsapp/reports").status_code == 200
    r = c.get("/whatsapp/reports/export.xlsx")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    r = c.get("/whatsapp/reports/export.pdf")
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
    return "volume/failure/30m first-response/SLA forecast/cost " \
           "0.16 by template+employee+external+campaign, xlsx+pdf"


@check("2. CSAT buttons after close + employee/department report")
def _():
    from app import db
    from app.models import (Company, WhatsAppConversation,
                            WhatsAppIntegration)
    from app.services import whatsapp_reports as reports
    from app.services.whatsapp_foundation import process_payload
    now = datetime.utcnow()
    conv = _conv(S["a"], S["ia"], "966555100010",
                 assigned_to_id=S["rep"], department="المبيعات",
                 status="resolved", closed_at=now,
                 last_inbound_at=now - timedelta(minutes=10),
                 last_message_at=now)
    S["conv_csat"] = conv.id
    db.session.commit()
    # Off by default: closing hook sends nothing until opt-in.
    assert reports.maybe_send_csat_on_close(conv) is None
    company = _get(Company, S["a"])
    company.whatsapp_csat_enabled = True
    db.session.commit()
    survey = reports.maybe_send_csat_on_close(
        conv, actor_id=S["rep"], opener=fake_graph)
    assert survey is not None and survey.status == "sent"
    payload = GRAPH_CALLS[-1][2]
    buttons = payload["interactive"]["action"]["buttons"]
    assert [b["reply"]["id"] for b in buttons] == \
        ["csat:5", "csat:3", "csat:1"]
    # Idempotent per close cycle.
    again = reports.send_csat(conv, opener=fake_graph)
    assert again.id == survey.id
    integration = _get(WhatsAppIntegration, S["ia"])
    process_payload(integration, _inbound_payload(
        "966555100010", "csat:5", "ممتاز", "wamid.csat1",
        integration.phone_number_id))
    from app.models import WhatsAppCsatSurvey
    answered = _get(WhatsAppCsatSurvey, survey.id)
    assert answered.status == "answered" and answered.score == 5
    report = reports.csat_report(S["a"])
    assert report["answered"] == 1 and report["avg_score"] == 5.0
    assert report["satisfied_pct"] == 100
    assert any("wa6-rep" in k for k in report["by_employee"])
    assert report["by_department"]["المبيعات"]["avg"] == 5.0
    return "opt-in CSAT buttons, answer 5, employee+department avg"


@check("3. broadcast opt-in only, A/B, gradual, guard, auto-stop")
def _():
    from app import db
    from app.models import WhatsAppTemplate
    from app.services import whatsapp_reports as reports
    from app.services.whatsapp_foundation import (
        WhatsAppError, record_opt)
    # 12 opted-in + 1 never opted + 1 opted out.
    for i in range(12):
        wa = f"966555200{i:03d}"
        _conv(S["a"], S["ia"], wa, department="المبيعات",
              last_inbound_at=datetime.utcnow())
        record_opt(S["a"], wa, "opt_in", source="button")
    _conv(S["a"], S["ia"], "966555200099",
          last_inbound_at=datetime.utcnow())
    _conv(S["a"], S["ia"], "966555200098",
          last_inbound_at=datetime.utcnow())
    record_opt(S["a"], "966555200098", "opt_out", source="keyword")
    db.session.commit()
    tpl_a = _get(WhatsAppTemplate, S["tpl_a"])
    tpl_b = _get(WhatsAppTemplate, S["tpl_b"])
    # Auto-stop campaign first: all 12 in one batch, 1 complaint
    # = 8.3% > 5% threshold → stopped automatically.
    b1 = reports.create_broadcast(
        S["a"], "حملة إيقاف", tpl_a, template_b=tpl_b,
        batch_size=20, daily_cap=100, stop_rate_pct=5,
        actor_id=S["owner"])
    stats = reports.broadcast_stats(b1)
    assert stats["total"] == 12, stats  # opt-in only
    assert stats["by_variant"]["A"]["total"] == 6
    assert stats["by_variant"]["B"]["total"] == 6
    for bad_kwargs in ({"confirm": False, "reason": "سبب موثق"},
                       {"confirm": True, "reason": ""}):
        try:
            reports.start_broadcast(b1, opener=fake_graph,
                                    **bad_kwargs)
            raise AssertionError("guard must refuse")
        except WhatsAppError:
            pass
    result = reports.start_broadcast(
        b1, confirm=True, reason="اختبار إيقاف تلقائي موثق",
        actor_id=S["owner"], opener=fake_graph)
    assert result["sent"] == 12 and b1.status == "completed"
    templates_sent = [c[2]["template"]["name"]
                      for c in GRAPH_CALLS
                      if c[2].get("type") == "template"]
    assert templates_sent.count("promo_a6") >= 6
    assert templates_sent.count("promo_b6") == 6
    # Second campaign: gradual batches + daily cap, then complaint
    # rate auto-stops it while still running.
    b2 = reports.create_broadcast(
        S["a"], "حملة تدريجية", tpl_a, template_b=tpl_b,
        batch_size=4, daily_cap=10, stop_rate_pct=5,
        actor_id=S["owner"])
    result = reports.start_broadcast(
        b2, confirm=True, reason="بث تدريجي آمن موثق",
        actor_id=S["owner"], opener=fake_graph)
    assert result["sent"] == 4 and result["pending"] == 8
    result = reports.process_broadcast(b2, opener=fake_graph)
    assert result["sent"] == 4, result
    result = reports.process_broadcast(b2, opener=fake_graph)
    assert result["sent"] == 2, result  # daily cap 10 reached
    assert reports.broadcast_stats(b2)["pending"] == 2
    # One opt-out among 10 sent = 10% > 5% → auto-stop.
    reports.note_broadcast_reaction(S["a"], "966555200000",
                                    "opted_out")
    db.session.expire_all()
    from app.models import WhatsAppBroadcast
    b2 = _get(WhatsAppBroadcast, b2.id)
    assert b2.status == "stopped", b2.status
    assert "إيقاف تلقائي" in (b2.stop_reason or "")
    return "opt-in 12/14, A/B 6+6, batch 4+daily cap 10, " \
           "guard+reason, auto-stop at 10%>5%"


@check("4. catalog → draft order → draft invoice; Flow simulated")
def _():
    from app import db
    from app.models import (WhatsAppConversation,
                            WhatsAppIntegration, InvoiceStatus)
    from app.services import whatsapp_reports as reports
    from app.services.whatsapp_foundation import (
        WhatsAppError, process_payload)
    now = datetime.utcnow()
    conv = _conv(S["a"], S["ia"], "966555100020",
                 assigned_to_id=S["rep"], customer_id=S["customer"],
                 last_inbound_at=now - timedelta(minutes=5),
                 last_message_at=now)
    S["conv_catalog"] = conv.id
    db.session.commit()
    message = reports.send_catalog(conv, actor_id=S["rep"],
                                   opener=fake_graph)
    assert message.status == "sent"
    payload = GRAPH_CALLS[-1][2]
    rows = payload["interactive"]["action"]["sections"][0]["rows"]
    assert rows[0]["id"] == f"product:{S['product']}"
    integration = _get(WhatsAppIntegration, S["ia"])
    process_payload(integration, _inbound_payload(
        "966555100020", f"product:{S['product']}", "منتج الكتالوج",
        "wamid.cat1", integration.phone_number_id,
        interactive_type="list_reply"))
    from app.models import WhatsAppCatalogOrder
    order = (WhatsAppCatalogOrder.query.filter_by(
        company_id=S["a"], conversation_id=conv.id)
        .order_by(WhatsAppCatalogOrder.id.desc()).first())
    assert order is not None and order.source == "customer_list"
    assert float(order.total) == 150.0 and order.status == "draft"
    # Convert needs explicit confirm; result is a DRAFT invoice.
    try:
        reports.convert_order_to_invoice(order, confirm=False)
        raise AssertionError("guard must refuse")
    except WhatsAppError:
        pass
    invoice = reports.convert_order_to_invoice(
        order, confirm=True, actor_id=S["rep"])
    assert invoice.status == InvoiceStatus.DRAFT
    assert order.status == "converted"
    assert invoice.items[0].product_id == S["product"]
    # Flow: draft refused with explicit next step; published
    # (simulated Meta id) sends; nfm_reply → draft order.
    flow = reports.create_flow(
        S["a"], "طلب سريع", kind="order",
        definition={"body_text": "اطلب من هنا", "cta_text": "اطلب",
                    "screens": [{"id": "START", "title": "طلب",
                                 "fields": [
                                     {"name": "product_id",
                                      "label": "المنتج"}]}]},
        actor_id=S["owner"])
    assert flow.status == "draft"
    try:
        reports.send_flow(conv, flow, opener=fake_graph)
        raise AssertionError("draft flow must refuse")
    except WhatsAppError as exc:
        assert "انشره في Meta" in str(exc)
    flow.meta_flow_id = "flow-meta-123"
    flow.status = "published"
    db.session.commit()
    sent = reports.send_flow(conv, flow, actor_id=S["rep"],
                             opener=fake_graph)
    assert sent.status == "sent"
    payload = GRAPH_CALLS[-1][2]
    assert payload["interactive"]["type"] == "flow"
    assert payload["interactive"]["action"]["parameters"][
        "flow_id"] == "flow-meta-123"
    token = payload["interactive"]["action"]["parameters"][
        "flow_token"]
    process_payload(integration, _inbound_payload(
        "966555100020", None, None, "wamid.flow1",
        integration.phone_number_id, interactive_type="nfm_reply",
        extra={"nfm_reply": {"response_json": json.dumps({
            "flow_token": token,
            "product_id": str(S["product"]), "qty": 2})}}))
    from app.models import WhatsAppFlowResponse
    response = WhatsAppFlowResponse.query.filter_by(
        company_id=S["a"], conversation_id=conv.id).first()
    assert response is not None and response.order_id
    flow_order = _get(WhatsAppCatalogOrder, response.order_id)
    assert flow_order.source == "flow"
    assert float(flow_order.total) == 300.0
    return "catalog list, pick→draft order 150→draft invoice, " \
           "flow draft refused/published sent/nfm→order 300"


@check("5. unified identity merge + duplicate-lead prevention")
def _():
    from app.services import whatsapp_reports as reports
    by_phone = reports.resolve_identity(
        S["a"], wa_id="966555000222", lead_id=S["lead"],
        display_name="ليد الهوية")
    by_username = reports.resolve_identity(
        S["a"], username="@Identity.Lead")
    assert by_phone.id != by_username.id
    merged = reports.resolve_identity(
        S["a"], wa_id="966555000222", username="identity.lead",
        external_system_id=S["system"],
        external_customer_id="cust-77")
    assert merged.id == by_phone.id
    from app.models import WhatsAppIdentityLink
    kinds = {link.kind for link in
             WhatsAppIdentityLink.query.filter_by(
                 profile_id=merged.id).all()}
    assert kinds == {"phone", "username", "external"}, kinds
    dup = reports.find_duplicate_lead(
        S["a"], wa_id="966555000222", username="identity.lead")
    assert dup is not None and dup.id == S["lead"]
    dup2 = reports.find_duplicate_lead(S["a"],
                                       username="IDENTITY.LEAD")
    assert dup2 is not None and dup2.id == S["lead"]
    assert reports.find_duplicate_lead(
        S["a"], wa_id="966500000000") is None
    # Other company never resolves this identity.
    assert reports.resolve_identity(
        S["b"], wa_id="966555000222", create=False) is None
    return "phone+username+external one profile, dup lead found"


@check("6. customer data export/delete guard + documented reason")
def _():
    from app import db
    from app.models import (WhatsAppConversation, WhatsAppDataRequest,
                            WhatsAppMessage)
    from app.services import whatsapp_reports as reports
    from app.services.whatsapp_foundation import WhatsAppError
    conv = _conv(S["a"], S["ia"], "966555100030",
                 profile_name="عميل البيانات",
                 last_inbound_at=datetime.utcnow())
    _msg(conv, "in", "received", body="بياناتي لو سمحت",
         source="webhook")
    _msg(conv, "out", "sent", body="حاضر")
    db.session.commit()
    try:
        reports.export_customer_data(conv, "")
        raise AssertionError("reason required")
    except WhatsAppError:
        pass
    data = reports.export_customer_data(
        conv, "طلب العميل تصدير بياناته", actor_id=S["owner"])
    assert len(data["messages"]) == 2
    assert data["conversation"]["wa_id"] == "966555100030"
    for kwargs in ({"confirm": False, "reason": "طلب العميل الحذف"},
                   {"confirm": True, "reason": ""}):
        try:
            reports.delete_customer_data(conv, **kwargs)
            raise AssertionError("guard must refuse")
        except WhatsAppError:
            pass
    counts = reports.delete_customer_data(
        conv, confirm=True, reason="طلب العميل حذف بياناته كتابة",
        actor_id=S["owner"])
    assert counts["messages"] == 2
    assert WhatsAppMessage.query.filter_by(
        conversation_id=conv.id).count() == 0
    db.session.expire_all()
    conv = _get(WhatsAppConversation, conv.id)
    assert conv.wa_id.startswith("deleted:")
    assert conv.profile_name is None
    rows = WhatsAppDataRequest.query.filter_by(
        company_id=S["a"], conversation_id=conv.id).all()
    assert {r.kind for r in rows} == {"export", "delete"}
    assert all(r.reason for r in rows)
    return "export JSON data, delete anonymises, evidence kept"


@check("7. push deep link + SLA breach-risk warning before due")
def _():
    from app.models import Notification
    from app.services import whatsapp_reports as reports
    from app.services.opsflow_extras import _PUSH_ENABLED_KINDS
    assert "WHATSAPP_MESSAGE" in _PUSH_ENABLED_KINDS
    result = reports.check_sla_risk()
    assert result["warned"] >= 1
    notes = Notification.query.filter_by(
        company_id=S["a"], kind="WHATSAPP_MESSAGE").all()
    risk_notes = [n for n in notes
                  if n.link_url == f"/whatsapp/{S['conv_risk']}"]
    assert risk_notes, [n.link_url for n in notes]
    assert "قربت تعدّي" in risk_notes[0].title
    # Once only per conversation.
    assert reports.check_sla_risk()["warned"] == 0
    return "WHATSAPP_MESSAGE push-enabled, deep link, warned once"


@check("8. tenant isolation: reports/broadcast/orders/data")
def _():
    from app.services import whatsapp_reports as reports
    report_b = reports.company_report(S["b"], days=30)
    assert report_b["inbound"] == 0 and report_b["outbound"] == 0
    assert report_b["cost"]["total"] == 0
    # Company B owner cannot open A's conversation actions.
    c = _client(S["bowner"], S["b"])
    for path in (f"/whatsapp/{S['conv_catalog']}/catalog/send",
                 f"/whatsapp/{S['conv_catalog']}/data/export",
                 f"/whatsapp/{S['conv_catalog']}/data/delete"):
        r = c.post(path, data={"reason": "محاولة عابرة للشركات",
                               "confirm": "1"})
        assert r.status_code == 404, (path, r.status_code)
    # B's reports screen shows none of A's campaign/cost.
    r = c.get("/whatsapp/reports")
    assert r.status_code == 200
    assert "حملة رمضان" not in r.get_data(as_text=True)
    # Cross-company template/product refused in service layer.
    from app.models import WhatsAppTemplate, WhatsAppConversation
    from app.services.whatsapp_foundation import WhatsAppError
    tpl_a = _get(WhatsAppTemplate, S["tpl_a"])
    try:
        reports.create_broadcast(S["b"], "عابرة", tpl_a)
        raise AssertionError("cross-company template must refuse")
    except WhatsAppError:
        pass
    conv_b = _conv(S["b"], S["ib"], "966666100001",
                   last_inbound_at=datetime.utcnow())
    from app import db
    db.session.commit()
    try:
        reports.create_draft_order(conv_b, [(S["product"], 1)])
        raise AssertionError("cross-company product must refuse")
    except WhatsAppError:
        pass
    return "B sees empty report, A actions 404, cross refs refused"


@check("9. superadmin completion + export + kill switch + UI/nav")
def _():
    from app.models import Company
    from app.services import whatsapp_reports as reports
    stats = reports.superadmin_reports_stats(days=30)
    row_a = [r for r in stats["rows"]
             if r["company"].id == S["a"]][0]
    assert row_a["inbound"] >= 1 and row_a["failed"] == 1
    assert row_a["csat_answered"] == 1
    assert row_a["broadcasts"] == 2
    assert stats["quality"].get("GREEN", 0) >= 2
    xlsx = reports.export_superadmin_excel(stats).getvalue()
    assert xlsx[:2] == b"PK"
    admin_client = _client(S["admin"])
    r = admin_client.get("/admin/whatsapp")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "التقارير والإكمال" in html
    assert "إيقاف البث منصّيًا" in html
    r = admin_client.get("/admin/whatsapp/export.xlsx")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    # Platform broadcast kill switch stops new broadcasts.
    admin_client.post(f"/admin/whatsapp/{S['a']}/broadcast-toggle")
    from app import db
    db.session.expire_all()
    assert _get(Company, S["a"]).\
        whatsapp_broadcast_superadmin_disabled is True
    from app.models import WhatsAppTemplate
    from app.services.whatsapp_foundation import WhatsAppError
    try:
        reports.create_broadcast(
            S["a"], "موقوفة منصّيًا",
            _get(WhatsAppTemplate, S["tpl_a"]))
        raise AssertionError("platform kill must refuse")
    except WhatsAppError as exc:
        assert "إدارة المنصة" in str(exc)
    admin_client.post(f"/admin/whatsapp/{S['a']}/broadcast-toggle")
    db.session.expire_all()
    assert _get(Company, S["a"]).\
        whatsapp_broadcast_superadmin_disabled is False
    # Company reports UI renders folded sections.
    c = _client(S["owner"], S["a"])
    html = c.get("/whatsapp/reports").get_data(as_text=True)
    for needle in ("تقارير واتساب والإكمال", "بث مجزأ آمن",
                   "كتالوج المنتجات", "WhatsApp Flows",
                   "هوية العميل الموحدة", "رضا العملاء"):
        assert needle in html, needle
    # Registry + nav ≤6 (no new sidebar link).
    from app.services.feature_registry import _FEATURES, _MODULES
    assert any(f.code == "whatsapp_reports" for f in _FEATURES)
    assert any("whatsapp_reports" in m.blueprint_prefixes
               for m in _MODULES if m.code == "whatsapp")
    base = (ROOT / "app/templates/base.html").read_text(
        encoding="utf-8")
    crm_section = base.split("إدارة علاقات العملاء")[1] \
        .split("إدارة العمل")[0]
    import re as _re
    links = _re.findall(r"\('[a-z_]+\.[a-z_]+',", crm_section)
    assert len(links) <= 6, links
    return "superadmin stats/export/kill switch/UI/registry/nav ≤6"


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
