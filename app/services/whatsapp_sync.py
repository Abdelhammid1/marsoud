"""MARSOUD-P125 + MARSOUD-WHATSAPP-FOUNDATION-01 — Zero-Ban WhatsApp
(wa.me + Official Meta Cloud API). Batch 1: encrypted token, DB
rate/opt-out/block guards, outbound message + wamid recorded so
delivery statuses from the webhook can land on it."""
from __future__ import annotations
import json
import re
import time
from datetime import datetime
from urllib.parse import quote
from urllib.request import Request, urlopen

from app import db
from app.models import WhatsAppIntegration

# In-memory rate-limit & duplicate guard to prevent any Meta spam flags
_RECENT_SENDS: dict[tuple[int, str], float] = {}
_COMPANY_WINDOW: dict[int, list[float]] = {}
MAX_PER_MINUTE = 10
DEDUP_SECONDS = 300


def normalize_wa_phone(raw_phone: str | None, default_cc: str = "966") -> str:
    digits = re.sub(r"\D", "", raw_phone or "")
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    cc = re.sub(r"\D", "", default_cc or "966") or "966"
    if digits.startswith("0"):
        digits = cc + digits[1:]
    elif len(digits) == 9 and cc == "966" and digits.startswith("5"):
        digits = "966" + digits
    elif len(digits) == 10 and cc == "20" and digits.startswith("1"):
        digits = "20" + digits
    return digits


def build_wa_me_url(phone: str | None, message: str, default_cc: str = "966") -> str:
    norm = normalize_wa_phone(phone, default_cc=default_cc)
    encoded = quote((message or "").strip())
    if norm:
        return f"https://wa.me/{norm}?text={encoded}"
    return f"https://wa.me/?text={encoded}"


def send_cloud_template(company_id: int, to_phone: str, template_name: str,
                        lang_code: str = "ar", body_params: list[str] | None = None,
                        integration=None, opener=None,
                        source: str = "system", sent_by_id=None) -> dict:
    """Send an approved Utility template via Official Meta Graph API
    v20.0. Anti-spam: 5-min duplicate suppression (memory) + DB rate
    caps / opt-out / block list / platform kill switch
    (services/whatsapp_foundation.send_guard). The outbound message
    and Meta's wamid are stored; delivery statuses update it via
    the signed webhook. ``opener`` is injectable for tests (mocked
    Graph API — audits never send for real)."""
    cfg = integration or WhatsAppIntegration.default_for_company(
        company_id)
    token = cfg.get_access_token() if cfg else None
    if not cfg or not cfg.is_cloud_enabled or not cfg.phone_number_id \
            or not token:
        return {"ok": False, "skipped": "cloud_api_disabled"}

    norm = normalize_wa_phone(to_phone, default_cc=cfg.default_country_code)
    if len(norm) < 10:
        return {"ok": False, "skipped": "invalid_phone"}

    from app.services.whatsapp_foundation import send_guard
    refusal = send_guard(company_id, cfg, norm)
    if refusal:
        return {"ok": False, "skipped": refusal}

    now = time.time()
    key = (company_id, norm)
    if now - _RECENT_SENDS.get(key, 0) < DEDUP_SECONDS:
        return {"ok": False, "skipped": "duplicate_guard"}

    components = []
    if body_params:
        components.append({
            "type": "body",
            "parameters": [{"type": "text", "text": str(p)[:200]} for p in body_params],
        })

    payload = {
        "messaging_product": "whatsapp",
        "to": norm,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": lang_code or "ar"},
            **({"components": components} if components else {}),
        },
    }
    url = f"https://graph.facebook.com/v20.0/{cfg.phone_number_id}/messages"
    req = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token.strip()}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    from app.models import WhatsAppMessage
    from app.services.whatsapp_foundation import (
        _get_or_create_conversation, match_lead_customer)
    conv, _created = _get_or_create_conversation(cfg, norm, None)
    if conv.lead_id is None and conv.customer_id is None:
        lead, customer = match_lead_customer(
            company_id, norm, cfg.default_country_code)
        if lead is not None:
            conv.lead_id = lead.id
        if customer is not None:
            conv.customer_id = customer.id
    message = WhatsAppMessage(
        company_id=company_id, conversation_id=conv.id,
        integration_id=cfg.id, direction="out", msg_type="template",
        template_name=template_name,
        body=" · ".join(str(p) for p in (body_params or [])) or None,
        status="queued", source=source, sent_by_id=sent_by_id)
    db.session.add(message)
    db.session.flush()
    try:
        open_fn = opener or (lambda: urlopen(req, timeout=12))
        with open_fn() as resp:
            raw = resp.read()
        data = {}
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError, AttributeError):
            data = {}
        messages = data.get("messages") or []
        if messages:
            message.wamid = str(messages[0].get("id") or "")[:120] or None
        message.status = "sent"
        message.status_at = datetime.utcnow()
        conv.last_message_at = datetime.utcnow()
        _RECENT_SENDS[key] = now
        cfg.messages_sent = (cfg.messages_sent or 0) + 1
        cfg.last_sent_at = datetime.utcnow()
        cfg.last_error = None
        db.session.commit()
        return {"ok": True, "wamid": message.wamid,
                "message_id": message.id}
    except Exception as exc:
        message.status = "failed"
        message.status_at = datetime.utcnow()
        message.error_message = str(exc)[:500]
        cfg.last_error = str(exc)[:350]
        db.session.commit()
        return {"ok": False, "error": str(exc)[:200],
                "message_id": message.id}
