#!/usr/bin/env python3
"""MARSOUD-WHATSAPP-INBOX-01 (Abdelhamid 2026-12-17) — batch 2:
inbox + manual reply + templates. Mocked Graph API only; nothing
is ever sent for real.

Checks:
  1. Text reply inside 24h window sends (mocked) + LeadActivity +
     first-response stamp; outside window refused server-side with
     a human message suggesting a template.
  2. Rep sees only assigned conversations (list + detail 404);
     owner sees all; search/tag/source/unread filters.
  3. Template create with quick-reply/URL/phone buttons +
     variables, submit to Meta (mocked) PENDING, sync APPROVED,
     send outside window with variables; Arabic pack of 5.
  4. Private media: outbound upload (mocked), expiring signed
     link + permission check, inbound download, traversal guard.
  5. Assignment validation, first-response SLA escalation (once),
     typing soft-lock collision + explicit force.
  6. Welcome department menu + routing on pick; out-of-hours
     reply once per day.
  7. Test mode: customer send refused, test send only to the
     company test number.
  8. Send queue retry/backoff/dead-letter + manual retry;
     webhook replay idempotent.
  9. Tenant isolation (conversation/template/queue/media),
     superadmin templates/failures view, registry/nav ≤6.
"""
import io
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
CALLS = []


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def fake_opener(method, url, payload, token):
    CALLS.append((method, url, payload))
    if url.endswith("/media"):
        return {"id": "media-mock-1"}
    if "/message_templates" in url and method == "POST":
        return {"id": "tpl-meta-1", "status": "PENDING"}
    if "/message_templates" in url and method == "GET":
        return {"data": [{
            "id": "tpl-meta-9", "name": "synced_tpl",
            "language": "ar", "category": "UTILITY",
            "status": "APPROVED",
            "components": [
                {"type": "BODY",
                 "text": "أهلًا {{1}}، طلبك {{2}} جاهز."},
                {"type": "BUTTONS", "buttons": [
                    {"type": "QUICK_REPLY", "text": "تمام"}]}]}]}
    if url.endswith("/messages"):
        return {"messages": [{"id": f"wamid.mock{len(CALLS)}"}]}
    return {}


def failing_opener(method, url, payload, token):
    from app.services.whatsapp_inbox import GraphError
    raise GraphError("عطل مؤقت عند Meta (محاكاة)", code="131000")


def _setup():
    from app import db
    from app.models import (Company, Customer, Lead, Plan, User,
                            WhatsAppConversation, WhatsAppIntegration,
                            user_companies)
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    for name in ("__WA2_A__", "__WA2_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("wa2-%@x.test")
    plan = Plan.query.filter_by(code="__wa2__").first()
    if not plan:
        plan = Plan(code="__wa2__", name="P", name_ar="P",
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

    a = _company("__WA2_A__", "wa2a")
    b = _company("__WA2_B__", "wa2b")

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

    owner = _user("wa2-owner@x.test", a.id, "owner")
    rep = _user("wa2-rep@x.test", a.id, "sales_rep")
    rep2 = _user("wa2-rep2@x.test", a.id, "sales_rep")
    bowner = _user("wa2-bowner@x.test", b.id, "owner")
    admin = _user("wa2-admin@x.test", superadmin=True)

    def _integration(company_id, phone_id):
        cfg = WhatsAppIntegration(
            company_id=company_id, label="مبيعات", is_default=True,
            is_cloud_enabled=True, phone_number_id=phone_id,
            waba_id=f"waba-{phone_id}", auto_create_lead=True,
            max_per_minute=600, sla_first_response_minutes=60)
        cfg.set_access_token("mock-token")
        cfg.set_app_secret("mock-secret")
        cfg.ensure_webhook_identity()
        db.session.add(cfg)
        db.session.flush()
        return cfg

    ia = _integration(a.id, "333000333")
    ib = _integration(b.id, "444000444")
    lead = Lead(company_id=a.id, client_name="ليد الصندوق",
                phone="0555000333", service_needed="خدمة",
                source="WEBSITE", assigned_to_id=rep.id)
    customer = Customer(company_id=a.id, name="عميل الصندوق",
                        phone="+966 555 000 444")
    db.session.add_all([lead, customer])
    db.session.flush()
    now = datetime.utcnow()

    def _conv(company_id, integration_id, wa_id, assignee,
              last_inbound, **kw):
        conv = WhatsAppConversation(
            company_id=company_id, integration_id=integration_id,
            wa_id=wa_id, assigned_to_id=assignee,
            last_inbound_at=last_inbound, last_message_at=now, **kw)
        db.session.add(conv)
        db.session.flush()
        return conv

    conv_rep = _conv(a.id, ia.id, "966555000333", rep.id, now,
                     lead_id=lead.id, profile_name="ليد الصندوق",
                     source_label="رسالة واردة", unread_count=2)
    conv_rep.tags = ["مهم"]
    conv_other = _conv(a.id, ia.id, "966555000999", rep2.id, now,
                       profile_name="عميل زميل")
    conv_old = _conv(a.id, ia.id, "966555000444", rep.id,
                     now - timedelta(hours=25),
                     customer_id=customer.id,
                     profile_name="عميل الصندوق")
    conv_b = _conv(b.id, ib.id, "966555000333", bowner.id, now,
                   profile_name="شركة أخرى")
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, rep=rep.id,
             rep2=rep2.id, bowner=bowner.id, admin=admin.id,
             ia=ia.id, ib=ib.id, lead=lead.id,
             customer=customer.id, conv_rep=conv_rep.id,
             conv_other=conv_other.id, conv_old=conv_old.id,
             conv_b=conv_b.id)


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for key in ("a", "b"):
        if S.get(key):
            teardown_company(S[key])
    teardown_users("wa2-%@x.test")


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


def _conv(conv_id):
    from app.models import WhatsAppConversation
    return WhatsAppConversation.query.get(conv_id)


def _integration(iid=None):
    from app.models import WhatsAppIntegration
    return WhatsAppIntegration.query.get(iid or S["ia"])


@check("1. 24h window: inside sends, outside refused + template hint")
def _():
    from app import db
    from app.models import LeadActivity
    from app.services.whatsapp_foundation import WhatsAppError
    from app.services.whatsapp_inbox import send_text, window_state
    conv = _conv(S["conv_rep"])
    conv.first_inbound_at = datetime.utcnow()
    db.session.commit()
    assert window_state(conv)["open"]
    msg = send_text(conv, _integration(), "أهلًا بيك، تحت أمرك",
                    actor_id=S["rep"], opener=fake_opener)
    assert msg.status == "sent" and msg.wamid
    assert _conv(S["conv_rep"]).first_response_at is not None
    acts = LeadActivity.query.filter_by(
        lead_id=S["lead"], company_id=S["a"]).all()
    assert any("صادرة" in (x.subject or "") for x in acts)
    old = _conv(S["conv_old"])
    assert not window_state(old)["open"]
    try:
        send_text(old, _integration(), "نص خارج النافذة",
                  actor_id=S["rep"], opener=fake_opener)
        raise AssertionError("outside-window text was not refused")
    except WhatsAppError as exc:
        assert "قالب" in str(exc) and "24" in str(exc)
    # Route-level refusal is human too (AJAX JSON).
    r = _client(S["owner"], S["a"]).post(
        f"/whatsapp/{S['conv_old']}/reply",
        data={"body": "محاولة"},
        headers={"X-Requested-With": "fetch",
                 "Accept": "application/json"})
    assert r.status_code == 400
    assert "قالب" in r.get_json()["error"]
    return "inside sent + activity; outside refused with template hint"


@check("2. rep visibility + filters/search")
def _():
    rep_client = _client(S["rep"], S["a"])
    html = rep_client.get("/whatsapp/").get_data(as_text=True)
    assert "ليد الصندوق" in html and "عميل زميل" not in html
    assert rep_client.get(
        f"/whatsapp/{S['conv_other']}").status_code == 404
    owner_client = _client(S["owner"], S["a"])
    html = owner_client.get("/whatsapp/").get_data(as_text=True)
    assert "عميل زميل" in html
    html = owner_client.get(
        "/whatsapp/?tag=مهم").get_data(as_text=True)
    assert "ليد الصندوق" in html and "عميل زميل" not in html
    html = owner_client.get(
        "/whatsapp/?q=966555000999").get_data(as_text=True)
    assert "عميل زميل" in html and "ليد الصندوق" not in html
    html = owner_client.get(
        "/whatsapp/?unread=1").get_data(as_text=True)
    assert "ليد الصندوق" in html
    detail = owner_client.get(f"/whatsapp/{S['conv_rep']}")
    assert detail.status_code == 200
    assert "العدّاد" in detail.get_data(as_text=True)
    return "rep assigned-only; owner all; tag/search/unread filters"


@check("3. templates: buttons/variables/submit/sync/send/pack")
def _():
    from app.models import WhatsAppTemplate
    from app.services.whatsapp_foundation import WhatsAppError
    from app.services.whatsapp_inbox import (
        create_template, install_arabic_pack, send_template,
        sync_templates)
    tpl = create_template(
        S["a"], _integration(), "invoice_ready",
        "أهلًا {{1}}، فاتورتك {{2}} جاهزة.",
        buttons=[{"type": "quick_reply", "text": "أرسل PDF"},
                 {"type": "url", "text": "عرض الفاتورة",
                  "url": "https://example.com/inv"},
                 {"type": "phone", "text": "اتصل بنا",
                  "phone": "+966500000000"}],
        variable_labels=["اسم العميل", "رقم الفاتورة"],
        actor_id=S["owner"], opener=fake_opener)
    assert tpl.status == "PENDING" and tpl.meta_id == "tpl-meta-1"
    kinds = [b["type"] for b in tpl.buttons()]
    assert kinds == ["QUICK_REPLY", "URL", "PHONE_NUMBER"], kinds
    assert [v["label_ar"] for v in tpl.variables()] == \
        ["اسم العميل", "رقم الفاتورة"]
    try:
        create_template(S["a"], _integration(), "Bad Name!",
                        "نص", opener=fake_opener)
        raise AssertionError("bad template name accepted")
    except WhatsAppError:
        pass
    assert sync_templates(_integration(), opener=fake_opener) == 1
    synced = WhatsAppTemplate.query.filter_by(
        company_id=S["a"], name="synced_tpl").first()
    assert synced.status == "APPROVED"
    assert len(synced.variables()) == 2
    # Approved template goes outside the 24h window.
    msg = send_template(_conv(S["conv_old"]), _integration(),
                        synced, params=["عميل الصندوق", "INV-1"],
                        actor_id=S["rep"], opener=fake_opener)
    assert msg.status == "sent" and "INV-1" in msg.body
    assert json.loads(msg.template_params_json) == \
        ["عميل الصندوق", "INV-1"]
    # Pending template cannot be sent.
    try:
        send_template(_conv(S["conv_old"]), _integration(), tpl,
                      params=["س", "1"], actor_id=S["rep"],
                      opener=fake_opener)
        raise AssertionError("pending template was sent")
    except WhatsAppError as exc:
        assert "معتمد" in str(exc)
    pack = install_arabic_pack(S["a"], _integration(),
                               actor_id=S["owner"],
                               opener=fake_opener)
    assert len(pack) == 5
    assert all(t.status == "PENDING" and t.buttons()
               for t in pack)
    assert {t.name for t in pack} == {
        "marsoud_welcome", "marsoud_followup", "marsoud_invoice",
        "marsoud_appointment", "marsoud_thanks"}
    S["synced_tpl"] = synced.id
    return "create/submit/sync/send outside window + 5-pack buttons"


@check("4. private media: signed expiring link + permission")
def _():
    from app import db
    from app.models import WhatsAppMessage
    from app.services.whatsapp_inbox import (
        download_inbound_media, make_media_token, media_abs_path,
        send_media)
    msg = send_media(_conv(S["conv_rep"]), _integration(),
                     b"\xff\xd8\xff fake-jpeg", "photo.jpg",
                     "image/jpeg", caption="صورة المنتج",
                     actor_id=S["rep"], opener=fake_opener)
    assert msg.status == "sent" and msg.media_path
    assert msg.media_id == "media-mock-1"
    assert media_abs_path("../../etc/passwd") is None
    owner = _client(S["owner"], S["a"])
    url = f"/whatsapp/{S['conv_rep']}/media/{msg.id}"
    assert owner.get(url).status_code == 403  # no signed token
    token = make_media_token(msg.id)
    r = owner.get(f"{url}?t={token}")
    assert r.status_code == 200 and b"fake-jpeg" in r.data
    # Another company's owner with the same token: 404.
    assert _client(S["bowner"], S["b"]).get(
        f"{url}?t={token}").status_code == 404
    # Inbound attachment download from Meta (mocked two-step).
    inbound = WhatsAppMessage(
        company_id=S["a"], conversation_id=S["conv_rep"],
        integration_id=S["ia"], direction="in", msg_type="image",
        media_id="meta-media-7", media_mime="image/jpeg",
        status="received", source="webhook")
    db.session.add(inbound)
    db.session.commit()

    def media_opener(method, url, payload, token):
        if url.endswith("meta-media-7"):
            return {"url": "https://meta.example/file",
                    "mime_type": "image/jpeg"}
        return {"_content": b"inbound-bytes",
                "mime_type": "image/jpeg"}

    download_inbound_media(inbound, _integration(),
                           opener=media_opener)
    assert inbound.media_path and inbound.media_size == 13
    return "upload + signed link + cross-company denied + inbound"


@check("5. assignment / SLA escalation / typing soft-lock")
def _():
    from app import db
    from app.models import WhatsAppConversation
    from app.services.whatsapp_foundation import WhatsAppError
    from app.services.whatsapp_inbox import (
        assign_conversation, check_sla_escalations, send_text,
        set_typing)
    conv = _conv(S["conv_other"])
    try:
        assign_conversation(conv, S["bowner"], actor_id=S["owner"])
        raise AssertionError("cross-company assignee accepted")
    except WhatsAppError:
        pass
    assign_conversation(conv, S["rep"], actor_id=S["owner"])
    assert _conv(S["conv_other"]).assigned_to_id == S["rep"]
    assign_conversation(conv, S["rep2"], actor_id=S["owner"])
    # SLA: due in the past, no first response → escalate once.
    sla_conv = WhatsAppConversation(
        company_id=S["a"], integration_id=S["ia"],
        wa_id="966555000777", assigned_to_id=S["rep"],
        first_inbound_at=datetime.utcnow() - timedelta(hours=3),
        last_inbound_at=datetime.utcnow(),
        sla_due_at=datetime.utcnow() - timedelta(hours=2))
    db.session.add(sla_conv)
    db.session.commit()
    assert check_sla_escalations()["escalated"] >= 1
    db.session.refresh(sla_conv)
    assert sla_conv.sla_escalated_at is not None
    first = sla_conv.sla_escalated_at
    check_sla_escalations()
    db.session.refresh(sla_conv)
    assert sla_conv.sla_escalated_at == first
    # Typing lock: rep holds it, rep2's send is refused, force ok.
    conv = _conv(S["conv_rep"])
    assert set_typing(conv, S["rep"]) is None
    assert set_typing(conv, S["rep2"]) == S["rep"]
    try:
        send_text(conv, _integration(), "رد متصادم",
                  actor_id=S["rep2"], opener=fake_opener)
        raise AssertionError("collision send not refused")
    except WhatsAppError as exc:
        assert "بيرد" in str(exc)
    msg = send_text(conv, _integration(), "رد مؤكد رغم التصادم",
                    actor_id=S["rep2"], opener=fake_opener,
                    force=True)
    assert msg.status == "sent"
    from app.services.whatsapp_inbox import release_typing
    release_typing(conv, S["rep"])
    return "assign validated; SLA once; soft-lock + force"


@check("6. welcome departments + out-of-hours")
def _():
    import json as _json
    from app import db
    from app.models import Company, WhatsAppConversation
    from app.services.whatsapp_inbox import (
        handle_inbound_automation)
    cfg = _integration()
    cfg.welcome_enabled = True
    cfg.welcome_text = "أهلًا بيك 👋 اختر القسم:"
    cfg.departments_json = _json.dumps(
        [{"id": "sales", "title": "المبيعات",
          "assignee_id": S["rep"]},
         {"id": "support", "title": "الدعم"}],
        ensure_ascii=False)
    cfg.ooo_enabled = False
    db.session.commit()
    conv = WhatsAppConversation(
        company_id=S["a"], integration_id=S["ia"],
        wa_id="966555000555",
        last_inbound_at=datetime.utcnow())
    db.session.add(conv)
    db.session.commit()
    company = Company.query.get(S["a"])
    before = len(CALLS)
    msg = handle_inbound_automation(conv, cfg, company,
                                    opener=fake_opener)
    assert msg is not None and msg.msg_type == "interactive"
    payload = CALLS[-1][2]
    rows = payload["interactive"]["action"]["sections"][0]["rows"]
    assert [r["title"] for r in rows] == ["المبيعات", "الدعم"]
    assert len(CALLS) == before + 1
    # Department pick routes + assigns + acknowledges.
    ack = handle_inbound_automation(
        conv, cfg, company, button_id="dept:sales",
        opener=fake_opener)
    db.session.refresh(conv)
    assert conv.department == "المبيعات"
    assert conv.assigned_to_id == S["rep"]
    assert ack is not None and "المبيعات" in ack.body
    # Out-of-hours: 20:00 UTC = 23:00 Riyadh, outside 09–18.
    cfg.welcome_enabled = False
    cfg.ooo_enabled = True
    cfg.ooo_text = "خارج ساعات العمل، هنرد الصبح 🌙"
    cfg.work_start, cfg.work_end = "09:00", "18:00"
    db.session.commit()
    conv2 = WhatsAppConversation(
        company_id=S["a"], integration_id=S["ia"],
        wa_id="966555000556",
        last_inbound_at=datetime(2026, 12, 17, 20, 0))
    db.session.add(conv2)
    db.session.commit()
    msg = handle_inbound_automation(
        conv2, cfg, company, opener=fake_opener,
        now=datetime(2026, 12, 17, 20, 0))
    assert msg is not None and "خارج ساعات" in msg.body
    again = handle_inbound_automation(
        conv2, cfg, company, opener=fake_opener,
        now=datetime(2026, 12, 17, 21, 0))
    assert again is None  # once per day
    cfg.ooo_enabled = False
    db.session.commit()
    return "welcome menu → dept routing; OOO once/day"


@check("7. test mode only to company test number")
def _():
    from app import db
    from app.services.whatsapp_foundation import WhatsAppError
    from app.services.whatsapp_inbox import (
        send_test_message, send_text)
    cfg = _integration()
    cfg.test_mode = True
    cfg.test_phone = "+966 500 000 123"
    db.session.commit()
    try:
        send_text(_conv(S["conv_rep"]), cfg, "لعميل حقيقي",
                  actor_id=S["owner"], opener=fake_opener)
        raise AssertionError("test mode allowed customer send")
    except WhatsAppError as exc:
        assert "وضع التجربة" in str(exc)
    # Test conversation needs a window for a text test.
    from app.services.whatsapp_inbox import start_conversation
    conv = start_conversation(S["a"], cfg, "966500000123",
                              actor_id=S["owner"])
    conv.last_inbound_at = datetime.utcnow()
    db.session.commit()
    msg = send_test_message(cfg, actor_id=S["owner"],
                            opener=fake_opener)
    assert msg.status == "sent"
    assert CALLS[-1][2]["to"] == "966500000123"
    cfg.test_mode = False
    db.session.commit()
    return "customer refused in test mode; test → company number"


@check("8. queue retry/dead-letter + webhook replay")
def _():
    import json as _json
    from app import db
    from app.models import (WhatsAppMessage, WhatsAppSendQueue,
                            WhatsAppWebhookEvent)
    from app.services.whatsapp_inbox import (
        process_queue_item, replay_webhook_event,
        retry_dead_letter, send_text)
    msg = send_text(_conv(S["conv_rep"]), _integration(),
                    "رسالة ستفشل ثم تنجح", actor_id=S["rep"],
                    opener=fake_opener, immediate=False)
    queue = WhatsAppSendQueue.query.filter_by(
        message_id=msg.id).first()
    assert queue.status == "queued"
    for _ in range(5):
        result = process_queue_item(queue, opener=failing_opener)
        queue.next_attempt_at = datetime.utcnow()
        db.session.commit()
    assert result == "dead" and queue.attempts == 5
    assert queue.error_code == "131000"
    db.session.refresh(msg)
    assert msg.status == "failed"
    assert retry_dead_letter(queue.id, S["a"],
                             opener=fake_opener) == "sent"
    db.session.refresh(msg)
    assert msg.status == "sent" and msg.wamid
    # Webhook replay is idempotent on wamid.
    payload = {"object": "whatsapp_business_account", "entry": [{
        "id": "waba", "changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": "333000333"},
            "contacts": [{"wa_id": "966555000888",
                          "profile": {"name": "إعادة تشغيل"}}],
            "messages": [{"from": "966555000888",
                          "id": "wamid.replay1",
                          "timestamp": "1766000000",
                          "type": "text",
                          "text": {"body": "مرحبا"}}]}}]}]}
    event = WhatsAppWebhookEvent(
        company_id=S["a"], integration_id=S["ia"],
        event_type="whatsapp", status="failed",
        payload=_json.dumps(payload))
    db.session.add(event)
    db.session.commit()
    replay_webhook_event(event.id, S["a"])
    replay_webhook_event(event.id, S["a"])
    assert WhatsAppMessage.query.filter_by(
        company_id=S["a"], wamid="wamid.replay1").count() == 1
    return "retry→dead→manual retry sent; replay idempotent"


@check("9. tenant isolation + superadmin + registry/nav")
def _():
    from app.models import WhatsAppTemplate
    from app.services.feature_registry import _FEATURES
    # Company B cannot open A's conversation or use A's template.
    assert _client(S["bowner"], S["b"]).get(
        f"/whatsapp/{S['conv_rep']}").status_code == 404
    from app.services.whatsapp_foundation import WhatsAppError
    from app.services.whatsapp_inbox import send_template
    tpl = WhatsAppTemplate.query.get(S["synced_tpl"])
    try:
        send_template(_conv(S["conv_b"]),
                      _integration(S["ib"]), tpl,
                      params=["س", "1"], actor_id=S["bowner"],
                      opener=fake_opener)
        raise AssertionError("cross-company template sent")
    except WhatsAppError:
        pass
    # Start-from-lead route links the conversation.
    r = _client(S["owner"], S["a"]).post(
        f"/whatsapp/start/lead/{S['lead']}")
    assert r.status_code == 302
    assert f"/whatsapp/{S['conv_rep']}" in r.headers["Location"]
    # Superadmin sees templates + failures across companies.
    html = _client(S["admin"]).get(
        "/admin/whatsapp").get_data(as_text=True)
    assert "القوالب وطابور الإرسال" in html
    assert any(f.code == "whatsapp_inbox" for f in _FEATURES)
    base = (ROOT / "app/templates/base.html").read_text(
        encoding="utf-8")
    crm_section = base.split("إدارة علاقات العملاء")[1] \
        .split("إدارة العمل")[0]
    import re as _re
    links = _re.findall(r"\('[a-z_]+\.[a-z_]+',", crm_section)
    assert len(links) <= 6, links
    assert "whatsapp_inbox.index" in crm_section
    return "isolation held; superadmin expanded; nav section ≤6"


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
