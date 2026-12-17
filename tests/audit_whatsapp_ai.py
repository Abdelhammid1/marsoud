#!/usr/bin/env python3
"""MARSOUD-WHATSAPP-AI-01 (Abdelhamid 2026-12-17) — batch 4:
smart reply. Mocked Graph API + mocked AI model only; nothing
is ever sent for real and no real AI call happens.

Checks:
  1. Draft mode: nothing sends before human approval; approve
     (edited) sends source="ai"; reject never sends. Webhook
     inbound creates the draft (hook), replay never duplicates.
  2. Auto mode sends inside the 24h window only; outside it the
     reply stays a draft for a human.
  3. Manual staff reply = handoff; instant pause prevents AI;
     resume re-enables.
  4. Token-quota exhaustion stops the AI + notifies managers.
  5. Handoff boundaries: company keyword / final price /
     complaint / ask-for-human; angry sentiment escalates to a
     manager. No AI call is made for boundary messages.
  6. Tenant isolation: instructions + knowledge of company A
     never appear in company B's AI context (and vice versa).
  7. Language + intent: English customer answered in English,
     intent updates lead stage + next step; on-demand
     translation for staff.
  8. Media: voice note hands off (no speech provider yet —
     documented hook); image understood via the AI runner.
  9. Switches (company/number/platform), work hours, caps,
     settings UI, superadmin usage/tokens + kill switch,
     registry, nav ≤6.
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
CALLS = []
AI_CALLS = []
# Monday 2026-12-21 10:00 Asia/Riyadh = 07:00 UTC (work hours).
NOW = datetime(2026, 12, 21, 7, 0)
QUOTA_FAIL = {"on": False}


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def fake_opener(method, url, payload, token):
    CALLS.append((method, url, payload))
    if url.endswith("/media"):
        return {"id": "media-mock-ai"}
    if url.endswith("/messages"):
        return {"messages": [{"id": f"wamid.ai{len(CALLS)}"}]}
    return {}


def fake_runner(*, messages, company_id, user_id, context):
    AI_CALLS.append({"messages": messages, "company_id": company_id,
                     "context": context})
    if QUOTA_FAIL["on"]:
        from app.services.quotas import QuotaBlockedError
        raise QuotaBlockedError("quota exhausted (mock)")
    last = messages[-1]["content"] if messages else ""
    usage = {"provider": "mock", "model": "mock-model",
             "input_tokens": 10, "output_tokens": 5}
    if isinstance(last, list):  # image understanding
        return "العميل أرسل صورة منتج ويسأل عن توفره.", usage
    if "ترجم النص" in last:
        return "مرحبًا، أحتاج مساعدة في طلبي.", usage
    low = last.lower()
    if "ready to buy" in low or "sign up" in low:
        payload = {"reply": "Great, let's get you started today.",
                   "language": "en", "intent": "ready_to_buy",
                   "sentiment": "positive",
                   "next_step": "تواصل فورًا لإتمام البدء.",
                   "handoff": False, "handoff_reason": ""}
    elif any(w in low for w in ("hello", "price", "how much")):
        payload = {"reply": "Hello! Happy to help with the details.",
                   "language": "en", "intent": "price_question",
                   "sentiment": "neutral",
                   "next_step": "أرسل العرض المناسب.",
                   "handoff": False, "handoff_reason": ""}
    else:
        payload = {"reply": "أهلًا بيك، أقدر أساعدك في طلبك.",
                   "language": "ar", "intent": "interest",
                   "sentiment": "neutral",
                   "next_step": "رد على استفساره واعرض الخطوة التالية.",
                   "handoff": False, "handoff_reason": ""}
    return json.dumps(payload, ensure_ascii=False), usage


def _setup():
    from app import db
    from app.models import (Company, Lead, Plan, User,
                            WhatsAppAiKnowledge, WhatsAppConversation,
                            WhatsAppIntegration, user_companies)
    from app.services import whatsapp_ai as ai
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    ai.AI_RUNNER = fake_runner
    ai.GRAPH_OPENER = fake_opener
    for name in ("__WA4_A__", "__WA4_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("wa4-%@x.test")
    plan = Plan.query.filter_by(code="__wa4__").first()
    if not plan:
        plan = Plan(code="__wa4__", name="P", name_ar="P",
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
                    whatsapp_ai_enabled=True)
        db.session.add(c)
        db.session.flush()
        return c

    a = _company("__WA4_A__", "wa4a")
    b = _company("__WA4_B__", "wa4b")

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

    owner = _user("wa4-owner@x.test", a.id, "owner")
    rep = _user("wa4-rep@x.test", a.id, "sales_rep")
    bowner = _user("wa4-bowner@x.test", b.id, "owner")
    admin = _user("wa4-admin@x.test", superadmin=True)

    def _integration(company_id, phone_id, marker, assignee):
        cfg = WhatsAppIntegration(
            company_id=company_id, label="مبيعات", is_default=True,
            is_cloud_enabled=True, phone_number_id=phone_id,
            waba_id=f"waba-{phone_id}", auto_create_lead=True,
            max_per_minute=600, work_start="09:00",
            work_end="18:00", default_assignee_id=assignee,
            ai_enabled=True, ai_mode="draft",
            ai_instructions=f"تعليمات سرية للشركة {marker}",
            ai_tone="ودودة ومختصرة",
            ai_handoff_keywords="استرداد, عقد خاص")
        cfg.set_access_token("mock-token")
        cfg.set_app_secret("mock-secret")
        cfg.ensure_webhook_identity()
        db.session.add(cfg)
        db.session.flush()
        return cfg

    ia = _integration(a.id, "555000555", "ألفا-أ", rep.id)
    ib = _integration(b.id, "666000666", "بيتا-ب", bowner.id)
    db.session.add_all([
        WhatsAppAiKnowledge(
            company_id=a.id, title="خدمات ألفا",
            body="معرفة سرية ألفا-أ: الباقة الأساسية 349 ريال.",
            created_by_id=owner.id),
        WhatsAppAiKnowledge(
            company_id=b.id, title="خدمات بيتا",
            body="معرفة سرية بيتا-ب: الباقة الأساسية 999 ريال.",
            created_by_id=bowner.id),
        # Other source system: must never reach the marsoud number.
        WhatsAppAiKnowledge(
            company_id=a.id, title="نظام خارجي",
            body="معرفة نظام خارجي لا تظهر هنا.",
            source_system="external-x", created_by_id=owner.id),
    ])
    lead = Lead(company_id=a.id, client_name="ليد الذكاء",
                phone="0555000111", service_needed="خدمة",
                source="WHATSAPP", assigned_to_id=rep.id)
    db.session.add(lead)
    db.session.flush()
    conv = WhatsAppConversation(
        company_id=a.id, integration_id=ia.id,
        wa_id="966555000111", lead_id=lead.id,
        assigned_to_id=rep.id, last_inbound_at=NOW,
        last_message_at=NOW, profile_name="ليد الذكاء")
    conv_b = WhatsAppConversation(
        company_id=b.id, integration_id=ib.id,
        wa_id="966555000999", assigned_to_id=bowner.id,
        last_inbound_at=NOW, last_message_at=NOW)
    db.session.add_all([conv, conv_b])
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, rep=rep.id,
             bowner=bowner.id, admin=admin.id, ia=ia.id, ib=ib.id,
             lead=lead.id, conv=conv.id, conv_b=conv_b.id)


def _teardown():
    from app.services import whatsapp_ai as ai
    ai.AI_RUNNER = None
    ai.GRAPH_OPENER = None
    from tests._teardown import teardown_company, teardown_users
    for key in ("a", "b"):
        if S.get(key):
            teardown_company(S[key])
    teardown_users("wa4-%@x.test")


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
    return db_get(model, row_id)


def db_get(model, row_id):
    from app import db
    return db.session.get(model, row_id)


_seq = [0]


def _inbound(conv_id, body, msg_type="text", when=None, **kw):
    """Store an inbound message + run the AI hook directly."""
    from app import db
    from app.models import (Company, WhatsAppConversation,
                            WhatsAppIntegration, WhatsAppMessage)
    from app.services import whatsapp_ai as ai
    _seq[0] += 1
    conv = _get(WhatsAppConversation, conv_id)
    conv.last_inbound_at = when or NOW
    msg = WhatsAppMessage(
        company_id=conv.company_id, conversation_id=conv.id,
        integration_id=conv.integration_id, direction="in",
        wamid=f"wamid.in{_seq[0]}", msg_type=msg_type, body=body,
        status="received", source="webhook", **kw)
    db.session.add(msg)
    db.session.commit()
    integration = _get(WhatsAppIntegration, conv.integration_id)
    company = _get(Company, conv.company_id)
    draft = ai.on_inbound(conv, integration, company, msg,
                          opener=fake_opener, runner=fake_runner,
                          now=when or NOW)
    return msg, draft


def _sent_payloads():
    return [p for (_m, u, p) in CALLS if u.endswith("/messages")]


@check("1. draft not sent before approval; approve/reject; webhook hook")
def _():
    from app.models import (WhatsAppAiDraft, WhatsAppIntegration,
                            WhatsAppMessage)
    from app.services.whatsapp_foundation import process_payload
    integration = _get(WhatsAppIntegration, S["ia"])
    before = len(_sent_payloads())
    payload = {"entry": [{"changes": [{"field": "messages",
                "value": {
                    "metadata": {"phone_number_id": "555000555"},
                    "contacts": [{"wa_id": "966555000111",
                                  "profile": {"name": "ليد"}}],
                    "messages": [{
                        "from": "966555000111", "id": "wamid.hook1",
                        "timestamp": str(int(NOW.timestamp())),
                        "type": "text",
                        "text": {"body": "مرحبًا، عايز أعرف تفاصيل الخدمة"}}]}}]}]}
    process_payload(integration, payload)
    draft = WhatsAppAiDraft.query.filter_by(
        company_id=S["a"], status="draft").order_by(
        WhatsAppAiDraft.id.desc()).first()
    assert draft is not None and draft.body, "webhook must draft"
    assert len(_sent_payloads()) == before, \
        "draft must NOT send before approval"
    # Replay: no second draft for the same inbound message.
    process_payload(integration, payload)
    assert WhatsAppAiDraft.query.filter_by(
        company_id=S["a"],
        inbound_message_id=draft.inbound_message_id).count() == 1
    # Approve edited via route → sends, tagged ai.
    client = _client(S["rep"], S["a"])
    r = client.post(
        f"/whatsapp/{S['conv']}/ai/drafts/{draft.id}/approve",
        data={"body": "أهلًا بيك، دي التفاصيل بعد تعديلي."},
        headers={"X-Requested-With": "fetch"})
    assert r.status_code == 200, r.get_data(as_text=True)
    draft = _get(WhatsAppAiDraft, draft.id)
    assert draft.status == "sent" and draft.sent_message_id
    sent = _get(WhatsAppMessage, draft.sent_message_id)
    assert sent.source == "ai" and "بعد تعديلي" in sent.body
    assert len(_sent_payloads()) == before + 1
    # Reject path never sends.
    _msg, draft2 = _inbound(S["conv"], "تمام، وماذا عن المواعيد؟")
    assert draft2.status == "draft"
    r = client.post(
        f"/whatsapp/{S['conv']}/ai/drafts/{draft2.id}/reject",
        headers={"X-Requested-With": "fetch"})
    assert r.status_code == 200
    assert _get(WhatsAppAiDraft, draft2.id).status == "rejected"
    assert len(_sent_payloads()) == before + 1
    return "draft held, edited approval sent as ai, reject held"


@check("2. auto sends inside 24h window only")
def _():
    from app import db
    from app.models import WhatsAppConversation, WhatsAppIntegration
    integration = _get(WhatsAppIntegration, S["ia"])
    integration.ai_mode = "auto"
    db.session.commit()
    before = len(_sent_payloads())
    _msg, draft = _inbound(S["conv"], "أهلًا، هل الخدمة متاحة؟")
    assert draft.status == "sent", draft.status
    assert len(_sent_payloads()) == before + 1
    # Outside the window: stays a draft, nothing auto-sends.
    conv = _get(WhatsAppConversation, S["conv"])
    conv.last_inbound_at = NOW - timedelta(hours=25)
    db.session.commit()
    _msg, draft2 = _inbound(S["conv"], "لسه مهتم بالخدمة",
                            when=NOW)
    # _inbound refreshes last_inbound_at; force the closed window
    # by re-running against an old inbound instead:
    from app.models import Company, WhatsAppMessage
    from app.services import whatsapp_ai as ai
    conv.last_inbound_at = NOW - timedelta(hours=25)
    old = WhatsAppMessage(
        company_id=S["a"], conversation_id=conv.id,
        integration_id=S["ia"], direction="in",
        wamid="wamid.old-window", msg_type="text",
        body="رسالة قديمة خارج المهلة", status="received",
        source="webhook")
    db.session.add(old)
    db.session.commit()
    before = len(_sent_payloads())
    draft3 = ai.on_inbound(conv, integration,
                           _get(Company, S["a"]), old,
                           opener=fake_opener, runner=fake_runner,
                           now=NOW)
    assert draft3.status == "draft", draft3.status
    assert "24" in (draft3.handoff_reason or "")
    assert len(_sent_payloads()) == before, \
        "auto must not send outside the 24h window"
    conv.last_inbound_at = NOW
    integration.ai_mode = "draft"
    db.session.commit()
    return "auto inside window sent; outside kept as draft"


@check("3. manual reply handoff + instant pause/resume prevent AI")
def _():
    from app import db
    from app.models import (WhatsAppConversation,
                            WhatsAppIntegration)
    from app.services import whatsapp_inbox as inbox
    conv = _get(WhatsAppConversation, S["conv"])
    integration = _get(WhatsAppIntegration, S["ia"])
    inbox.send_text(conv, integration, "أنا الموظف، أكمل معاك بنفسي",
                    actor_id=S["rep"], opener=fake_opener)
    conv = _get(WhatsAppConversation, S["conv"])
    assert conv.ai_state == "handoff", conv.ai_state
    ai_before = len(AI_CALLS)
    _msg, draft = _inbound(S["conv"], "تمام، شكرًا لك")
    assert draft is None and len(AI_CALLS) == ai_before, \
        "handoff must prevent any AI reply"
    # Resume via route, then instant pause via route.
    client = _client(S["rep"], S["a"])
    r = client.post(f"/whatsapp/{S['conv']}/ai/toggle",
                    headers={"X-Requested-With": "fetch"})
    assert r.get_json()["ai_state"] == "on"
    _msg, draft = _inbound(S["conv"], "عايز أكمل الاستفسار")
    assert draft is not None and draft.status == "draft"
    r = client.post(f"/whatsapp/{S['conv']}/ai/toggle",
                    headers={"X-Requested-With": "fetch"})
    assert r.get_json()["ai_state"] == "paused"
    assert _get(type(draft), draft.id).status == "cancelled", \
        "pause cancels pending drafts"
    ai_before = len(AI_CALLS)
    _msg, draft = _inbound(S["conv"], "هل من رد؟")
    assert draft is None and len(AI_CALLS) == ai_before
    client.post(f"/whatsapp/{S['conv']}/ai/toggle",
                headers={"X-Requested-With": "fetch"})
    assert _get(WhatsAppConversation, S["conv"]).ai_state == "on"
    return "manual=handoff, pause blocks+cancel, resume works"


@check("4. quota exhaustion stops AI + notifies")
def _():
    from app.models import Notification, WhatsAppConversation
    QUOTA_FAIL["on"] = True
    try:
        _msg, draft = _inbound(S["conv"], "سؤال جديد عن الخدمة")
    finally:
        QUOTA_FAIL["on"] = False
    assert draft.status == "quota_blocked", draft.status
    conv = _get(WhatsAppConversation, S["conv"])
    assert conv.ai_state == "paused"
    notes = Notification.query.filter_by(
        company_id=S["a"], kind="WHATSAPP_AI").all()
    assert any("حصة التوكنات" in (n.title or "") for n in notes), \
        [n.title for n in notes]
    # Resume for the following checks.
    from app.services import whatsapp_ai as ai
    ai.resume_conversation(conv, actor_id=S["rep"])
    return "quota stop recorded, conversation paused, notified"


@check("5. handoff keyword/price/complaint/human + angry escalation")
def _():
    from app.models import Notification, WhatsAppConversation
    from app.services import whatsapp_ai as ai
    cases = [
        ("عايز استرداد للمبلغ", "كلمة تحويل"),
        ("اديني السعر النهائي وخصم", "سعرًا نهائيًا"),
        ("عندي شكوى من الخدمة", "يشتكي"),
        ("عايز أكلم موظف بشري", "طلب التحدث مع موظف"),
    ]
    for text, marker in cases:
        conv = _get(WhatsAppConversation, S["conv"])
        if conv.ai_state != "on":
            ai.resume_conversation(conv, actor_id=S["rep"])
        ai_before = len(AI_CALLS)
        _msg, draft = _inbound(S["conv"], text)
        assert draft.status == "handoff", (text, draft.status)
        assert marker in (draft.handoff_reason or ""), \
            (text, draft.handoff_reason)
        assert len(AI_CALLS) == ai_before, \
            "boundary messages must not call the AI"
        assert _get(WhatsAppConversation,
                    S["conv"]).ai_state == "handoff"
    # Angry sentiment escalates to managers (owner notified).
    conv = _get(WhatsAppConversation, S["conv"])
    ai.resume_conversation(conv, actor_id=S["rep"])
    _msg, draft = _inbound(
        S["conv"], "أنا غاضب جدًا، هذا نصب واحتيال!!!")
    assert draft.status == "handoff" and draft.sentiment == "angry"
    owner_notes = Notification.query.filter_by(
        company_id=S["a"], user_id=S["owner"],
        kind="WHATSAPP_AI").all()
    assert any("غاضب" in (n.title or "") for n in owner_notes), \
        [n.title for n in owner_notes]
    ai.resume_conversation(
        _get(WhatsAppConversation, S["conv"]), actor_id=S["rep"])
    return "boundaries hand off w/o AI call; angry escalates"


@check("6. tenant isolation of instructions + knowledge")
def _():
    _msg, draft_a = _inbound(S["conv"], "ما هي الباقة الأساسية؟")
    assert draft_a.status == "draft"
    ctx_a = AI_CALLS[-1]["context"]
    assert "ألفا-أ" in ctx_a and "بيتا-ب" not in ctx_a
    assert "نظام خارجي لا تظهر" not in ctx_a, \
        "other source_system knowledge must not leak in"
    _msg, draft_b = _inbound(S["conv_b"], "ما هي الباقة الأساسية؟")
    assert draft_b.status == "draft"
    ctx_b = AI_CALLS[-1]["context"]
    assert "بيتا-ب" in ctx_b and "ألفا-أ" not in ctx_b
    # B cannot approve A's draft.
    r = _client(S["bowner"], S["b"]).post(
        f"/whatsapp/{S['conv']}/ai/drafts/{draft_a.id}/approve",
        headers={"X-Requested-With": "fetch"})
    assert r.status_code == 404
    return "instructions/knowledge isolated per company+source"


@check("7. language/intent lead stage + on-demand translation")
def _():
    from app.models import Lead, WhatsAppConversation
    _msg, draft = _inbound(
        S["conv"], "Hello, I am ready to buy and sign up today")
    assert draft.language == "en" and draft.intent == "ready_to_buy"
    assert "Great" in draft.body
    conv = _get(WhatsAppConversation, S["conv"])
    assert conv.ai_language == "en" and conv.ai_next_step
    lead = _get(Lead, S["lead"])
    assert lead.status.value == "NEGOTIATION", lead.status
    # Staff translation on demand (mocked model).
    msg_en, _d = _inbound(S["conv"], "Hello, I need help with my order")
    r = _client(S["rep"], S["a"]).post(
        f"/whatsapp/{S['conv']}/ai/translate/{msg_en.id}",
        data={"target": "ar"}, headers={"X-Requested-With": "fetch"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert "أحتاج مساعدة" in r.get_json()["translation"]
    return "English answered in English; stage+next step; translate"


@check("8. voice handoff hook + image understanding")
def _():
    from app import db
    from app.models import WhatsAppConversation
    from app.services import whatsapp_ai as ai
    from app.services.whatsapp_inbox import store_media
    conv = _get(WhatsAppConversation, S["conv"])
    if conv.ai_state != "on":
        ai.resume_conversation(conv, actor_id=S["rep"])
    _msg, draft = _inbound(S["conv"], None, msg_type="audio",
                           media_mime="audio/ogg")
    assert draft.status == "handoff"
    assert "صوتية" in (draft.handoff_reason or "")
    ai.resume_conversation(
        _get(WhatsAppConversation, S["conv"]), actor_id=S["rep"])
    rel, _kind = store_media(S["a"], b"\xff\xd8\xff fake-jpeg",
                             "photo.jpg", "image/jpeg")
    db.session.commit()
    msg, draft = _inbound(S["conv"], None, msg_type="image",
                          media_mime="image/jpeg", media_path=rel,
                          media_filename="photo.jpg")
    assert draft.status == "draft", draft.status
    from app.models import WhatsAppMessage
    assert _get(WhatsAppMessage, msg.id).ai_image_summary
    return "voice hands off; image summarized then drafted"


@check("9. switches, work hours, caps, settings UI, superadmin, nav")
def _():
    from app import db
    from app.models import (Company, WhatsAppConversation,
                            WhatsAppIntegration)
    from app.services import whatsapp_ai as ai
    company = _get(Company, S["a"])
    integration = _get(WhatsAppIntegration, S["ia"])
    conv = _get(WhatsAppConversation, S["conv"])
    if conv.ai_state != "on":
        ai.resume_conversation(conv, actor_id=S["rep"])
    # Work hours: Friday (rest day) → blocked, no AI call.
    ai_before = len(AI_CALLS)
    _msg, draft = _inbound(S["conv"], "سؤال في يوم العطلة",
                           when=datetime(2026, 12, 18, 7, 0))
    assert draft is None and len(AI_CALLS) == ai_before
    conv.last_inbound_at = NOW
    db.session.commit()
    # Per-conversation cap.
    integration.ai_max_per_conversation = \
        max(1, conv.ai_reply_count or 1)
    db.session.commit()
    _msg, draft = _inbound(S["conv"], "سؤال فوق الحد")
    assert draft is None
    integration.ai_max_per_conversation = 500
    # Company master switch.
    company.whatsapp_ai_enabled = False
    db.session.commit()
    _msg, draft = _inbound(S["conv"], "سؤال والشركة موقفة الذكاء")
    assert draft is None
    company.whatsapp_ai_enabled = True
    # Number switch.
    integration.ai_enabled = False
    db.session.commit()
    _msg, draft = _inbound(S["conv"], "سؤال والرقم موقف")
    assert draft is None
    integration.ai_enabled = True
    db.session.commit()
    # Settings UI: A sees own knowledge, not B's; save works.
    owner_client = _client(S["owner"], S["a"])
    html = owner_client.get("/whatsapp/ai").get_data(as_text=True)
    assert "الرد الذكي" in html and "خدمات ألفا" in html
    assert "خدمات بيتا" not in html
    assert "مسودة باعتماد" in html
    r = owner_client.post("/whatsapp/ai/settings", data={
        "integration_id": S["ia"], "company_ai_enabled": "1",
        "ai_enabled": "1", "ai_mode": "draft",
        "ai_instructions": "تعليمات محدثة من الواجهة",
        "ai_handoff_on_final_price": "1",
        "ai_handoff_on_complaint": "1", "ai_escalate_angry": "1",
        "ai_update_lead_stage": "1", "ai_respect_work_hours": "1",
        "ai_work_start": "09:00", "ai_work_end": "18:00",
        "ai_max_per_conversation": "500", "ai_max_per_day": "1000"})
    assert r.status_code == 302
    assert "محدثة" in _get(WhatsAppIntegration,
                           S["ia"]).ai_instructions
    # Knowledge add via route.
    r = owner_client.post("/whatsapp/ai/knowledge", data={
        "integration_id": S["ia"], "title": "معلومة واجهة",
        "body": "نص معلومة الواجهة", "scope": "company"})
    assert r.status_code == 302
    # Conversation detail shows AI panel + draft approve UI.
    html = _client(S["rep"], S["a"]).get(
        f"/whatsapp/{S['conv']}").get_data(as_text=True)
    assert "الرد الذكي" in html
    # Superadmin usage/tokens + platform kill switch.
    admin_client = _client(S["admin"])
    html = admin_client.get("/admin/whatsapp").get_data(as_text=True)
    assert "الرد الذكي (كل الشركات)" in html
    assert "توكنات مستهلكة" in html
    r = admin_client.post(f"/admin/whatsapp/{S['a']}/ai-toggle")
    assert r.status_code == 302
    assert _get(Company, S["a"]).\
        whatsapp_ai_superadmin_disabled is True
    _msg, draft = _inbound(S["conv"], "سؤال والمنصة موقفة الذكاء")
    assert draft is None, "platform switch must block AI"
    admin_client.post(f"/admin/whatsapp/{S['a']}/ai-toggle")
    assert _get(Company, S["a"]).\
        whatsapp_ai_superadmin_disabled is False
    # Registry + nav ≤6 (no new sidebar link).
    from app.services.feature_registry import _FEATURES, _MODULES
    assert any(f.code == "whatsapp_ai" for f in _FEATURES)
    assert any("whatsapp_ai" in m.blueprint_prefixes
               for m in _MODULES if m.code == "whatsapp")
    base = (ROOT / "app/templates/base.html").read_text(
        encoding="utf-8")
    crm_section = base.split("إدارة علاقات العملاء")[1] \
        .split("إدارة العمل")[0]
    import re as _re
    links = _re.findall(r"\('[a-z_]+\.[a-z_]+',", crm_section)
    assert len(links) <= 6, links
    return "switches/hours/caps/UI/superadmin/registry/nav ≤6"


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
