"""MARSOUD-WHATSAPP-EXTERNAL-01 (Abdelhamid 2026-12-17) — batch 5:
external systems + embeddable widget.

A company registers its own other system; that system then, with a
scoped API key (whatsapp:read / whatsapp:send / whatsapp:events,
hash-only, shown once, rotatable/revocable):

- starts conversations and sends text (24h window) / approved
  templates, routed to the number serving that system
  (integration.source_system == system.source_key, or a pinned
  number), with the thread tagged by source and the external
  customer id linked to the lead/customer/conversation;
- reads its own conversations (never another system's/company's);
- receives HMAC-SHA256-signed outbound webhooks for customer
  replies, button clicks and delivery statuses, with retry +
  ledger;
- mints a short-lived signed widget token (minutes, pinned to
  company + system + employee) so staff reply from inside the
  external system via an iframe, frame-ancestors restricted to the
  registered domains.

Company switch + platform kill switch stop keys/webhooks/widget;
the manual inbox keeps working. Graph + webhook delivery go
through injectable openers (mocked in tests — nothing real is sent
while building).
"""
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets as _secrets
import time
from datetime import datetime, timedelta

from app import db
from app.services.whatsapp_foundation import WhatsAppError, audit

log = logging.getLogger(__name__)

SCOPES = ("whatsapp:read", "whatsapp:send", "whatsapp:events")
EVENT_TYPES = ("message.received", "button.clicked",
               "message.status", "message.sent")
RETRY_BACKOFF_MINUTES = (1, 5, 15, 60, 240)
WIDGET_DEFAULT_MINUTES = 15
WIDGET_MAX_MINUTES = 60

# Injectable transports for tests (mocked — no real sends).
GRAPH_OPENER = None
WEBHOOK_OPENER = None


class ExternalError(WhatsAppError):
    def __init__(self, message, status=400, code="error"):
        super().__init__(message)
        self.status = status
        self.code = code


# ─── Switches ───────────────────────────────────────────────────
def external_blocked(company):
    """None, or a human reason keys/webhooks/widget must stop."""
    if company is None:
        return "الشركة غير موجودة."
    if getattr(company, "whatsapp_superadmin_disabled", False) or \
            getattr(company,
                    "whatsapp_external_superadmin_disabled", False):
        return ("تكامل الأنظمة الخارجية موقوف لشركتك من إدارة "
                "المنصة حاليًا.")
    if not getattr(company, "whatsapp_external_enabled", True):
        return ("تكامل الأنظمة الخارجية موقوف من إعدادات شركتك. "
                "شغّله من صفحة الأنظمة الخارجية أولًا.")
    return None


def _company(company_id):
    from app.models import Company
    return db.session.get(Company, company_id)


# ─── Systems ────────────────────────────────────────────────────
def slugify_source_key(raw):
    key = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower())
    return key.strip("-_")[:40]


def create_system(company_id, name, source_key=None,
                  integration_id=None, webhook_url=None,
                  allowed_origins=None, rate_limit_per_minute=60,
                  actor_id=None):
    """Returns (system, webhook_secret_once)."""
    from app.models import (WhatsAppExternalSystem,
                            WhatsAppIntegration)
    name = (name or "").strip()[:120]
    if not name:
        raise ExternalError("اكتب اسم النظام الخارجي أولًا.")
    key = slugify_source_key(source_key or name)
    if not key or key == "marsoud":
        raise ExternalError(
            "اكتب معرّف مصدر قصير بالإنجليزية (مثل shop أو crm) — "
            "هو الذي يربط النظام برقم الواتساب الذي يخدمه.")
    if WhatsAppExternalSystem.query.filter_by(
            company_id=company_id, source_key=key).first():
        raise ExternalError(
            "فيه نظام خارجي مسجل بمعرّف المصدر ده عندك بالفعل. "
            "اختر معرّفًا مختلفًا أو عدّل النظام القائم.")
    integration = None
    if integration_id:
        integration = WhatsAppIntegration.query.filter_by(
            id=integration_id, company_id=company_id).first()
        if integration is None:
            raise ExternalError("رقم الواتساب المختار لا يخص شركتك.")
    webhook_url = (webhook_url or "").strip()[:500] or None
    if webhook_url and not webhook_url.startswith("https://"):
        raise ExternalError(
            "رابط استقبال الأحداث لازم يبدأ بـ https:// حتى تصل "
            "الأحداث بأمان.")
    system = WhatsAppExternalSystem(
        company_id=company_id, name=name, source_key=key,
        integration_id=integration.id if integration else None,
        webhook_url=webhook_url,
        allowed_origins=(allowed_origins or "").strip() or None,
        rate_limit_per_minute=max(
            1, min(600, int(rate_limit_per_minute or 60))),
        created_by_id=actor_id)
    secret = "whsec_" + _secrets.token_urlsafe(32)
    system.set_webhook_secret(secret)
    db.session.add(system)
    db.session.commit()
    audit(company_id, "external_system_create", actor_id=actor_id,
          detail=f"{name} ({key})")
    db.session.commit()
    return system, secret


def rotate_webhook_secret(system, actor_id=None):
    secret = "whsec_" + _secrets.token_urlsafe(32)
    system.set_webhook_secret(secret)
    db.session.commit()
    audit(system.company_id, "external_webhook_secret_rotate",
          actor_id=actor_id, detail=system.source_key)
    db.session.commit()
    return secret


def integration_for_system(system):
    """Number routing: pinned number, else the number whose
    source_system matches, else the company default."""
    from app.models import WhatsAppIntegration
    if system.integration_id:
        row = WhatsAppIntegration.query.filter_by(
            id=system.integration_id,
            company_id=system.company_id).first()
        if row:
            return row
    row = (WhatsAppIntegration.query.filter_by(
        company_id=system.company_id,
        source_system=system.source_key)
        .order_by(WhatsAppIntegration.is_default.desc(),
                  WhatsAppIntegration.id).first())
    if row:
        return row
    return WhatsAppIntegration.default_for_company(system.company_id)


def system_for_conversation(conversation, integration=None):
    """The external system a thread belongs to: explicit stamp,
    else the number's source_system routing."""
    from app.models import WhatsAppExternalSystem
    if conversation.external_system_id:
        row = WhatsAppExternalSystem.query.filter_by(
            id=conversation.external_system_id,
            company_id=conversation.company_id).first()
        if row:
            return row
    source = getattr(integration, "source_system", None)
    if source and source != "marsoud":
        return WhatsAppExternalSystem.query.filter_by(
            company_id=conversation.company_id,
            source_key=source).first()
    return None


# ─── API keys (hash only, shown once) ───────────────────────────
def _hash_key(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_api_key(system, name, scopes, actor_id=None,
                   expires_at=None):
    """Returns (key_row, raw_key_once)."""
    from app.models import WhatsAppExternalApiKey
    clean = [s for s in (scopes or []) if s in SCOPES]
    if not clean:
        raise ExternalError(
            "اختر صلاحية واحدة على الأقل للمفتاح (قراءة أو إرسال "
            "أو استقبال أحداث).")
    raw = "wax_" + _secrets.token_urlsafe(32)
    row = WhatsAppExternalApiKey(
        company_id=system.company_id, system_id=system.id,
        name=(name or "مفتاح").strip()[:120] or "مفتاح",
        key_hash=_hash_key(raw), key_prefix=raw[:12],
        scopes=",".join(clean), expires_at=expires_at,
        created_by_id=actor_id)
    db.session.add(row)
    db.session.commit()
    audit(system.company_id, "external_key_create", actor_id=actor_id,
          detail=f"{system.source_key}:{row.key_prefix} "
                 f"{','.join(clean)}")
    db.session.commit()
    return row, raw


def rotate_api_key(key_row, actor_id=None):
    """New raw key with the same scopes; the old one dies now."""
    system = key_row.system
    row, raw = create_api_key(system, key_row.name,
                              sorted(key_row.scope_set),
                              actor_id=actor_id,
                              expires_at=key_row.expires_at)
    key_row.revoked_at = datetime.utcnow()
    db.session.commit()
    audit(system.company_id, "external_key_rotate", actor_id=actor_id,
          detail=f"{system.source_key}:{key_row.key_prefix}→"
                 f"{row.key_prefix}")
    db.session.commit()
    return row, raw


def revoke_api_key(key_row, actor_id=None):
    key_row.revoked_at = datetime.utcnow()
    db.session.commit()
    audit(key_row.company_id, "external_key_revoke",
          actor_id=actor_id,
          detail=f"{key_row.system.source_key}:{key_row.key_prefix}")
    db.session.commit()


def authenticate_key(raw):
    """(system, key) or raise ExternalError(401/403). Company always
    comes from the key — never from the request."""
    from app.models import WhatsAppExternalApiKey
    if not raw:
        raise ExternalError(
            "المفتاح مفقود. أرسله في ترويسة Authorization: "
            "Bearer <key>.", status=401, code="missing_key")
    row = WhatsAppExternalApiKey.query.filter_by(
        key_hash=_hash_key(raw.strip())).first()
    if row is None or not hmac.compare_digest(
            row.key_hash, _hash_key(raw.strip())):
        raise ExternalError("المفتاح غير صحيح.", status=401,
                            code="invalid_key")
    if row.revoked_at is not None:
        raise ExternalError(
            "المفتاح ده اتلغى. اطلب مفتاحًا جديدًا من إعدادات "
            "الأنظمة الخارجية في مرصود.", status=401,
            code="revoked_key")
    if row.expires_at and row.expires_at <= datetime.utcnow():
        raise ExternalError("المفتاح ده انتهت صلاحيته.",
                            status=401, code="expired_key")
    system = row.system
    if system is None or not system.is_enabled:
        raise ExternalError("النظام الخارجي ده موقوف حاليًا.",
                            status=403, code="system_disabled")
    blocked = external_blocked(_company(system.company_id))
    if blocked:
        raise ExternalError(blocked, status=403,
                            code="external_disabled")
    row.last_used_at = datetime.utcnow()
    db.session.commit()
    return system, row


def require_scope(key, scope):
    if scope not in key.scope_set:
        raise ExternalError(
            "المفتاح ده لا يملك صلاحية العملية دي "
            f"({scope}). أنشئ مفتاحًا بالصلاحية المطلوبة من "
            "إعدادات الأنظمة الخارجية.", status=403,
            code="missing_scope")


def log_api_call(system, key, action, status_code=200, detail=None):
    from app.models import WhatsAppExternalApiCall
    db.session.add(WhatsAppExternalApiCall(
        company_id=system.company_id if system else 0,
        system_id=system.id if system else None,
        key_id=key.id if key else None, action=action,
        status_code=status_code,
        detail=(detail or "")[:300] or None))
    db.session.commit()


def check_rate_limit(system, key):
    """DB-backed per-system minute cap (survives restarts/workers)."""
    from app.models import WhatsAppExternalApiCall
    since = datetime.utcnow() - timedelta(minutes=1)
    count = WhatsAppExternalApiCall.query.filter(
        WhatsAppExternalApiCall.system_id == system.id,
        WhatsAppExternalApiCall.created_at >= since).count()
    if count >= (system.rate_limit_per_minute or 60):
        raise ExternalError(
            "تجاوزت حد الطلبات المسموح في الدقيقة لنظامك. "
            "انتظر لحظة وحاول مجددًا.", status=429,
            code="rate_limited")


# ─── Identity linking + source tagging ──────────────────────────
def tag_conversation(conversation, system, external_customer_id=None):
    conversation.external_system_id = system.id
    if external_customer_id:
        conversation.external_customer_id = \
            str(external_customer_id)[:120]
    label = f"نظام خارجي: {system.name}"[:80]
    if conversation.source_label != label:
        conversation.source_label = label


def link_identity(system, external_customer_id, phone=None,
                  display_name=None, lead_id=None, customer_id=None,
                  actor_id=None):
    """Link the external customer id to lead/customer/conversation,
    creating the thread on the routed number when a phone is given.
    Explicit lead/customer ids must belong to the company."""
    from app.models import (Customer, Lead, WhatsAppExternalIdentity)
    from app.services.whatsapp_foundation import match_lead_customer
    from app.services.whatsapp_inbox import start_conversation
    from app.services.whatsapp_sync import normalize_wa_phone
    ext_id = str(external_customer_id or "").strip()[:120]
    if not ext_id:
        raise ExternalError("معرّف العميل في نظامك مطلوب.")
    identity = WhatsAppExternalIdentity.query.filter_by(
        system_id=system.id, external_customer_id=ext_id).first()
    if identity is None:
        identity = WhatsAppExternalIdentity(
            company_id=system.company_id, system_id=system.id,
            external_customer_id=ext_id)
        db.session.add(identity)
        db.session.flush()
    if display_name:
        identity.display_name = str(display_name)[:150]
    lead = customer = None
    if lead_id:
        lead = Lead.query.filter_by(
            id=lead_id, company_id=system.company_id).first()
        if lead is None:
            raise ExternalError("العميل المحتمل المحدد لا يخص شركتك.",
                                status=404, code="lead_not_found")
    if customer_id:
        customer = Customer.query.filter_by(
            id=customer_id, company_id=system.company_id).first()
        if customer is None:
            raise ExternalError("العميل المحدد لا يخص شركتك.",
                                status=404,
                                code="customer_not_found")
    integration = integration_for_system(system)
    wa_id = None
    if phone:
        if integration is None:
            raise ExternalError(
                "لا يوجد رقم واتساب مربوط بشركتك بعد. اربط رقمًا "
                "من إعدادات واتساب أولًا.", status=409,
                code="no_number")
        wa_id = normalize_wa_phone(
            phone, default_cc=integration.default_country_code)
        if len(wa_id) < 10:
            raise ExternalError(
                "رقم الهاتف غير مكتمل — أرسله بمفتاح الدولة.",
                code="bad_phone")
        identity.wa_id = wa_id
        if lead is None and customer is None:
            lead, customer = match_lead_customer(
                system.company_id, wa_id,
                integration.default_country_code)
    if lead is not None:
        identity.lead_id = lead.id
    if customer is not None:
        identity.customer_id = customer.id
    conversation = identity.conversation
    if conversation is None and wa_id:
        conversation = start_conversation(
            system.company_id, integration, wa_id, lead=lead,
            customer=customer, actor_id=actor_id)
        identity.conversation_id = conversation.id
    if conversation is not None:
        if lead is not None and not conversation.lead_id:
            conversation.lead_id = lead.id
        if customer is not None and not conversation.customer_id:
            conversation.customer_id = customer.id
        tag_conversation(conversation, system, ext_id)
    db.session.commit()
    audit(system.company_id, "external_identity_link",
          actor_id=actor_id,
          detail=f"{system.source_key}:{ext_id}")
    db.session.commit()
    return identity


def _own_conversation(system, conversation_id):
    from app.models import WhatsAppConversation
    conv = WhatsAppConversation.query.filter_by(
        id=conversation_id, company_id=system.company_id).first()
    if conv is None or (conv.external_system_id not in (None,
                                                        system.id)):
        raise ExternalError("المحادثة غير موجودة.", status=404,
                            code="conversation_not_found")
    if conv.external_system_id is None:
        # A thread on this system's routed number is its thread;
        # anything else stays invisible to the external system.
        integration = integration_for_system(system)
        if not integration or conv.integration_id != integration.id \
                or (integration.source_system or "marsoud") \
                != system.source_key:
            raise ExternalError("المحادثة غير موجودة.", status=404,
                                code="conversation_not_found")
        tag_conversation(conv, system, conv.external_customer_id)
        db.session.commit()
    return conv


def conversation_json(conv, with_messages=False, limit=50):
    from app.services.whatsapp_inbox import window_state
    data = {
        "id": conv.id, "wa_id": conv.wa_id,
        "name": conv.display_name, "status": conv.status,
        "source": conv.source_label,
        "external_customer_id": conv.external_customer_id,
        "lead_id": conv.lead_id, "customer_id": conv.customer_id,
        "unread_count": conv.unread_count or 0,
        "window_open": window_state(conv)["open"],
        "last_message_at": (conv.last_message_at.isoformat()
                            if conv.last_message_at else None),
        "last_inbound_at": (conv.last_inbound_at.isoformat()
                            if conv.last_inbound_at else None),
    }
    if with_messages:
        from app.models import WhatsAppMessage
        rows = (WhatsAppMessage.query.filter_by(
            conversation_id=conv.id,
            company_id=conv.company_id)
            .order_by(WhatsAppMessage.id.desc())
            .limit(limit).all())
        data["messages"] = [message_json(m)
                            for m in reversed(rows)]
    return data


def message_json(message):
    return {
        "id": message.id, "wamid": message.wamid,
        "direction": message.direction, "type": message.msg_type,
        "body": message.body, "status": message.status,
        "source": message.source,
        "button_id": message.button_id,
        "button_title": message.button_title,
        "template_name": message.template_name,
        "created_at": (message.created_at.isoformat()
                       if message.created_at else None),
    }


def list_conversations(system, limit=50, external_customer_id=None):
    from app.models import WhatsAppConversation
    q = WhatsAppConversation.query.filter_by(
        company_id=system.company_id, external_system_id=system.id)
    if external_customer_id:
        q = q.filter_by(
            external_customer_id=str(external_customer_id)[:120])
    rows = (q.order_by(
        WhatsAppConversation.last_message_at.desc().nullslast(),
        WhatsAppConversation.id.desc())
        .limit(max(1, min(200, limit))).all())
    return [conversation_json(c) for c in rows]


def get_conversation(system, conversation_id):
    return conversation_json(
        _own_conversation(system, conversation_id),
        with_messages=True)


def start_external_conversation(system, phone=None,
                                external_customer_id=None,
                                display_name=None, lead_id=None,
                                customer_id=None, actor_id=None):
    if external_customer_id:
        identity = link_identity(
            system, external_customer_id, phone=phone,
            display_name=display_name, lead_id=lead_id,
            customer_id=customer_id, actor_id=actor_id)
        if identity.conversation is None:
            raise ExternalError(
                "أرسل رقم هاتف العميل لبدء المحادثة أول مرة.",
                code="phone_required")
        return identity.conversation
    if not phone:
        raise ExternalError(
            "أرسل رقم الهاتف أو معرّف العميل في نظامك.",
            code="phone_required")
    integration = integration_for_system(system)
    if integration is None:
        raise ExternalError(
            "لا يوجد رقم واتساب مربوط بشركتك بعد.", status=409,
            code="no_number")
    from app.services.whatsapp_inbox import start_conversation
    conv = start_conversation(system.company_id, integration, phone,
                              actor_id=actor_id)
    tag_conversation(conv, system)
    db.session.commit()
    return conv


def _stamp_message(message, system):
    if message is not None and not message.external_system_id:
        message.external_system_id = system.id
        db.session.commit()
    return message


def send_external_text(system, conversation_id, body, actor_id=None,
                       opener=None):
    from app.services.whatsapp_inbox import send_text
    conv = _own_conversation(system, conversation_id)
    integration = integration_for_system(system)
    message = send_text(conv, integration, body,
                        actor_id=actor_id,
                        opener=opener or GRAPH_OPENER,
                        source="external", force=True)
    _stamp_message(message, system)
    emit_event(system, "message.sent",
               {"conversation": conversation_json(conv),
                "message": message_json(message)},
               conversation=conv, message=message,
               dedupe_key=f"sent:{message.id}")
    return message


def send_external_template(system, conversation_id, template_name,
                           params=None, language=None,
                           actor_id=None, opener=None):
    from app.models import WhatsAppTemplate
    from app.services.whatsapp_inbox import send_template
    conv = _own_conversation(system, conversation_id)
    q = WhatsAppTemplate.query.filter_by(
        company_id=system.company_id,
        name=(template_name or "").strip())
    if language:
        q = q.filter_by(language=language)
    template = q.order_by(WhatsAppTemplate.id.desc()).first()
    if template is None:
        raise ExternalError(
            "القالب ده غير موجود عند شركتك. زامنه من Meta أو "
            "أنشئه من قوالب واتساب أولًا.", status=404,
            code="template_not_found")
    integration = integration_for_system(system)
    message = send_template(conv, integration, template,
                            params=params or [], actor_id=actor_id,
                            opener=opener or GRAPH_OPENER,
                            source="external", force=True)
    _stamp_message(message, system)
    emit_event(system, "message.sent",
               {"conversation": conversation_json(conv),
                "message": message_json(message)},
               conversation=conv, message=message,
               dedupe_key=f"sent:{message.id}")
    return message


# ─── Outbound signed webhooks ───────────────────────────────────
def _events_subscribed(system):
    """Events flow only when the company gave the system a webhook
    URL, a signing secret, and an active whatsapp:events key."""
    from app.models import WhatsAppExternalApiKey
    if not system.webhook_url or not system.has_webhook_secret:
        return False
    for key in WhatsAppExternalApiKey.query.filter_by(
            system_id=system.id).all():
        if key.is_active and "whatsapp:events" in key.scope_set:
            return True
    return False


def sign_payload(secret, raw_body):
    digest = hmac.new(secret.encode("utf-8"), raw_body,
                      hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _default_webhook_opener(url, raw_body, headers):
    import urllib.request
    req = urllib.request.Request(url, data=raw_body, method="POST",
                                 headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def emit_event(system, event_type, data, conversation=None,
               message=None, dedupe_key=None, opener=None,
               immediate=True):
    """Ledger first, then one signed delivery attempt. Returns the
    event row, or None when the system is not subscribed/blocked —
    callers (webhook receiving) must never break on this."""
    from app.models import WhatsAppExternalEvent
    try:
        if system is None or not system.is_enabled:
            return None
        if external_blocked(_company(system.company_id)):
            return None
        if not _events_subscribed(system):
            return None
        if dedupe_key:
            existing = WhatsAppExternalEvent.query.filter_by(
                system_id=system.id, dedupe_key=dedupe_key).first()
            if existing is not None:
                return existing
        payload = {
            "event": event_type,
            "system": system.source_key,
            "company_id": system.company_id,
            "occurred_at": datetime.utcnow().isoformat() + "Z",
            "data": data,
        }
        event = WhatsAppExternalEvent(
            company_id=system.company_id, system_id=system.id,
            event_type=event_type,
            payload_json=json.dumps(payload, ensure_ascii=False),
            dedupe_key=dedupe_key,
            conversation_id=conversation.id if conversation else None,
            message_id=message.id if message else None,
            status="pending", next_attempt_at=datetime.utcnow())
        db.session.add(event)
        db.session.commit()
        if immediate:
            deliver_event(event, opener=opener)
        return event
    except Exception:
        db.session.rollback()
        log.exception("whatsapp external emit failed")
        return None


def deliver_event(event, opener=None, now=None):
    """One signed attempt; failure schedules the next retry, then
    dead-letters after max_attempts. Ledger keeps every outcome."""
    now = now or datetime.utcnow()
    system = event.system
    if event.status in ("sent", "dead"):
        return event.status
    if system is None or not system.webhook_url:
        event.status = "dead"
        event.last_error = "لا يوجد رابط استقبال أحداث للنظام."
        db.session.commit()
        return "dead"
    if external_blocked(_company(system.company_id)) or \
            not system.is_enabled:
        event.next_attempt_at = now + timedelta(minutes=15)
        event.last_error = "التكامل موقوف حاليًا — تأجيل."
        db.session.commit()
        return event.status
    raw = (event.payload_json or "{}").encode("utf-8")
    secret = system.get_webhook_secret() or ""
    headers = {
        "Content-Type": "application/json",
        "X-Marsoud-Event": event.event_type,
        "X-Marsoud-Event-Id": str(event.id),
        "X-Marsoud-Timestamp": str(int(time.time())),
        "X-Marsoud-Signature": sign_payload(secret, raw),
    }
    event.attempts = (event.attempts or 0) + 1
    try:
        code = (opener or WEBHOOK_OPENER or
                _default_webhook_opener)(system.webhook_url, raw,
                                         headers)
        event.response_code = int(code) if code else None
        if code and 200 <= int(code) < 300:
            event.status = "sent"
            event.delivered_at = now
            event.last_error = None
            event.next_attempt_at = None
        else:
            raise ExternalError(f"رد النظام الخارجي: {code}")
    except Exception as exc:
        event.last_error = str(exc)[:500]
        if event.attempts >= (event.max_attempts or 5):
            event.status = "dead"
            event.next_attempt_at = None
        else:
            event.status = "failed"
            idx = min(event.attempts - 1,
                      len(RETRY_BACKOFF_MINUTES) - 1)
            event.next_attempt_at = now + timedelta(
                minutes=RETRY_BACKOFF_MINUTES[idx])
    db.session.commit()
    return event.status


def process_due_events(limit=50, opener=None, now=None):
    """Cron worker: due pending/failed outbound webhooks."""
    from app.models import WhatsAppExternalEvent
    now = now or datetime.utcnow()
    rows = (WhatsAppExternalEvent.query.filter(
        WhatsAppExternalEvent.status.in_(("pending", "failed")),
        WhatsAppExternalEvent.next_attempt_at <= now)
        .order_by(WhatsAppExternalEvent.id).limit(limit).all())
    stats = {"sent": 0, "failed": 0, "dead": 0, "pending": 0}
    for row in rows:
        result = deliver_event(row, opener=opener, now=now)
        stats[result if result in stats else "pending"] += 1
    return stats


def retry_event(event_id, company_id, opener=None):
    from app.models import WhatsAppExternalEvent
    event = WhatsAppExternalEvent.query.filter_by(
        id=event_id, company_id=company_id).first()
    if event is None:
        raise ExternalError("الحدث غير موجود.", status=404)
    event.attempts = 0
    event.status = "pending"
    event.next_attempt_at = datetime.utcnow()
    db.session.commit()
    return deliver_event(event, opener=opener)


# ─── Inbound hooks (called from foundation; never break it) ─────
def on_inbound_message(conversation, integration, message):
    system = system_for_conversation(conversation, integration)
    if system is None:
        return None
    if not conversation.external_system_id:
        tag_conversation(conversation, system,
                         conversation.external_customer_id)
        db.session.commit()
    if not message.external_system_id:
        message.external_system_id = system.id
        db.session.commit()
    event_type = "button.clicked" if message.button_id else \
        "message.received"
    return emit_event(
        system, event_type,
        {"conversation": conversation_json(conversation),
         "message": message_json(message)},
        conversation=conversation, message=message,
        dedupe_key=f"in:{message.id}")


def on_message_status(message, integration=None):
    from app.models import WhatsAppConversation
    conv = db.session.get(WhatsAppConversation,
                          message.conversation_id)
    if conv is None:
        return None
    system = system_for_conversation(conv, integration)
    if system is None:
        return None
    return emit_event(
        system, "message.status",
        {"conversation": conversation_json(conv),
         "message": message_json(message)},
        conversation=conv, message=message,
        dedupe_key=f"status:{message.id}:{message.status}")


# ─── Widget token (short-lived signed JWT, HS256) ───────────────
def _b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text):
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _widget_secret():
    from flask import current_app, has_app_context
    secret = ""
    if has_app_context():
        secret = current_app.config.get("SECRET_KEY") or ""
    return (secret or "marsoud-widget-dev").encode("utf-8")


def mint_widget_token(system, user, minutes=WIDGET_DEFAULT_MINUTES,
                      can_reply=True, now=None):
    """Signed token pinned to company + system + employee, expiring
    in minutes. The external system mints it server-side with its
    API key; the browser only ever sees the short-lived token."""
    now = now or datetime.utcnow()
    minutes = max(1, min(WIDGET_MAX_MINUTES, int(minutes or 15)))
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": "marsoud", "purpose": "whatsapp_widget",
        "company_id": system.company_id, "system_id": system.id,
        "system": system.source_key, "user_id": user.id,
        "can_reply": bool(can_reply),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=minutes)).timestamp()),
        "jti": _secrets.token_hex(8),
    }
    signing = ".".join((
        _b64url(json.dumps(header).encode()),
        _b64url(json.dumps(payload).encode())))
    signature = hmac.new(_widget_secret(), signing.encode(),
                         hashlib.sha256).digest()
    return f"{signing}.{_b64url(signature)}", payload["exp"]


def verify_widget_token(token, now=None):
    """Returns (system, user, claims) or raises ExternalError with a
    human reason: expired / tampered / wrong company or system /
    disabled. Employee must still belong to the company."""
    from app.models import (User, WhatsAppExternalSystem,
                            user_companies)
    now = now or datetime.utcnow()
    parts = (token or "").strip().split(".")
    if len(parts) != 3:
        raise ExternalError(
            "رابط الودجت غير صالح. اطلب رابطًا جديدًا من نظامك.",
            status=401, code="widget_invalid")
    signing = f"{parts[0]}.{parts[1]}"
    expected = _b64url(hmac.new(_widget_secret(),
                                signing.encode(),
                                hashlib.sha256).digest())
    if not hmac.compare_digest(expected, parts[2]):
        raise ExternalError(
            "رابط الودجت غير صالح. اطلب رابطًا جديدًا من نظامك.",
            status=401, code="widget_invalid")
    try:
        claims = json.loads(_b64url_decode(parts[1]))
    except (ValueError, TypeError):
        raise ExternalError("رابط الودجت غير صالح.", status=401,
                            code="widget_invalid")
    if claims.get("purpose") != "whatsapp_widget":
        raise ExternalError("رابط الودجت غير صالح.", status=401,
                            code="widget_invalid")
    if int(claims.get("exp") or 0) <= int(now.timestamp()):
        raise ExternalError(
            "انتهت صلاحية رابط الودجت (روابط قصيرة العمر للأمان). "
            "حدّث الصفحة في نظامك ليصدر رابط جديد.", status=401,
            code="widget_expired")
    system = WhatsAppExternalSystem.query.filter_by(
        id=claims.get("system_id"),
        company_id=claims.get("company_id")).first()
    if system is None:
        raise ExternalError(
            "رابط الودجت لا يخص شركة أو نظامًا معروفًا.",
            status=403, code="widget_wrong_tenant")
    if not system.is_enabled:
        raise ExternalError("النظام الخارجي ده موقوف حاليًا.",
                            status=403, code="system_disabled")
    blocked = external_blocked(_company(system.company_id))
    if blocked:
        raise ExternalError(blocked, status=403,
                            code="external_disabled")
    user = db.session.get(User, claims.get("user_id"))
    member = False
    if user is not None and user.is_active:
        member = db.session.execute(
            user_companies.select().where(
                user_companies.c.user_id == user.id,
                user_companies.c.company_id == system.company_id)
        ).first() is not None
    if not member:
        raise ExternalError(
            "الموظف صاحب الرابط لم يعد ضمن الشركة.", status=403,
            code="widget_user_removed")
    return system, user, claims


def widget_conversations(system, limit=50):
    from app.models import WhatsAppConversation
    return (WhatsAppConversation.query.filter_by(
        company_id=system.company_id, external_system_id=system.id)
        .order_by(WhatsAppConversation.last_message_at.desc()
                  .nullslast(), WhatsAppConversation.id.desc())
        .limit(limit).all())


def widget_reply(system, user, claims, conversation_id, body,
                 opener=None):
    if not claims.get("can_reply"):
        raise ExternalError(
            "رابط الودجت ده للقراءة فقط. اطلب من مسؤول نظامك "
            "صلاحية إرسال.", status=403, code="widget_read_only")
    return send_external_text(system, conversation_id, body,
                              actor_id=user.id, opener=opener)


def frame_ancestors_value(system):
    origins = []
    for origin in system.origins_list():
        if origin.startswith(("https://", "http://")):
            origins.append(origin)
        else:
            origins.append(f"https://{origin}")
    return " ".join(["'self'"] + origins)


# ─── Superadmin ─────────────────────────────────────────────────
def superadmin_external_stats():
    from app.models import (Company, WhatsAppExternalApiCall,
                            WhatsAppExternalApiKey,
                            WhatsAppExternalEvent,
                            WhatsAppExternalSystem)
    systems = WhatsAppExternalSystem.query.all()
    events_by_status = {}
    for row in WhatsAppExternalEvent.query.all():
        events_by_status[row.status] = \
            events_by_status.get(row.status, 0) + 1
    keys = WhatsAppExternalApiKey.query.all()
    per_company = {}
    for system in systems:
        entry = per_company.setdefault(system.company_id, {
            "company_id": system.company_id, "systems": 0,
            "keys_active": 0, "events": 0, "api_calls": 0})
        entry["systems"] += 1
    for key in keys:
        if key.is_active and key.company_id in per_company:
            per_company[key.company_id]["keys_active"] += 1
    for row in WhatsAppExternalEvent.query.all():
        if row.company_id in per_company:
            per_company[row.company_id]["events"] += 1
    for row in WhatsAppExternalApiCall.query.all():
        if row.company_id in per_company:
            per_company[row.company_id]["api_calls"] += 1
    for entry in per_company.values():
        company = db.session.get(Company, entry["company_id"])
        entry["company_name"] = company.name if company else "?"
    recent_failures = (WhatsAppExternalEvent.query.filter(
        WhatsAppExternalEvent.status.in_(("dead", "failed")))
        .order_by(WhatsAppExternalEvent.id.desc()).limit(20).all())
    return {
        "systems_total": len(systems),
        "systems_enabled": sum(1 for s in systems if s.is_enabled),
        "keys_active": sum(1 for k in keys if k.is_active),
        "keys_revoked": sum(1 for k in keys
                            if k.revoked_at is not None),
        "events_by_status": events_by_status,
        "api_calls_total": WhatsAppExternalApiCall.query.count(),
        "platform_disabled_companies": Company.query.filter_by(
            whatsapp_external_superadmin_disabled=True).count(),
        "per_company": sorted(per_company.values(),
                              key=lambda r: r["company_id"]),
        "recent_failures": recent_failures,
        "systems": systems,
    }
