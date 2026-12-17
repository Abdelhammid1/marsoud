"""MARSOUD-WHATSAPP-INBOX-01 (Abdelhamid 2026-12-17) — batch 2:
inbox + manual reply + templates.

Plain-Arabic, company-scoped service layer behind /whatsapp/:
24-hour window enforcement (server-side), send queue with retry +
dead-letter, Meta template sync/create (quick-reply / URL / phone
buttons + variables) and an Arabic starter pack, private media
storage with expiring signed links, assignment + first-response
SLA escalation, soft typing lock, welcome/department routing and
out-of-hours replies, test mode (company test number only) and
webhook replay. Graph API calls go through one injectable opener
so audits mock Meta — nothing is ever sent for real in tests.
"""
import json
import logging
import mimetypes
import os
import re
import uuid
from datetime import datetime, timedelta

from app import db
from app.services.whatsapp_foundation import WhatsAppError, audit

log = logging.getLogger("marsoud.whatsapp")

WINDOW_HOURS = 24
MAX_MEDIA_BYTES = 16 * 1024 * 1024
ALLOWED_MEDIA = {
    "image/jpeg": "image", "image/png": "image",
    "image/webp": "image", "video/mp4": "video",
    "audio/ogg": "audio", "audio/mpeg": "audio",
    "audio/mp4": "audio", "application/pdf": "document",
    "text/plain": "document",
    "application/msword": "document",
    "application/vnd.openxmlformats-officedocument"
    ".wordprocessingml.document": "document",
    "application/vnd.ms-excel": "document",
    "application/vnd.openxmlformats-officedocument"
    ".spreadsheetml.sheet": "document",
}
RETRY_BACKOFF_MINUTES = (1, 5, 15, 60, 240)


class GraphError(WhatsAppError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = str(code)[:40] if code else None


# ─── Graph API (single injectable seam) ─────────────────────────
def _default_opener(method, url, payload, token):
    """Real Graph call. Tests inject a fake with the same shape:
    opener(method, url, payload, token) -> dict (or raise
    GraphError). Media download returns {"_content": bytes}."""
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    data = None
    headers = {"Authorization": f"Bearer {token}"}
    if payload is not None and "_upload_path" in (payload or {}):
        # Multipart media upload to /{phone_number_id}/media.
        boundary = "marsoud" + uuid.uuid4().hex
        with open(payload["_upload_path"], "rb") as fh:
            blob = fh.read()
        parts = []
        for name, value in (("messaging_product", "whatsapp"),
                            ("type", payload.get("mime") or "")):
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; "
                f'name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(
            (f"--{boundary}\r\nContent-Disposition: form-data; "
             f'name="file"; filename="{payload.get("filename")}"\r\n'
             f"Content-Type: {payload.get('mime')}\r\n\r\n").encode()
            + blob + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        data = b"".join(parts)
        headers["Content-Type"] = \
            f"multipart/form-data; boundary={boundary}"
    elif payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=20) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type") or ""
    except HTTPError as exc:
        raw = exc.read() or b"{}"
        try:
            err = (json.loads(raw.decode("utf-8")) or {}).get(
                "error") or {}
        except (ValueError, UnicodeDecodeError):
            err = {}
        raise GraphError(
            err.get("message") or "رفضت Meta الطلب. راجع إعدادات "
            "الرقم والقالب ثم حاول مجددًا.",
            code=err.get("code"))
    if "application/json" in ctype or raw[:1] in (b"{", b"["):
        try:
            return json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return {}
    return {"_content": raw, "mime_type": ctype}


def graph_call(integration, method, path, payload=None, opener=None):
    token = integration.get_access_token() if integration else None
    if not integration or not token:
        raise WhatsAppError(
            "الرقم غير مربوط بعد. اربطه من إعدادات واتساب أولًا.")
    url = path if path.startswith("http") else \
        f"https://graph.facebook.com/v20.0/{path}"
    return (opener or _default_opener)(method, url, payload, token)


# ─── 24-hour window ─────────────────────────────────────────────
def window_state(conversation, now=None):
    now = now or datetime.utcnow()
    last = conversation.last_inbound_at
    if not last:
        return {"open": False, "expires_at": None,
                "seconds_left": 0,
                "label_ar": "العميل لم يراسلك بعد — ابدأ بقالب "
                            "معتمد، وبعد ردّه تقدر ترد بنص حر."}
    expires = last + timedelta(hours=WINDOW_HOURS)
    left = int((expires - now).total_seconds())
    if left <= 0:
        return {"open": False, "expires_at": expires,
                "seconds_left": 0,
                "label_ar": "انتهت مهلة الرد الحر (24 ساعة من آخر "
                            "رسالة من العميل). أرسل قالبًا معتمدًا، "
                            "وبعد رد العميل تُفتح المهلة من جديد."}
    hours, minutes = divmod(left // 60, 60)
    return {"open": True, "expires_at": expires,
            "seconds_left": left,
            "label_ar": f"تقدر ترد بنص حر — باقي {hours} ساعة و"
                        f"{minutes} دقيقة من مهلة الـ24 ساعة."}


# ─── Visibility ─────────────────────────────────────────────────
def visible_conversations(company_id, user, view_all):
    from app.models import WhatsAppConversation
    q = WhatsAppConversation.query.filter_by(company_id=company_id)
    if not view_all:
        q = q.filter(
            WhatsAppConversation.assigned_to_id == user.id)
    return q


def can_view(conversation, user, view_all):
    return bool(conversation and (view_all
                or conversation.assigned_to_id == user.id))


# ─── Private media ──────────────────────────────────────────────
def _media_root():
    from flask import current_app, has_app_context
    if has_app_context():
        root = os.path.join(current_app.instance_path,
                            "whatsapp_media")
    else:
        root = os.path.join(os.getcwd(), "instance",
                            "whatsapp_media")
    os.makedirs(root, exist_ok=True)
    return root


def store_media(company_id, data, filename, mime):
    """Validate + store privately. Returns (relative_path, kind)."""
    mime = (mime or mimetypes.guess_type(filename or "")[0]
            or "").lower()
    kind = ALLOWED_MEDIA.get(mime)
    if not kind:
        raise WhatsAppError(
            "نوع الملف غير مدعوم في واتساب. جرّب صورة أو PDF أو "
            "ملف صوت أو فيديو قصير.")
    if not data:
        raise WhatsAppError("الملف فارغ — اختر ملفًا آخر.")
    if len(data) > MAX_MEDIA_BYTES:
        raise WhatsAppError(
            "الملف أكبر من 16 ميجا، وهو حد واتساب للوسائط.")
    ext = os.path.splitext(filename or "")[1].lower()[:10] or \
        (mimetypes.guess_extension(mime) or ".bin")
    rel = os.path.join(str(company_id), uuid.uuid4().hex + ext)
    path = os.path.join(_media_root(), rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return rel, kind


def media_abs_path(relative_path):
    if not relative_path:
        return None
    root = os.path.realpath(_media_root())
    path = os.path.realpath(os.path.join(root, relative_path))
    if not path.startswith(root + os.sep):
        return None  # path traversal guard
    return path


def make_media_token(message_id):
    from flask import current_app
    from itsdangerous import URLSafeTimedSerializer
    ser = URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"],
        salt="whatsapp-media")
    return ser.dumps({"m": message_id})


def verify_media_token(token, message_id, max_age=3600):
    """Expiring signed link check (permission check still applies
    in the route — a leaked link alone is not enough after an
    hour, and never works for another company's user)."""
    from flask import current_app
    from itsdangerous import BadSignature, URLSafeTimedSerializer
    ser = URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"],
        salt="whatsapp-media")
    try:
        data = ser.loads(token or "", max_age=max_age)
    except BadSignature:
        return False
    return data.get("m") == message_id


def download_inbound_media(message, integration, opener=None):
    """Fetch an inbound attachment from Meta into private storage."""
    if message.media_path:
        return message.media_path
    if not message.media_id:
        raise WhatsAppError("لا يوجد مرفق في هذه الرسالة.")
    meta = graph_call(integration, "GET", message.media_id,
                      opener=opener)
    if meta.get("_content"):
        data, mime = meta["_content"], meta.get("mime_type")
    else:
        url = meta.get("url")
        if not url:
            raise WhatsAppError(
                "تعذّر جلب المرفق من Meta — قد يكون انتهت مدة "
                "احتفاظها به.")
        got = graph_call(integration, "GET", url, opener=opener)
        data = got.get("_content") or b""
        mime = got.get("mime_type") or meta.get("mime_type")
    mime = (mime or message.media_mime
            or "application/octet-stream").split(";")[0].strip()
    if mime not in ALLOWED_MEDIA:
        # Keep unknown-but-harmless inbound types as documents.
        mime = "application/pdf" if mime == "application/pdf" \
            else "text/plain"
    name = message.media_filename or \
        f"whatsapp-{message.id}{mimetypes.guess_extension(mime) or ''}"
    rel, _kind = store_media(message.company_id, data, name, mime)
    message.media_path = rel
    message.media_filename = name
    message.media_size = len(data)
    message.media_mime = mime
    db.session.commit()
    return rel


# ─── Send queue ─────────────────────────────────────────────────
def _test_mode_refusal(integration, wa_id):
    if not integration or not integration.test_mode:
        return None
    from app.services.whatsapp_sync import normalize_wa_phone
    allowed = normalize_wa_phone(
        integration.test_phone or "",
        default_cc=integration.default_country_code)
    if not allowed:
        return ("وضع التجربة مفعّل لكن رقم الاختبار غير مضبوط. "
                "اضبطه من إعدادات الصندوق أولًا.")
    if wa_id != allowed:
        return ("وضع التجربة مفعّل: الإرسال مسموح لرقم اختبار "
                "الشركة فقط، حتى لا تصل رسائل تجريبية لعملاء "
                "حقيقيين. أوقف وضع التجربة للإرسال للعملاء.")
    return None


def enqueue_send(conversation, integration, graph_payload,
                 msg_type="text", body=None, actor_id=None,
                 source="manual", template_name=None,
                 template_params=None, media_path=None,
                 media_filename=None, media_mime=None,
                 media_size=None, opener=None, immediate=True):
    """Create message + queue row, then attempt delivery now.
    Returns the WhatsAppMessage (status sent/queued/failed)."""
    from app.models import WhatsAppMessage, WhatsAppSendQueue
    from app.services.whatsapp_foundation import send_guard
    wa_id = graph_payload.get("to") or conversation.wa_id
    refusal = _test_mode_refusal(integration, wa_id)
    if refusal:
        raise WhatsAppError(refusal)
    guard = send_guard(conversation.company_id, integration, wa_id)
    if guard in ("superadmin_disabled", "blocked_number",
                 "opted_out"):
        raise WhatsAppError({
            "superadmin_disabled": "واتساب موقوف لشركتك من إدارة "
                                   "المنصة حاليًا.",
            "blocked_number": "هذا الرقم محظور عندك، فلا يمكن "
                              "مراسلته.",
            "opted_out": "العميل طلب إيقاف الرسائل، فلا يمكن "
                         "مراسلته حتى يطلب الاشتراك مجددًا.",
        }[guard])
    message = WhatsAppMessage(
        company_id=conversation.company_id,
        conversation_id=conversation.id,
        integration_id=integration.id, direction="out",
        msg_type=msg_type, body=body, status="queued",
        source=source, sent_by_id=actor_id,
        template_name=template_name,
        template_params_json=(json.dumps(template_params,
                                         ensure_ascii=False)
                              if template_params is not None
                              else None),
        media_path=media_path, media_filename=media_filename,
        media_mime=media_mime, media_size=media_size)
    db.session.add(message)
    db.session.flush()
    queue = WhatsAppSendQueue(
        company_id=conversation.company_id,
        conversation_id=conversation.id, message_id=message.id,
        integration_id=integration.id,
        payload_json=json.dumps(
            {"graph": graph_payload, "media_path": media_path,
             "media_filename": media_filename,
             "media_mime": media_mime}, ensure_ascii=False),
        status="queued", next_attempt_at=datetime.utcnow())
    db.session.add(queue)
    conversation.last_message_at = datetime.utcnow()
    db.session.commit()
    if immediate:
        process_queue_item(queue, opener=opener)
    # MARSOUD-WHATSAPP-AI-01 (batch 4): any manual staff send is a
    # handoff — smart reply stops in this conversation until a
    # human turns it back on. AI/system/followup sends don't.
    if source == "manual" and actor_id:
        try:
            from app.services.whatsapp_ai import note_manual_reply
            note_manual_reply(conversation, actor_id=actor_id)
        except Exception:
            db.session.rollback()
            log.exception("whatsapp ai manual handoff failed")
    return message


def _record_outbound_activity(message, conversation):
    if not conversation.lead_id:
        return
    try:
        from app.models import LeadActivity, LeadActivityType
        actor = message.sent_by_id or conversation.assigned_to_id
        if not actor:
            return
        db.session.add(LeadActivity(
            company_id=conversation.company_id,
            lead_id=conversation.lead_id,
            type=LeadActivityType.WHATSAPP,
            subject="رسالة واتساب صادرة"
                    + (f" (قالب {message.template_name})"
                       if message.template_name else ""),
            body=(message.body or "")[:1000],
            created_by_id=actor))
    except Exception:
        log.exception("whatsapp outbound lead activity failed")


def process_queue_item(queue, opener=None, now=None):
    """One delivery attempt. Success → sent + wamid. Failure →
    retry with backoff, then dead-letter after max_attempts."""
    from app.models import (WhatsAppConversation, WhatsAppIntegration,
                            WhatsAppMessage)
    from app.services.whatsapp_foundation import send_guard
    now = now or datetime.utcnow()
    if queue.status not in ("queued", "failed"):
        return queue.status
    integration = db.session.get(WhatsAppIntegration,
                                 queue.integration_id)
    message = db.session.get(WhatsAppMessage, queue.message_id)
    conversation = db.session.get(WhatsAppConversation,
                                  queue.conversation_id)
    if not integration or not message:
        queue.status = "dead"
        queue.last_error = "الرقم أو الرسالة لم يعد موجودًا."
        db.session.commit()
        return "dead"
    payload = json.loads(queue.payload_json or "{}")
    graph_payload = payload.get("graph") or {}
    guard = send_guard(queue.company_id, integration,
                       graph_payload.get("to") or "")
    if guard in ("rate_limit_guard", "daily_limit_guard"):
        queue.next_attempt_at = now + timedelta(minutes=5)
        queue.last_error = "تأجيل تلقائي احترامًا لحد الإرسال."
        db.session.commit()
        return "queued"
    if guard:
        queue.status = "dead"
        queue.last_error = guard
        message.status = "failed"
        message.error_message = guard
        db.session.commit()
        return "dead"
    queue.attempts = (queue.attempts or 0) + 1
    queue.status = "sending"
    db.session.commit()
    try:
        if payload.get("media_path") and \
                not (graph_payload.get(graph_payload.get("type"))
                     or {}).get("id"):
            abs_path = media_abs_path(payload["media_path"])
            uploaded = graph_call(
                integration, "POST",
                f"{integration.phone_number_id}/media",
                payload={"_upload_path": abs_path,
                         "filename": payload.get("media_filename"),
                         "mime": payload.get("media_mime")},
                opener=opener)
            media_id = uploaded.get("id")
            if not media_id:
                raise GraphError("تعذّر رفع المرفق إلى Meta.")
            graph_payload[graph_payload["type"]]["id"] = media_id
            message.media_id = str(media_id)[:120]
            payload["graph"] = graph_payload
            queue.payload_json = json.dumps(payload,
                                            ensure_ascii=False)
        data = graph_call(
            integration, "POST",
            f"{integration.phone_number_id}/messages",
            payload=graph_payload, opener=opener)
        messages = data.get("messages") or []
        if messages:
            message.wamid = str(messages[0].get("id") or "")[:120] \
                or None
        message.status = "sent"
        message.status_at = now
        message.error_code = None
        message.error_message = None
        queue.status = "sent"
        queue.last_error = None
        queue.error_code = None
        integration.messages_sent = \
            (integration.messages_sent or 0) + 1
        integration.last_sent_at = now
        integration.last_error = None
        if conversation is not None:
            conversation.last_message_at = now
            if message.source == "manual" and \
                    conversation.first_response_at is None and \
                    conversation.first_inbound_at is not None:
                conversation.first_response_at = now
            _record_outbound_activity(message, conversation)
        db.session.commit()
        return "sent"
    except Exception as exc:  # GraphError or transport failure
        code = getattr(exc, "code", None)
        queue.error_code = code
        queue.last_error = str(exc)[:500]
        message.error_code = code
        message.error_message = str(exc)[:500]
        integration.last_error = str(exc)[:350]
        if queue.attempts >= (queue.max_attempts or 5):
            queue.status = "dead"
            message.status = "failed"
            message.status_at = now
        else:
            queue.status = "queued"
            idx = min(queue.attempts - 1,
                      len(RETRY_BACKOFF_MINUTES) - 1)
            queue.next_attempt_at = now + timedelta(
                minutes=RETRY_BACKOFF_MINUTES[idx])
            message.status = "queued"
        db.session.commit()
        return queue.status


def process_send_queue(limit=50, opener=None, now=None):
    """Cron worker: due queued rows only."""
    from app.models import WhatsAppSendQueue
    now = now or datetime.utcnow()
    rows = (WhatsAppSendQueue.query.filter(
        WhatsAppSendQueue.status == "queued",
        WhatsAppSendQueue.next_attempt_at <= now)
        .order_by(WhatsAppSendQueue.id).limit(limit).all())
    stats = {"sent": 0, "queued": 0, "dead": 0}
    for row in rows:
        result = process_queue_item(row, opener=opener, now=now)
        stats[result if result in stats else "queued"] += 1
    return stats


def retry_dead_letter(queue_id, company_id, opener=None):
    from app.models import WhatsAppSendQueue
    queue = WhatsAppSendQueue.query.filter_by(
        id=queue_id, company_id=company_id).first()
    if queue is None:
        raise WhatsAppError("عنصر الطابور غير موجود.")
    queue.attempts = 0
    queue.status = "queued"
    queue.next_attempt_at = datetime.utcnow()
    queue.last_error = None
    db.session.commit()
    return process_queue_item(queue, opener=opener)


# ─── Manual sends ───────────────────────────────────────────────
def _check_soft_lock(conversation, actor_id, force=False):
    now = datetime.utcnow()
    if force or not actor_id:
        return
    if conversation.lock_user_id and \
            conversation.lock_user_id != actor_id and \
            conversation.lock_until and \
            conversation.lock_until > now:
        from app.models import User
        holder = db.session.get(User, conversation.lock_user_id)
        name = holder.full_name if holder else "زميلك"
        raise WhatsAppError(
            f"{name} بيرد على المحادثة دي دلوقتي. استنى لحظة أو "
            "أكّد الإرسال رغم كده عشان العميل ما يوصله ردين.")


def send_text(conversation, integration, body, actor_id=None,
              opener=None, source="manual", force=False,
              immediate=True):
    body = (body or "").strip()
    if not body:
        raise WhatsAppError("اكتب الرسالة أولًا.")
    if len(body) > 4096:
        raise WhatsAppError("الرسالة أطول من حد واتساب (4096 حرف).")
    state = window_state(conversation)
    if not state["open"]:
        raise WhatsAppError(state["label_ar"])
    _check_soft_lock(conversation, actor_id, force=force)
    return enqueue_send(
        conversation, integration,
        {"messaging_product": "whatsapp", "to": conversation.wa_id,
         "type": "text", "text": {"body": body}},
        msg_type="text", body=body, actor_id=actor_id,
        source=source, opener=opener, immediate=immediate)


def send_media(conversation, integration, data, filename, mime,
               caption=None, actor_id=None, opener=None,
               force=False):
    state = window_state(conversation)
    if not state["open"]:
        raise WhatsAppError(state["label_ar"])
    _check_soft_lock(conversation, actor_id, force=force)
    rel, kind = store_media(conversation.company_id, data,
                            filename, mime)
    media_obj = {"caption": caption} if caption and \
        kind in ("image", "video", "document") else {}
    if kind == "document":
        media_obj["filename"] = filename
    return enqueue_send(
        conversation, integration,
        {"messaging_product": "whatsapp", "to": conversation.wa_id,
         "type": kind, kind: media_obj},
        msg_type=kind, body=caption or filename,
        actor_id=actor_id, media_path=rel,
        media_filename=filename, media_mime=mime,
        media_size=len(data), opener=opener)


def send_template(conversation, integration, template, params=None,
                  actor_id=None, opener=None, source="manual",
                  force=False):
    """Approved templates may go outside the 24h window."""
    if (template.status or "").upper() != "APPROVED":
        raise WhatsAppError(
            "القالب ده لسه مش معتمد من Meta، فلا يمكن إرساله. "
            f"حالته: {template.status_label_ar}.")
    if template.company_id != conversation.company_id:
        raise WhatsAppError("القالب لا يخص شركتك.")
    params = [str(p).strip() for p in (params or [])]
    needed = len(template.variables())
    if len(params) < needed or any(not p for p in params[:needed]):
        raise WhatsAppError(
            f"القالب يحتاج {needed} قيمة (مثل الاسم أو رقم "
            "الفاتورة) — املأها كلها قبل الإرسال.")
    _check_soft_lock(conversation, actor_id, force=force)
    components = []
    if needed:
        components.append({
            "type": "body",
            "parameters": [{"type": "text", "text": p[:500]}
                           for p in params[:needed]]})
    payload = {"messaging_product": "whatsapp",
               "to": conversation.wa_id, "type": "template",
               "template": {"name": template.name,
                            "language": {"code": template.language},
                            **({"components": components}
                               if components else {})}}
    rendered = template.body_text()
    for i, value in enumerate(params[:needed], start=1):
        rendered = rendered.replace("{{%d}}" % i, value)
    return enqueue_send(
        conversation, integration, payload, msg_type="template",
        body=rendered or template.name, actor_id=actor_id,
        source=source, template_name=template.name,
        template_params=params[:needed], opener=opener)


# ─── Templates: build / create / sync / pack ────────────────────
def extract_variables(body):
    found = sorted({int(n) for n in
                    re.findall(r"\{\{(\d+)\}\}", body or "")})
    return [{"index": n, "label_ar": f"قيمة {n}"} for n in found]


def build_components(body, header=None, footer=None, buttons=None,
                     examples=None):
    components = []
    if header:
        components.append({"type": "HEADER", "format": "TEXT",
                           "text": header[:60]})
    body_comp = {"type": "BODY", "text": body}
    if examples:
        body_comp["example"] = {"body_text": [examples]}
    components.append(body_comp)
    if footer:
        components.append({"type": "FOOTER", "text": footer[:60]})
    if buttons:
        built = []
        for btn in buttons[:10]:
            kind = (btn.get("type") or "quick_reply").lower()
            text = (btn.get("text") or "").strip()[:25]
            if not text:
                continue
            if kind == "url":
                built.append({"type": "URL", "text": text,
                              "url": (btn.get("url") or "").strip()})
            elif kind == "phone":
                built.append({
                    "type": "PHONE_NUMBER", "text": text,
                    "phone_number":
                        (btn.get("phone") or "").strip()})
            else:
                built.append({"type": "QUICK_REPLY", "text": text})
        if built:
            components.append({"type": "BUTTONS",
                               "buttons": built})
    return components


def validate_template(name, body, buttons=None):
    if not re.fullmatch(r"[a-z0-9_]{1,120}", name or ""):
        raise WhatsAppError(
            "اسم القالب عند Meta لازم يكون حروفًا إنجليزية صغيرة "
            "وأرقامًا وشرطة سفلية فقط، مثل welcome_message.")
    if not (body or "").strip():
        raise WhatsAppError("اكتب نص القالب أولًا.")
    variables = extract_variables(body)
    if variables and [v["index"] for v in variables] != \
            list(range(1, len(variables) + 1)):
        raise WhatsAppError(
            "متغيرات القالب لازم تكون بالترتيب {{1}} ثم {{2}} "
            "بدون فجوات.")
    for btn in buttons or []:
        kind = (btn.get("type") or "quick_reply").lower()
        if kind == "url" and not (btn.get("url") or "").startswith(
                ("http://", "https://")):
            raise WhatsAppError(
                "زر الرابط يحتاج رابطًا كاملًا يبدأ بـ https://")
        if kind == "phone" and len(re.sub(
                r"\D", "", btn.get("phone") or "")) < 8:
            raise WhatsAppError(
                "زر الاتصال يحتاج رقم هاتف كاملًا بمفتاح الدولة.")


def create_template(company_id, integration, name, body,
                    language="ar", category="UTILITY", header=None,
                    footer=None, buttons=None, examples=None,
                    variable_labels=None, actor_id=None,
                    opener=None, submit=True, source="marsoud"):
    from app.models import WhatsAppTemplate
    name = (name or "").strip().lower()
    validate_template(name, body, buttons)
    existing = WhatsAppTemplate.query.filter_by(
        company_id=company_id,
        integration_id=integration.id if integration else None,
        name=name, language=language).first()
    if existing and (existing.status or "").upper() == "APPROVED":
        raise WhatsAppError(
            "يوجد قالب معتمد بنفس الاسم واللغة بالفعل.")
    variables = extract_variables(body)
    for var, label in zip(variables, variable_labels or []):
        if label:
            var["label_ar"] = str(label)[:80]
    if not examples and variables:
        examples = [f"مثال {v['index']}" for v in variables]
    components = build_components(body, header, footer, buttons,
                                  examples)
    template = existing or WhatsAppTemplate(
        company_id=company_id,
        integration_id=integration.id if integration else None,
        name=name, language=language)
    template.category = (category or "UTILITY").upper()
    template.components_json = json.dumps(components,
                                          ensure_ascii=False)
    template.variables_json = json.dumps(variables,
                                         ensure_ascii=False)
    template.source = source
    template.created_by_id = actor_id
    template.status = "DRAFT"
    template.rejected_reason = None
    db.session.add(template)
    db.session.flush()
    if submit:
        submit_template(template, integration, opener=opener)
    db.session.commit()
    audit(company_id, "template_create",
          integration_id=integration.id if integration else None,
          actor_id=actor_id,
          detail=f"{name}/{language} {template.status}")
    db.session.commit()
    return template


def submit_template(template, integration, opener=None):
    """Send a draft to Meta for approval; status becomes PENDING
    (Meta later reports APPROVED/REJECTED via sync/webhook)."""
    if not integration or not integration.waba_id:
        raise WhatsAppError(
            "اضبط معرّف حساب واتساب للأعمال (WABA) في إعدادات "
            "الرقم أولًا حتى نقدر نقدّم القالب للاعتماد.")
    try:
        data = graph_call(
            integration, "POST",
            f"{integration.waba_id}/message_templates",
            payload={"name": template.name,
                     "language": template.language,
                     "category": template.category,
                     "components": template.components()},
            opener=opener)
    except GraphError as exc:
        template.status = "DRAFT"
        template.rejected_reason = str(exc)[:500]
        db.session.commit()
        raise WhatsAppError(
            "Meta رفضت استلام القالب: " + str(exc)[:200]
            + " — عدّل النص أو الأزرار وحاول مجددًا.")
    template.meta_id = str(data.get("id") or "")[:80] or None
    template.status = (data.get("status") or "PENDING").upper()
    template.last_synced_at = datetime.utcnow()
    db.session.commit()
    return template


def sync_templates(integration, opener=None):
    """Pull name/language/category/approval/components from Meta."""
    from app.models import WhatsAppTemplate
    if not integration or not integration.waba_id:
        raise WhatsAppError(
            "اضبط معرّف حساب واتساب للأعمال (WABA) في إعدادات "
            "الرقم أولًا ثم زامِن القوالب.")
    data = graph_call(
        integration, "GET",
        f"{integration.waba_id}/message_templates"
        "?fields=id,name,language,category,status,components,"
        "rejected_reason&limit=200",
        opener=opener)
    synced = 0
    for item in data.get("data") or []:
        name = item.get("name")
        language = item.get("language") or "ar"
        if not name:
            continue
        template = WhatsAppTemplate.query.filter_by(
            company_id=integration.company_id,
            integration_id=integration.id, name=name,
            language=language).first()
        if template is None:
            template = WhatsAppTemplate(
                company_id=integration.company_id,
                integration_id=integration.id, name=name,
                language=language, source="meta")
            db.session.add(template)
        template.meta_id = str(item.get("id") or "")[:80] or None
        template.category = (item.get("category")
                             or "UTILITY").upper()
        template.status = (item.get("status")
                           or "PENDING").upper()
        components = item.get("components") or []
        template.components_json = json.dumps(components,
                                              ensure_ascii=False)
        body = ""
        for comp in components:
            if (comp.get("type") or "").upper() == "BODY":
                body = comp.get("text") or ""
        old_labels = {v["index"]: v.get("label_ar")
                      for v in template.variables()}
        variables = extract_variables(body)
        for var in variables:
            if old_labels.get(var["index"]):
                var["label_ar"] = old_labels[var["index"]]
        template.variables_json = json.dumps(variables,
                                             ensure_ascii=False)
        template.rejected_reason = (
            item.get("rejected_reason") or None)
        template.last_synced_at = datetime.utcnow()
        synced += 1
    db.session.commit()
    return synced


def handle_template_status_webhook(integration, value):
    """message_template_status_update → local template status."""
    from app.models import WhatsAppTemplate
    name = value.get("message_template_name") or value.get("name")
    language = value.get("message_template_language") \
        or value.get("language") or "ar"
    event = (value.get("event") or value.get("status") or "").upper()
    if not name or not event:
        return False
    template = WhatsAppTemplate.query.filter_by(
        company_id=integration.company_id, name=name,
        language=language).first()
    if template is None:
        return False
    template.status = event
    template.rejected_reason = value.get("reason") or None
    template.last_synced_at = datetime.utcnow()
    return True


ARABIC_TEMPLATE_PACK = [
    {"name": "marsoud_welcome", "category": "UTILITY",
     "body": "أهلًا {{1}} 👋 شكرًا لتواصلك مع {{2}}. "
             "إزاي نقدر نساعدك النهارده؟",
     "labels": ["اسم العميل", "اسم الشركة"],
     "buttons": [{"type": "quick_reply", "text": "عندي استفسار"},
                 {"type": "quick_reply", "text": "متابعة طلب"},
                 {"type": "quick_reply", "text": "التحدث لموظف"}]},
    {"name": "marsoud_followup", "category": "UTILITY",
     "body": "أهلًا {{1}}، بنتابع معاك بخصوص {{2}}. "
             "هل تحتاج أي مساعدة إضافية؟",
     "labels": ["اسم العميل", "موضوع المتابعة"],
     "buttons": [{"type": "quick_reply", "text": "نعم، أحتاج مساعدة"},
                 {"type": "quick_reply", "text": "تمام، شكرًا"}]},
    {"name": "marsoud_invoice", "category": "UTILITY",
     "body": "أهلًا {{1}}، فاتورتك رقم {{2}} بمبلغ {{3}} جاهزة. "
             "شكرًا لتعاملك معنا.",
     "labels": ["اسم العميل", "رقم الفاتورة", "المبلغ"],
     "buttons": [{"type": "quick_reply", "text": "أرسل نسخة PDF"},
                 {"type": "quick_reply", "text": "عندي سؤال"}]},
    {"name": "marsoud_appointment", "category": "UTILITY",
     "body": "أهلًا {{1}}، تذكير بموعدك {{2}}. "
             "نتطلع لرؤيتك في الموعد.",
     "labels": ["اسم العميل", "تاريخ ووقت الموعد"],
     "buttons": [{"type": "quick_reply", "text": "تأكيد الحضور"},
                 {"type": "quick_reply", "text": "طلب تأجيل"}]},
    {"name": "marsoud_thanks", "category": "UTILITY",
     "body": "شكرًا {{1}} لتعاملك معنا 🌟 رأيك يهمنا، "
             "ونتمنى نخدمك دائمًا بأفضل شكل.",
     "labels": ["اسم العميل"],
     "buttons": [{"type": "quick_reply", "text": "تجربة ممتازة"},
                 {"type": "quick_reply", "text": "عندي ملاحظة"}]},
]


def install_arabic_pack(company_id, integration, actor_id=None,
                        opener=None, submit=True):
    """One click: create the 5 Arabic starter templates (with
    buttons) and submit each to Meta for approval."""
    created = []
    for spec in ARABIC_TEMPLATE_PACK:
        created.append(create_template(
            company_id, integration, spec["name"], spec["body"],
            category=spec["category"], buttons=spec["buttons"],
            variable_labels=spec["labels"], actor_id=actor_id,
            opener=opener, submit=submit, source="pack"))
    return created


# ─── Assignment / SLA / typing lock ─────────────────────────────
def assign_conversation(conversation, user_id, actor_id=None):
    from app.models.user import user_companies
    if user_id:
        member = db.session.execute(
            user_companies.select().where(
                user_companies.c.company_id
                == conversation.company_id,
                user_companies.c.user_id == user_id)).first()
        if member is None:
            raise WhatsAppError(
                "الموظف المختار ليس عضوًا في هذه الشركة.")
    conversation.assigned_to_id = user_id or None
    audit(conversation.company_id, "conversation_assign",
          actor_id=actor_id,
          detail=f"conv {conversation.id} -> {user_id}")
    db.session.commit()
    if user_id and user_id != actor_id:
        try:
            from app.services.opsflow_extras import notify
            notify(user_id, company_id=conversation.company_id,
                   kind="WHATSAPP_MESSAGE",
                   title="أُسندت إليك محادثة واتساب: "
                         f"{conversation.display_name}",
                   body="افتح صندوق واتساب للرد على العميل.",
                   link_url=f"/whatsapp/{conversation.id}")
        except Exception:
            log.exception("whatsapp assign notify failed")
    return conversation


def set_typing(conversation, user_id, seconds=90):
    """Soft lock: 'فلان بيرد الآن'. Returns holder user id when
    someone else holds it, else None (lock taken/refreshed)."""
    now = datetime.utcnow()
    if conversation.lock_user_id and \
            conversation.lock_user_id != user_id and \
            conversation.lock_until and \
            conversation.lock_until > now:
        return conversation.lock_user_id
    conversation.typing_user_id = user_id
    conversation.typing_until = now + timedelta(seconds=seconds)
    conversation.lock_user_id = user_id
    conversation.lock_until = now + timedelta(seconds=seconds)
    db.session.commit()
    return None


def release_typing(conversation, user_id):
    if conversation.lock_user_id == user_id:
        conversation.lock_user_id = None
        conversation.lock_until = None
        conversation.typing_user_id = None
        conversation.typing_until = None
        db.session.commit()


def note_inbound_for_sla(conversation, integration, when=None):
    when = when or datetime.utcnow()
    if conversation.first_inbound_at is None:
        conversation.first_inbound_at = when
    if conversation.first_response_at is None and \
            conversation.sla_due_at is None:
        minutes = (integration.sla_first_response_minutes
                   if integration else 60) or 60
        conversation.sla_due_at = when + timedelta(minutes=minutes)


def check_sla_escalations(now=None):
    """Cron: first-response SLA breached → bell to assignee +
    managers, once per conversation."""
    from app.models import WhatsAppConversation
    now = now or datetime.utcnow()
    due = (WhatsAppConversation.query.filter(
        WhatsAppConversation.sla_due_at.isnot(None),
        WhatsAppConversation.sla_due_at <= now,
        WhatsAppConversation.first_response_at.is_(None),
        WhatsAppConversation.sla_escalated_at.is_(None),
        WhatsAppConversation.status != "resolved").all())
    escalated = 0
    for conv in due:
        conv.sla_escalated_at = now
        escalated += 1
        try:
            from app.models.user import user_companies
            from app.services.opsflow_extras import notify
            recipients = set()
            if conv.assigned_to_id:
                recipients.add(conv.assigned_to_id)
            rows = db.session.execute(
                user_companies.select().where(
                    user_companies.c.company_id == conv.company_id,
                    user_companies.c.role.in_(
                        ("owner", "admin", "sales_manager",
                         "ceo")))).fetchall()
            recipients.update(r.user_id for r in rows)
            for uid in recipients:
                notify(uid, company_id=conv.company_id,
                       kind="WHATSAPP_MESSAGE",
                       title="تأخر أول رد واتساب: "
                             f"{conv.display_name}",
                       body="عدّت مهلة أول رد المضبوطة للشركة "
                            "ولسه مفيش رد على العميل.",
                       link_url=f"/whatsapp/{conv.id}")
        except Exception:
            log.exception("whatsapp SLA notify failed")
    if escalated:
        db.session.commit()
    return {"escalated": escalated}


# ─── Welcome / departments / out-of-hours ───────────────────────
def departments_of(integration):
    try:
        rows = json.loads(integration.departments_json or "[]") or []
    except (ValueError, TypeError):
        rows = []
    return [r for r in rows if r.get("title")]


def is_working_now(company, integration, now=None):
    """Company timezone + weekend + number work hours."""
    from zoneinfo import ZoneInfo
    now = now or datetime.utcnow()
    try:
        local = now.replace(tzinfo=ZoneInfo("UTC")).astimezone(
            ZoneInfo(company.timezone or "Asia/Riyadh"))
    except Exception:
        local = now
    rest = company.rest_weekdays if company else set()
    if local.weekday() in rest:
        return False
    start = integration.work_start or "09:00"
    end = integration.work_end or "18:00"
    current = local.strftime("%H:%M")
    return start <= current < end


def _send_interactive_welcome(conversation, integration, opener):
    departments = departments_of(integration)
    text = integration.welcome_text or \
        "أهلًا بيك 👋 اختر القسم اللي يقدر يساعدك:"
    if departments:
        rows = [{"id": f"dept:{d.get('id') or d['title']}",
                 "title": d["title"][:24]} for d in departments[:10]]
        payload = {
            "messaging_product": "whatsapp",
            "to": conversation.wa_id, "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": text[:1024]},
                "action": {"button": "اختر القسم",
                           "sections": [{"title": "الأقسام",
                                         "rows": rows}]}}}
        return enqueue_send(conversation, integration, payload,
                            msg_type="interactive", body=text,
                            source="system", opener=opener)
    return send_text(conversation, integration, text,
                     source="system", opener=opener)


def handle_inbound_automation(conversation, integration, company,
                              button_id=None, opener=None,
                              now=None, message=None):
    """Called after an inbound message is stored (batch 1 hook).
    Department pick → route + assign; first contact → welcome
    menu; outside work hours → out-of-hours reply (once/day)."""
    now = now or datetime.utcnow()
    # MARSOUD-WHATSAPP-AUTOMATION-01 (batch 3): any reply cancels
    # pending follow-ups; button presses are acted on. Runs even
    # when opted out (the opt-out button itself must work).
    try:
        from app.services.whatsapp_automation import on_inbound
        on_inbound(conversation, integration, message)
    except Exception:
        db.session.rollback()
        log.exception("whatsapp automation inbound hook failed")
    if conversation.is_blocked or conversation.opt_out_at:
        return None
    if button_id and str(button_id).startswith("dept:"):
        wanted = str(button_id)[5:]
        for dept in departments_of(integration):
            if str(dept.get("id") or dept["title"]) == wanted:
                conversation.department = dept["title"]
                if dept.get("assignee_id"):
                    conversation.assigned_to_id = \
                        int(dept["assignee_id"])
                db.session.commit()
                return send_text(
                    conversation, integration,
                    f"تمام، حوّلنا محادثتك لقسم {dept['title']} "
                    "وهيرد عليك أقرب وقت.",
                    source="system", opener=opener)
        return None
    # MARSOUD-WHATSAPP-AI-01 (batch 4): smart reply takes
    # precedence over welcome/OOO when the company enabled it
    # (draft for approval by default, auto inside 24h only).
    # Returns None when off/blocked → welcome/OOO below still run.
    if message is not None and not button_id:
        try:
            from app.services.whatsapp_ai import on_inbound as _ai
            draft = _ai(conversation, integration, company, message,
                        opener=opener, now=now)
            if draft is not None:
                return draft
        except Exception:
            db.session.rollback()
            log.exception("whatsapp ai inbound hook failed")
    if integration.welcome_enabled and \
            conversation.welcome_sent_at is None:
        conversation.welcome_sent_at = now
        db.session.commit()
        return _send_interactive_welcome(conversation, integration,
                                         opener)
    if integration.ooo_enabled and integration.ooo_text and \
            not is_working_now(company, integration, now=now):
        last = conversation.ooo_sent_at
        if last is None or last.date() < now.date():
            conversation.ooo_sent_at = now
            db.session.commit()
            return send_text(conversation, integration,
                             integration.ooo_text,
                             source="system", opener=opener)
    return None


# ─── Start / link / test / replay ───────────────────────────────
def start_conversation(company_id, integration, phone,
                       lead=None, customer=None, actor_id=None):
    from app.services.whatsapp_foundation import \
        _get_or_create_conversation
    from app.services.whatsapp_sync import normalize_wa_phone
    wa_id = normalize_wa_phone(
        phone or "", default_cc=integration.default_country_code)
    if len(wa_id) < 10:
        raise WhatsAppError(
            "رقم الهاتف غير مكتمل — أضف رقمًا صحيحًا بمفتاح "
            "الدولة في ملف العميل أولًا.")
    conv, _created = _get_or_create_conversation(
        integration, wa_id,
        (customer.name if customer else
         lead.client_name if lead else None))
    if lead is not None:
        conv.lead_id = lead.id
        if conv.assigned_to_id is None:
            conv.assigned_to_id = lead.assigned_to_id or actor_id
    if customer is not None:
        conv.customer_id = customer.id
    if conv.assigned_to_id is None:
        conv.assigned_to_id = actor_id
    if not conv.source_label:
        conv.source_label = "بدأتها الشركة"
    db.session.commit()
    return conv


def send_test_message(integration, actor_id=None, opener=None,
                      template=None, params=None):
    """Test send goes ONLY to the company's own test number —
    there is deliberately no recipient parameter."""
    from app.services.whatsapp_sync import normalize_wa_phone
    wa_id = normalize_wa_phone(
        integration.test_phone or "",
        default_cc=integration.default_country_code)
    if len(wa_id) < 10:
        raise WhatsAppError(
            "اضبط رقم اختبار الشركة أولًا (رقمك أنت، مش رقم عميل).")
    conv = start_conversation(integration.company_id, integration,
                              wa_id, actor_id=actor_id)
    conv.source_label = "تجربة"
    db.session.commit()
    if template is not None:
        return send_template(conv, integration, template,
                             params=params, actor_id=actor_id,
                             opener=opener, source="system",
                             force=True)
    return send_text(
        conv, integration,
        "رسالة تجريبية من مرصود ✅ لو وصلتك، ربط واتساب شغال.",
        actor_id=actor_id, opener=opener, source="system",
        force=True)


def replay_webhook_event(event_id, company_id):
    """Re-process a stored raw webhook event (idempotent on
    wamid, so replaying a good event creates no duplicates)."""
    from app.models import WhatsAppIntegration, WhatsAppWebhookEvent
    from app.services.whatsapp_foundation import process_payload
    event = WhatsAppWebhookEvent.query.filter_by(
        id=event_id, company_id=company_id).first()
    if event is None:
        raise WhatsAppError("الحدث غير موجود.")
    if not event.payload:
        raise WhatsAppError(
            "هذا الحدث لا يحتفظ بنص خام (مرفوض التوقيع مثلًا)، "
            "فلا يمكن إعادة تشغيله.")
    integration = db.session.get(WhatsAppIntegration,
                                 event.integration_id)
    if integration is None:
        raise WhatsAppError("الرقم المرتبط بالحدث لم يعد موجودًا.")
    try:
        payload = json.loads(event.payload)
    except ValueError:
        raise WhatsAppError("نص الحدث المحفوظ غير صالح.")
    stats = process_payload(integration, payload)
    event.status = "replayed"
    event.processed_at = datetime.utcnow()
    event.error = None
    db.session.commit()
    return stats


def superadmin_inbox_stats():
    """Batch 2 superadmin expansion: templates + queue failures
    across companies (no secrets, no message bodies)."""
    from app.models import (WhatsAppSendQueue, WhatsAppTemplate)
    by_status = {}
    for row in WhatsAppTemplate.query.all():
        key = (row.status or "DRAFT").upper()
        by_status[key] = by_status.get(key, 0) + 1
    dead = WhatsAppSendQueue.query.filter_by(status="dead").count()
    queued = WhatsAppSendQueue.query.filter_by(
        status="queued").count()
    recent_failures = (WhatsAppSendQueue.query.filter(
        WhatsAppSendQueue.status.in_(("dead", "failed")))
        .order_by(WhatsAppSendQueue.id.desc()).limit(20).all())
    return {"templates_by_status": by_status,
            "templates_total": sum(by_status.values()),
            "queue_dead": dead, "queue_queued": queued,
            "recent_failures": recent_failures}
