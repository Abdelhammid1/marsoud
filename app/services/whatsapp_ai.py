"""MARSOUD-WHATSAPP-AI-01 (Abdelhamid 2026-12-17) — batch 4:
smart reply for WhatsApp conversations.

Decisions (his): starts as a human-approved DRAFT; each company
may switch a number to AUTO (sends only inside the 24h window);
instant pause/resume per conversation + company master switch +
platform kill switch; any manual staff reply hands the
conversation to a human (handoff) and stops the AI there.

Flow per inbound message (hook from whatsapp_inbox.
handle_inbound_automation, failures never break receiving):
  guards (platform/company/number/conversation switches, opt-out,
  blocked, work hours, per-conversation + daily caps)
  → deterministic handoff boundaries (final price / complaint /
    ask-for-human / company keywords / angry sentiment)
  → run_agent_turn with the tool-less `whatsapp` persona
    (company instructions + knowledge base in company_context,
    existing ai_tokens_month quota; quota exhaustion stops the
    AI for the conversation and notifies staff)
  → draft row (approval queue) or auto-send source="ai".

Language is detected and answered in; staff can translate a
message on demand. Intent updates the lead stage (forward only)
and stores a suggested next step. Angry sentiment escalates to
managers. Images are understood through the existing Anthropic
provider when it is the resolved provider (size/mime capped);
voice transcription has no speech provider in Marsoud yet, so
transcribe_audio() is the documented hook and voice notes hand
off to a human until it lands (planned, system-map 🗓).

Tests inject a fake AI runner + fake Graph opener — no real AI
call and no real send ever happen in audits.
"""
import base64
import json
import logging
import re
from datetime import datetime, timedelta

from app import db
from app.services.whatsapp_foundation import WhatsAppError, audit

log = logging.getLogger("marsoud.whatsapp.ai")

# Test seams (audits set these; production leaves them None).
AI_RUNNER = None        # callable(**kw) -> (text, usage dict)
GRAPH_OPENER = None     # Graph opener for auto/approved sends

MAX_KNOWLEDGE_CHARS = 12000
MAX_HISTORY_MESSAGES = 12
MAX_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}

# Deterministic boundaries — checked BEFORE any AI call so a
# final-price/complaint/human request never gets an AI answer
# even in auto mode.
_FINAL_PRICE = (
    "السعر النهائي", "آخر سعر", "اخر سعر", "سعر نهائي", "خصم نهائي",
    "final price", "best price", "last price", "discount",
)
_COMPLAINT = (
    "شكوى", "اشتكي", "أشتكي", "مش راضي", "غير راضي", "سيئ",
    "complaint", "complain", "unacceptable", "terrible service",
)
_HUMAN = (
    "موظف", "بشري", "إنسان", "انسان حقيقي", "خدمة العملاء",
    "human", "real person", "agent please", "talk to someone",
    "representative",
)
_ANGRY = (
    "غاضب", "زعلان جدًا", "زعلان جدا", "حرام عليكم", "فضيحة",
    "نصب", "احتيال", "سأقاضي", "محامي", "!!!",
    "angry", "furious", "scam", "fraud", "lawyer", "sue you",
)
_INTENT_STAGE = {
    "interest": "CONTACTED",
    "price_question": "CONTACTED",
    "meeting": "MEETING_SCHEDULED",
    "price_objection": "NEGOTIATION",
    "ready_to_buy": "NEGOTIATION",
}
_STAGE_ORDER = ("NEW_LEAD", "CONTACTED", "MEETING_SCHEDULED",
                "NEGOTIATION", "PROPOSAL_SENT")
_NEXT_STEP_AR = {
    "interest": "رد على استفساره واعرض الخطوة التالية (مكالمة/عرض).",
    "price_question": "أرسل الأسعار/العرض المناسب لطلبه.",
    "price_objection": "تواصل معه لمناقشة السعر والقيمة قبل أي خصم.",
    "ready_to_buy": "تواصل فورًا لإتمام الشراء/البدء.",
    "meeting": "أكّد الموعد وأرسل دعوة/تذكيرًا.",
    "support": "تابع طلب الدعم حتى الحل.",
    "complaint": "تواصل شخصيًا لحل الشكوى اليوم.",
    "human_request": "رد عليه بنفسك — طلب موظفًا.",
    "other": "راجع المحادثة وحدد الخطوة التالية.",
}


# ─── Language / sentiment / intent heuristics ───────────────────
def detect_language(text):
    text = text or ""
    if re.search(r"[؀-ۿ]", text):
        return "ar"
    low = f" {text.lower()} "
    if any(w in low for w in (" bonjour ", " merci ", " je ",
                              " vous ", " prix ")):
        return "fr"
    if any(w in low for w in (" hola ", " gracias ", " precio ",
                              " quiero ")):
        return "es"
    if any(w in low for w in (" hallo ", " danke ", " preis ",
                              " ich ")):
        return "de"
    return "en"


def detect_sentiment(text):
    low = (text or "").lower()
    if any(w in low for w in _ANGRY):
        return "angry"
    if any(w in low for w in _COMPLAINT) or "زعلان" in low:
        return "negative"
    if any(w in low for w in ("شكرًا", "شكرا", "ممتاز", "رائع",
                              "thank", "great", "perfect")):
        return "positive"
    return "neutral"


def detect_intent(text):
    low = (text or "").lower()
    if any(w in low for w in _HUMAN):
        return "human_request"
    if any(w in low for w in _COMPLAINT):
        return "complaint"
    if any(w in low for w in ("غالي", "expensive", "too much",
                              "أرخص", "ارخص")):
        return "price_objection"
    if any(w in low for w in ("اشترك", "أبدأ", "ابدا", "جاهز",
                              "ready to buy", "sign up", "order")):
        return "ready_to_buy"
    if any(w in low for w in ("موعد", "اجتماع", "meeting",
                              "appointment", "call me")):
        return "meeting"
    if any(w in low for w in ("سعر", "بكام", "كم تكلفة", "price",
                              "cost", "how much")):
        return "price_question"
    if any(w in low for w in ("مشكلة", "لا يعمل", "support",
                              "problem", "help")):
        return "support"
    return "interest"


def handoff_boundary(integration, text):
    """(reason_ar, intent) when a reply boundary forces a human,
    else (None, intent). Company keywords are comma/newline split."""
    low = (text or "").lower()
    intent = detect_intent(text)
    if integration is not None:
        for raw in re.split(r"[,\n،]", integration.ai_handoff_keywords
                            or ""):
            word = raw.strip().lower()
            if word and word in low:
                return (f"كلمة تحويل ضبطتها شركتك: «{raw.strip()}»",
                        intent)
    if any(w in low for w in _HUMAN):
        return "العميل طلب التحدث مع موظف", "human_request"
    if integration is None or integration.ai_handoff_on_complaint:
        if any(w in low for w in _COMPLAINT):
            return "العميل يشتكي — الشكاوى لموظف بشري", "complaint"
    if integration is None or integration.ai_handoff_on_final_price:
        if any(w in low for w in _FINAL_PRICE):
            return ("طلب سعرًا نهائيًا/خصمًا — قرار بشري، "
                    "لا يعد به الرد الذكي"), "price_objection"
    return None, intent


# ─── Guards ─────────────────────────────────────────────────────
def block_reason(company, integration, conversation, now=None):
    """Why the AI must not reply now (Arabic), or None to proceed.
    Order: platform → company → number → conversation → customer
    → hours → caps. The company can never override the platform."""
    now = now or datetime.utcnow()
    if company is None or integration is None:
        return "الرقم غير مربوط بعد."
    if company.whatsapp_superadmin_disabled or \
            company.whatsapp_ai_superadmin_disabled:
        return "الرد الذكي موقوف لشركتك من إدارة المنصة حاليًا."
    if not company.whatsapp_ai_enabled:
        return "الرد الذكي موقوف عند شركتك — فعّله من إعدادات الرد الذكي."
    if not integration.ai_enabled or integration.ai_mode == "off":
        return "الرد الذكي موقوف لهذا الرقم."
    if conversation is not None:
        if conversation.ai_state == "paused":
            return "الرد الذكي موقوف مؤقتًا في هذه المحادثة."
        if conversation.ai_state == "handoff":
            return "المحادثة مع موظف — الرد الذكي متوقف حتى تُعيده."
        if conversation.is_blocked:
            return "هذا الرقم محظور عندك."
        if conversation.opt_out_at:
            return "العميل طلب إيقاف الرسائل."
        cap = integration.ai_max_per_conversation or 0
        if cap and (conversation.ai_reply_count or 0) >= cap:
            return ("وصلت المحادثة لحد ردود الذكاء المضبوط "
                    f"({cap}) — أكمل بنفسك أو ارفع الحد.")
    if integration.ai_respect_work_hours:
        from app.services.whatsapp_inbox import is_working_now
        probe = _hours_probe(integration)
        if not is_working_now(company, probe, now=now):
            return ("خارج ساعات عمل الرد الذكي المضبوطة — "
                    "سيرد موظف في ساعات العمل.")
    daily_cap = integration.ai_max_per_day or 0
    if daily_cap and _drafts_today(integration, now) >= daily_cap:
        return (f"وصل الرقم لحد ردود الذكاء اليومي ({daily_cap}) "
                "— أكمل يدويًا أو ارفع الحد من الإعدادات.")
    return None


class _HoursProbe:
    """is_working_now reads work_start/work_end off the number;
    AI hours override them when set."""
    def __init__(self, integration):
        self.work_start = integration.ai_work_start or \
            integration.work_start
        self.work_end = integration.ai_work_end or integration.work_end


def _hours_probe(integration):
    return _HoursProbe(integration)


def _drafts_today(integration, now):
    from app.models import WhatsAppAiDraft
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return WhatsAppAiDraft.query.filter(
        WhatsAppAiDraft.company_id == integration.company_id,
        WhatsAppAiDraft.integration_id == integration.id,
        WhatsAppAiDraft.created_at >= start,
        WhatsAppAiDraft.status.in_(("draft", "sent"))).count()


# ─── Knowledge + prompt context (tenant-isolated) ───────────────
def knowledge_for(company_id, integration):
    """Enabled entries for THIS company + THIS source system,
    company-wide plus this number's own (number-specific first).
    Another company's or another system's entries never leak."""
    from app.models import WhatsAppAiKnowledge
    source = (integration.source_system if integration else None) \
        or "marsoud"
    rows = WhatsAppAiKnowledge.query.filter(
        WhatsAppAiKnowledge.company_id == company_id,
        WhatsAppAiKnowledge.source_system == source,
        WhatsAppAiKnowledge.is_enabled.is_(True)).filter(
        db.or_(WhatsAppAiKnowledge.integration_id.is_(None),
               WhatsAppAiKnowledge.integration_id ==
               (integration.id if integration else -1))
    ).order_by(WhatsAppAiKnowledge.integration_id.desc().nullslast(),
               WhatsAppAiKnowledge.id).all()
    return rows


def company_context(company, integration, conversation):
    parts = [f"الشركة: {company.name}"]
    if integration.ai_tone:
        parts.append(f"نبرة الرد المطلوبة: {integration.ai_tone}")
    if integration.ai_instructions:
        parts.append("تعليمات الشركة للرد الذكي:\n"
                     + integration.ai_instructions.strip()[:6000])
    entries, used = [], 0
    for row in knowledge_for(company.id, integration):
        chunk = f"## {row.title}\n{row.body.strip()}"
        if used + len(chunk) > MAX_KNOWLEDGE_CHARS:
            break
        entries.append(chunk)
        used += len(chunk)
    if entries:
        parts.append("قاعدة معرفة الشركة (المصدر الوحيد للمعلومات):\n"
                     + "\n\n".join(entries))
    else:
        parts.append("لا توجد قاعدة معرفة مضبوطة بعد: لا تخترع "
                     "معلومات، وحوّل أي سؤال محدد لموظف.")
    if conversation is not None and conversation.display_name:
        parts.append(f"اسم العميل: {conversation.display_name}")
    return "\n\n".join(parts)


def _history_messages(conversation, inbound):
    from app.models import WhatsAppMessage
    rows = (WhatsAppMessage.query.filter_by(
        company_id=conversation.company_id,
        conversation_id=conversation.id)
        .filter(WhatsAppMessage.id <= inbound.id)
        .order_by(WhatsAppMessage.id.desc())
        .limit(MAX_HISTORY_MESSAGES).all())
    messages = []
    for row in reversed(rows):
        text = (row.ai_transcript or row.ai_image_summary
                or row.body or row.media_caption or "").strip()
        if not text:
            continue
        role = "user" if row.direction == "in" else "assistant"
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n" + text[:2000]
        else:
            messages.append({"role": role, "content": text[:2000]})
    if not messages or messages[-1]["role"] != "user":
        messages.append({"role": "user",
                         "content": (inbound.body or "").strip()})
    return messages


# ─── AI runner (run_agent_turn, tool-less whatsapp persona) ─────
def _default_runner(*, messages, company_id, user_id, context):
    """Returns (text, usage). Quota is enforced inside
    run_agent_turn (QuotaBlockedError propagates to the caller);
    token usage is the AiTokenUsage delta for this company."""
    from sqlalchemy import func
    from app.agent.base import run_agent_turn, whatsapp_persona
    from app.models import AiTokenUsage
    from app.services.ai_providers import resolve_provider

    persona = whatsapp_persona()
    provider = resolve_provider(persona["provider"])
    persona = whatsapp_persona(provider.provider_key)

    def _used():
        row = db.session.query(
            func.coalesce(func.sum(AiTokenUsage.input_tokens), 0),
            func.coalesce(func.sum(AiTokenUsage.output_tokens), 0),
        ).filter(AiTokenUsage.company_id == company_id).first()
        return int(row[0] or 0), int(row[1] or 0)

    before = _used()

    def _no_tools(name, args, cid, uid):
        return {"error": "الرد الذكي بلا أدوات — لا كتابة مالية "
                         "ولا قراءة خارج المحادثة."}

    text, _msgs, _trace = run_agent_turn(
        messages=messages, company_id=company_id, user_id=user_id,
        persona=persona, provider=provider, tools=[],
        execute_tool_fn=_no_tools, company_context=context,
        max_iters=1)
    after = _used()
    usage = {"provider": provider.provider_key,
             "model": persona["model"],
             "input_tokens": max(0, after[0] - before[0]),
             "output_tokens": max(0, after[1] - before[1])}
    return text, usage


def _run_ai(*, messages, company_id, user_id, context, runner=None):
    fn = runner or AI_RUNNER or _default_runner
    text, usage = fn(messages=messages, company_id=company_id,
                     user_id=user_id, context=context)
    return text or "", usage or {}


def parse_ai_reply(text, fallback_language, fallback_intent,
                   fallback_sentiment):
    """Structured JSON from the persona; plain-text fallback keeps
    a usable reply + heuristic read if the model drifts."""
    parsed = None
    match = re.search(r"\{.*\}", text or "", re.S)
    if match:
        try:
            parsed = json.loads(match.group(0))
        except ValueError:
            parsed = None
    if not isinstance(parsed, dict) or not parsed.get("reply"):
        return {"reply": (text or "").strip(),
                "language": fallback_language,
                "intent": fallback_intent,
                "sentiment": fallback_sentiment,
                "next_step": _NEXT_STEP_AR.get(fallback_intent, ""),
                "handoff": False, "handoff_reason": ""}
    intent = parsed.get("intent") \
        if parsed.get("intent") in _NEXT_STEP_AR else fallback_intent
    sentiment = parsed.get("sentiment") if parsed.get("sentiment") \
        in ("positive", "neutral", "negative", "angry") \
        else fallback_sentiment
    return {
        "reply": str(parsed["reply"]).strip()[:4096],
        "language": str(parsed.get("language")
                        or fallback_language)[:8],
        "intent": intent, "sentiment": sentiment,
        "next_step": str(parsed.get("next_step") or
                         _NEXT_STEP_AR.get(intent, ""))[:500],
        "handoff": bool(parsed.get("handoff")),
        "handoff_reason": str(parsed.get("handoff_reason")
                              or "")[:300],
    }


# ─── Notifications / lead stage ─────────────────────────────────
def _manager_ids(company_id):
    from app.models.user import user_companies
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == company_id,
            user_companies.c.role.in_(
                ("owner", "admin", "ceo", "sales_manager")))
    ).fetchall()
    return {r.user_id for r in rows}


def _notify(conversation, title, body, managers=False):
    try:
        from app.models import NotificationKind
        from app.services.opsflow_extras import notify
        targets = set()
        if conversation.assigned_to_id:
            targets.add(conversation.assigned_to_id)
        if managers or not targets:
            targets |= _manager_ids(conversation.company_id)
        for user_id in targets:
            notify(user_id, company_id=conversation.company_id,
                   kind=NotificationKind.WHATSAPP_AI, title=title,
                   body=body,
                   link_url=f"/whatsapp/{conversation.id}")
    except Exception:
        log.exception("whatsapp ai notify failed")


def _apply_intent(conversation, integration, intent, next_step):
    """Intent → lead stage (forward only, never WON/LOST/parked)
    + suggested next step on the conversation."""
    changed = conversation.ai_intent != intent
    conversation.ai_intent = intent
    conversation.ai_next_step = next_step or \
        _NEXT_STEP_AR.get(intent, "")
    if not integration.ai_update_lead_stage or not conversation.lead_id:
        return
    lead = conversation.lead
    target = _INTENT_STAGE.get(intent)
    if lead is None or not target:
        return
    current = lead.status.value if lead.status else "NEW_LEAD"
    if current not in _STAGE_ORDER or \
            _STAGE_ORDER.index(target) <= _STAGE_ORDER.index(current):
        return
    from app.models import LeadStatus
    from app.services.whatsapp_automation import _set_lead_stage
    if _set_lead_stage(lead, LeadStatus(target),
                       f"نية محادثة واتساب (رد ذكي): {intent}"):
        changed = True
    if changed and conversation.assigned_to_id:
        try:
            from app.models import LeadActivity, LeadActivityType
            db.session.add(LeadActivity(
                company_id=conversation.company_id,
                lead_id=conversation.lead_id,
                type=LeadActivityType.WHATSAPP,
                subject="نية محادثة واتساب والخطوة التالية",
                body=(f"النية: {intent} — الخطوة المقترحة: "
                      f"{conversation.ai_next_step}")[:1000],
                created_by_id=conversation.assigned_to_id))
        except Exception:
            log.exception("whatsapp ai lead activity failed")


# ─── Media: image understanding + voice hook ────────────────────
def transcribe_audio(message, runner=None):
    """🗓 Planned hook: Marsoud has no speech-to-text provider yet
    (Anthropic/DeepSeek text only). When one is configured this
    returns the transcript; today it returns None and voice notes
    hand off to a human instead of guessing."""
    return message.ai_transcript or None


def describe_image(message, company, integration, conversation,
                   runner=None):
    """Understand an inbound image through the existing provider
    when it supports vision (Anthropic image blocks, capped size/
    mime, private media only). Returns summary or None."""
    if message.ai_image_summary:
        return message.ai_image_summary
    if not message.media_path or \
            (message.media_mime or "") not in IMAGE_MIMES:
        return None
    from app.services.whatsapp_inbox import media_abs_path
    path = media_abs_path(message.media_path)
    if not path:
        return None
    try:
        with open(path, "rb") as fh:
            blob = fh.read(MAX_IMAGE_BYTES + 1)
    except OSError:
        return None
    if not blob or len(blob) > MAX_IMAGE_BYTES:
        return None
    if runner is None and AI_RUNNER is None:
        # Only Anthropic accepts image blocks in the current
        # provider layer; DeepSeek would silently drop them.
        from app.agent.base import whatsapp_persona
        if whatsapp_persona()["provider"] != "anthropic":
            return None
    content = [
        {"type": "image", "source": {
            "type": "base64", "media_type": message.media_mime,
            "data": base64.b64encode(blob).decode("ascii")}},
        {"type": "text", "text":
            "صِف صورة العميل باختصار بالعربية: ماذا يطلب أو يعرض؟ "
            "لا تقرأ أرقام بطاقات أو هويات إن ظهرت."}]
    text, _usage = _run_ai(
        messages=[{"role": "user", "content": content}],
        company_id=company.id,
        user_id=conversation.assigned_to_id,
        context=company_context(company, integration, conversation),
        runner=runner)
    summary = (text or "").strip()[:2000] or None
    if summary:
        message.ai_image_summary = summary
        db.session.commit()
    return summary


# ─── Core: one inbound message → draft / auto-send / handoff ────
def _new_draft(conversation, integration, inbound, status,
               mode=None, **kw):
    from app.models import WhatsAppAiDraft
    draft = WhatsAppAiDraft(
        company_id=conversation.company_id,
        conversation_id=conversation.id,
        integration_id=integration.id if integration else None,
        inbound_message_id=inbound.id if inbound else None,
        status=status, mode=mode or (integration.ai_mode
                                     if integration else "draft"),
        **kw)
    db.session.add(draft)
    db.session.flush()
    return draft


def _handoff(conversation, integration, inbound, reason, intent,
             sentiment, language, escalate=False):
    draft = _new_draft(
        conversation, integration, inbound, "handoff",
        language=language, intent=intent, sentiment=sentiment,
        next_step=_NEXT_STEP_AR.get(intent, ""),
        handoff_reason=reason)
    conversation.ai_state = "handoff"
    conversation.ai_paused_reason = reason
    conversation.ai_language = language
    conversation.ai_sentiment = sentiment
    conversation.ai_last_at = datetime.utcnow()
    _apply_intent(conversation, integration, intent, None)
    audit(conversation.company_id, "ai_handoff",
          integration_id=integration.id if integration else None,
          detail=f"conv#{conversation.id} {reason}")
    db.session.commit()
    _notify(conversation,
            "🤖 الرد الذكي حوّل محادثة واتساب لموظف"
            + (" — عميل غاضب، يحتاج مديرًا" if escalate else ""),
            f"{conversation.display_name}: {reason}",
            managers=escalate)
    return draft


def on_inbound(conversation, integration, company, message,
               opener=None, runner=None, now=None):
    """Smart-reply hook for one stored inbound message. Returns
    the WhatsAppAiDraft, or None when the AI is off/blocked (the
    caller then falls through to welcome/OOO). Never raises into
    webhook receiving — the caller also wraps it."""
    now = now or datetime.utcnow()
    if message is None or conversation is None or \
            integration is None or company is None:
        return None
    if block_reason(company, integration, conversation, now=now):
        return None
    from app.models import WhatsAppAiDraft
    existing = WhatsAppAiDraft.query.filter_by(
        company_id=company.id, inbound_message_id=message.id).first()
    if existing is not None:
        return existing  # webhook replay: never draft twice

    text = (message.ai_transcript or message.body
            or message.media_caption or "").strip()
    # Media without readable text: understand or hand off.
    if not text and message.msg_type == "audio":
        text = (transcribe_audio(message, runner=runner) or "").strip()
        if not text:
            return _handoff(
                conversation, integration, message,
                "رسالة صوتية — التفريغ الصوتي غير مفعّل بعد، "
                "اسمعها ورد بنفسك", "support", "neutral", "ar")
    if not text and message.msg_type == "image":
        summary = describe_image(message, company, integration,
                                 conversation, runner=runner)
        if summary:
            text = f"[صورة من العميل: {summary}]"
        else:
            return _handoff(
                conversation, integration, message,
                "صورة لم يستطع الرد الذكي فهمها — راجعها ورد بنفسك",
                "support", "neutral", "ar")
    if not text:
        return None

    language = detect_language(text)
    sentiment = detect_sentiment(text)
    message.ai_language = language
    reason, intent = handoff_boundary(integration, text)
    if reason:
        return _handoff(conversation, integration, message, reason,
                        intent, sentiment, language,
                        escalate=(sentiment == "angry"))
    if sentiment == "angry" and integration.ai_escalate_angry:
        return _handoff(
            conversation, integration, message,
            "العميل غاضب — صُعّدت المحادثة لمدير قبل تفاقم الشكوى",
            intent, sentiment, language, escalate=True)

    context = company_context(company, integration, conversation)
    try:
        raw, usage = _run_ai(
            messages=_history_messages(conversation, message),
            company_id=company.id,
            user_id=conversation.assigned_to_id,
            context=context, runner=runner)
    except Exception as exc:
        from app.services.quotas import QuotaBlockedError
        if isinstance(exc, QuotaBlockedError):
            draft = _new_draft(
                conversation, integration, message, "quota_blocked",
                language=language, intent=intent,
                sentiment=sentiment,
                handoff_reason="نفدت حصة توكنات الذكاء لهذا الشهر")
            conversation.ai_state = "paused"
            conversation.ai_paused_reason = \
                "نفدت حصة التوكنات — الرد الذكي متوقف حتى التجديد"
            conversation.ai_last_at = now
            audit(company.id, "ai_quota_blocked",
                  integration_id=integration.id,
                  detail=f"conv#{conversation.id}")
            db.session.commit()
            _notify(conversation,
                    "🤖 توقف الرد الذكي لنفاد حصة التوكنات",
                    "راجع باقة شركتك أو أكمل الرد يدويًا في "
                    f"محادثة {conversation.display_name}.",
                    managers=True)
            return draft
        log.exception("whatsapp ai turn failed")
        draft = _new_draft(
            conversation, integration, message, "failed",
            language=language, intent=intent, sentiment=sentiment,
            handoff_reason="تعذّر تجهيز رد ذكي — رد يدويًا")
        db.session.commit()
        return draft

    parsed = parse_ai_reply(raw, language, intent, sentiment)
    if parsed["handoff"] or not parsed["reply"]:
        return _handoff(
            conversation, integration, message,
            parsed["handoff_reason"]
            or "الرد الذكي غير متأكد — يحتاج موظفًا",
            parsed["intent"], parsed["sentiment"],
            parsed["language"],
            escalate=(parsed["sentiment"] == "angry"))
    if parsed["sentiment"] == "angry" and \
            integration.ai_escalate_angry:
        return _handoff(
            conversation, integration, message,
            "العميل غاضب — صُعّدت المحادثة لمدير قبل تفاقم الشكوى",
            parsed["intent"], "angry", parsed["language"],
            escalate=True)

    draft = _new_draft(
        conversation, integration, message, "draft",
        body=parsed["reply"], language=parsed["language"],
        intent=parsed["intent"], sentiment=parsed["sentiment"],
        next_step=parsed["next_step"],
        provider=usage.get("provider"), model=usage.get("model"),
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
        total_tokens=int(usage.get("input_tokens") or 0)
        + int(usage.get("output_tokens") or 0))
    conversation.ai_language = parsed["language"]
    conversation.ai_sentiment = parsed["sentiment"]
    conversation.ai_reply_count = \
        (conversation.ai_reply_count or 0) + 1
    conversation.ai_last_at = now
    _apply_intent(conversation, integration, parsed["intent"],
                  parsed["next_step"])
    audit(company.id, "ai_draft_created",
          integration_id=integration.id,
          detail=f"conv#{conversation.id} mode={integration.ai_mode}")
    db.session.commit()

    if integration.ai_mode == "auto":
        from app.services.whatsapp_inbox import window_state
        if window_state(conversation, now=now)["open"]:
            try:
                return approve_draft(draft, integration,
                                     actor_id=None,
                                     opener=opener, auto=True)
            except WhatsAppError as exc:
                # Kept as a draft for a human (test mode, guard…).
                draft.handoff_reason = str(exc)[:300]
                db.session.commit()
                _notify(conversation,
                        "🤖 مسودة رد ذكي بانتظار اعتمادك",
                        f"{conversation.display_name}: {exc}")
                return draft
        draft.handoff_reason = ("انتهت مهلة الـ24 ساعة — لم يُرسل "
                                "تلقائيًا، راجع المسودة أو قالبًا")
        db.session.commit()
    _notify(conversation, "🤖 مسودة رد ذكي بانتظار اعتمادك",
            f"{conversation.display_name}: "
            f"{(draft.body or '')[:160]}")
    return draft


# ─── Human decisions + instant switches ─────────────────────────
def approve_draft(draft, integration, actor_id=None, body=None,
                  opener=None, auto=False):
    """Approve (optionally edited) → send source="ai" inside the
    24h window only (send_text refuses outside it)."""
    from app.services.whatsapp_inbox import send_text
    if draft.status != "draft":
        raise WhatsAppError("هذه المسودة لم تعد بانتظار الاعتماد.")
    text = (body or draft.body or "").strip()
    if not text:
        raise WhatsAppError("اكتب نص الرد أولًا.")
    conversation = draft.conversation
    message = send_text(conversation, integration, text,
                        actor_id=actor_id,
                        opener=opener or GRAPH_OPENER,
                        source="ai", force=True)
    draft.body = text
    draft.status = "sent"
    draft.sent_message_id = message.id
    draft.decided_by_id = actor_id
    draft.decided_at = datetime.utcnow()
    audit(draft.company_id,
          "ai_auto_sent" if auto else "ai_draft_approved",
          integration_id=integration.id if integration else None,
          actor_id=actor_id, detail=f"conv#{conversation.id}")
    db.session.commit()
    return draft


def reject_draft(draft, actor_id=None):
    if draft.status != "draft":
        raise WhatsAppError("هذه المسودة لم تعد بانتظار الاعتماد.")
    draft.status = "rejected"
    draft.decided_by_id = actor_id
    draft.decided_at = datetime.utcnow()
    audit(draft.company_id, "ai_draft_rejected", actor_id=actor_id,
          detail=f"conv#{draft.conversation_id}")
    db.session.commit()
    return draft


def pause_conversation(conversation, actor_id=None,
                       reason="أوقفه موظف يدويًا", handoff=False):
    """Instant stop for one conversation + cancel pending drafts
    so nothing stale can be approved afterwards."""
    from app.models import WhatsAppAiDraft
    conversation.ai_state = "handoff" if handoff else "paused"
    conversation.ai_paused_reason = reason
    pending = WhatsAppAiDraft.query.filter_by(
        company_id=conversation.company_id,
        conversation_id=conversation.id, status="draft").all()
    for draft in pending:
        draft.status = "cancelled"
        draft.decided_by_id = actor_id
        draft.decided_at = datetime.utcnow()
    audit(conversation.company_id,
          "ai_handoff_manual" if handoff else "ai_paused",
          integration_id=conversation.integration_id,
          actor_id=actor_id, detail=f"conv#{conversation.id} {reason}")
    db.session.commit()
    return conversation


def resume_conversation(conversation, actor_id=None):
    conversation.ai_state = "on"
    conversation.ai_paused_reason = None
    audit(conversation.company_id, "ai_resumed",
          integration_id=conversation.integration_id,
          actor_id=actor_id, detail=f"conv#{conversation.id}")
    db.session.commit()
    return conversation


def note_manual_reply(conversation, actor_id=None):
    """Any manual staff reply = handoff: the AI stops in this
    conversation until a human turns it back on."""
    if conversation is None or conversation.ai_state == "handoff":
        return conversation
    return pause_conversation(
        conversation, actor_id=actor_id,
        reason="ردّ موظف بنفسه — المحادثة معه الآن", handoff=True)


def translate_message(message, conversation, integration, company,
                      target="ar", runner=None):
    """On-demand translation for staff (stored on the message)."""
    text = (message.ai_transcript or message.ai_image_summary
            or message.body or message.media_caption or "").strip()
    if not text:
        raise WhatsAppError("لا يوجد نص في هذه الرسالة لترجمته.")
    if message.ai_translation and \
            message.ai_translation_lang == target:
        return message.ai_translation
    target_name = {"ar": "العربية", "en": "English"}.get(
        target, target)
    raw, _usage = _run_ai(
        messages=[{"role": "user", "content":
                   f"ترجم النص التالي إلى {target_name} فقط، "
                   f"دون أي شرح:\n\n{text[:3000]}"}],
        company_id=company.id,
        user_id=conversation.assigned_to_id,
        context="ترجمة رسالة عميل واتساب لموظف الشركة.",
        runner=runner)
    translated = (raw or "").strip()
    if not translated:
        raise WhatsAppError("تعذّرت الترجمة الآن — حاول مجددًا.")
    message.ai_translation = translated[:4000]
    message.ai_translation_lang = target
    db.session.commit()
    return translated


# ─── Superadmin ─────────────────────────────────────────────────
def superadmin_ai_stats():
    from sqlalchemy import func
    from app.models import (Company, WhatsAppAiDraft,
                            WhatsAppAiKnowledge, WhatsAppIntegration,
                            WhatsAppMessage)
    by_status = dict(db.session.query(
        WhatsAppAiDraft.status, func.count(WhatsAppAiDraft.id)
    ).group_by(WhatsAppAiDraft.status).all())
    tokens = db.session.query(func.coalesce(
        func.sum(WhatsAppAiDraft.total_tokens), 0)).scalar() or 0
    per_company = []
    rows = db.session.query(
        WhatsAppAiDraft.company_id,
        func.count(WhatsAppAiDraft.id),
        func.coalesce(func.sum(WhatsAppAiDraft.total_tokens), 0),
    ).group_by(WhatsAppAiDraft.company_id).all()
    names = {c.id: c.name for c in Company.query.all()}
    for company_id, count, company_tokens in rows:
        per_company.append({
            "company_id": company_id,
            "company_name": names.get(company_id, f"#{company_id}"),
            "drafts": count, "tokens": int(company_tokens or 0)})
    per_company.sort(key=lambda r: -r["tokens"])
    return {
        "drafts_total": sum(by_status.values()),
        "by_status": by_status,
        "tokens_total": int(tokens),
        "ai_sent": WhatsAppMessage.query.filter_by(
            source="ai", direction="out").count(),
        "numbers_enabled": WhatsAppIntegration.query.filter_by(
            ai_enabled=True).count(),
        "knowledge_total": WhatsAppAiKnowledge.query.count(),
        "platform_disabled_companies": Company.query.filter_by(
            whatsapp_ai_superadmin_disabled=True).count(),
        "per_company": per_company[:20],
    }
