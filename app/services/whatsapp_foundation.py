"""MARSOUD-WHATSAPP-FOUNDATION-01 (Abdelhamid 2026-12-17) — batch 1:
foundation + receiving.

Signed Meta webhook processing (messages, delivery statuses, button
replies, Click-to-WhatsApp referrals), lead/customer matching with
auto-create-lead for unknown numbers (company can disable it),
opt-in/out log, block list + spam-flood guard, number-quality
alerts, retention cleanup, audit trail, superadmin overview.

No sending lives here (batch 2); the pre-existing template send in
services/whatsapp_sync.py reuses the guards below. Button *actions*
are batch 3 — batch 1 stores + links the press only.
"""
import hashlib
import hmac
import json
import logging
import re
from datetime import datetime, timedelta

from app import db

log = logging.getLogger("marsoud.whatsapp")

OPT_OUT_KEYWORDS = {
    "stop", "unsubscribe", "cancel", "إلغاء", "الغاء", "إيقاف",
    "ايقاف", "توقف", "لا ترسل", "لا ترسلوا", "احذفني",
}
OPT_IN_KEYWORDS = {
    "start", "subscribe", "اشتراك", "ابدأ", "ابدا", "فعّل", "فعل",
}
# Inbound flood guard: more than this from one number in the window
# auto-blocks it (spam) and stops lead creation / notifications.
FLOOD_MAX = 30
FLOOD_WINDOW_MINUTES = 10


class WhatsAppError(Exception):
    """Human-readable (Arabic) refusal."""


def audit(company_id, action, integration_id=None, actor_id=None,
          detail=None):
    from app.models import WhatsAppAuditEvent
    db.session.add(WhatsAppAuditEvent(
        company_id=company_id, integration_id=integration_id,
        actor_id=actor_id, action=action,
        detail=(detail or "")[:500] or None))


def verify_signature(integration, raw_body, header):
    """X-Hub-Signature-256 is mandatory: no app secret on file or a
    missing/mismatched signature refuses the webhook (never a silent
    accept — the Lead Ads webhook's optional check is NOT copied)."""
    secret = integration.get_app_secret() if integration else None
    if not secret or not header:
        return False
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"), raw_body or b"",
        hashlib.sha256).hexdigest()
    return hmac.compare_digest(header.strip(), expected)


def digits_only(raw):
    return re.sub(r"\D", "", str(raw or ""))


def _normalized(raw, default_cc):
    from app.services.whatsapp_sync import normalize_wa_phone
    return normalize_wa_phone(str(raw or ""), default_cc=default_cc)


def is_blocked(company_id, wa_id):
    from app.models import WhatsAppBlockedNumber
    return WhatsAppBlockedNumber.query.filter_by(
        company_id=company_id, wa_id=digits_only(wa_id)).first()


def is_opted_out(company_id, wa_id):
    from app.models import WhatsAppOptLog
    row = (WhatsAppOptLog.query.filter_by(
        company_id=company_id, wa_id=digits_only(wa_id))
        .order_by(WhatsAppOptLog.id.desc()).first())
    return bool(row and row.action == "opt_out")


def record_opt(company_id, wa_id, action, source="keyword",
               conversation=None, detail=None, actor_id=None):
    from app.models import WhatsAppOptLog
    wa_id = digits_only(wa_id)
    db.session.add(WhatsAppOptLog(
        company_id=company_id, wa_id=wa_id, action=action,
        source=source, detail=(detail or "")[:300] or None,
        actor_id=actor_id,
        conversation_id=conversation.id if conversation else None))
    if conversation is not None:
        conversation.opt_out_at = (datetime.utcnow()
                                   if action == "opt_out" else None)


def block_number(company_id, wa_id, reason=None, source="manual",
                 actor_id=None):
    from app.models import WhatsAppBlockedNumber, WhatsAppConversation
    wa_id = digits_only(wa_id)
    row = is_blocked(company_id, wa_id)
    if row is None:
        row = WhatsAppBlockedNumber(
            company_id=company_id, wa_id=wa_id,
            reason=(reason or "")[:300] or None, source=source,
            blocked_by_id=actor_id)
        db.session.add(row)
    for conv in WhatsAppConversation.query.filter_by(
            company_id=company_id, wa_id=wa_id).all():
        conv.is_blocked = True
    audit(company_id, "block_number", actor_id=actor_id,
          detail=f"{wa_id} ({source}) {reason or ''}".strip())
    return row


def unblock_number(company_id, wa_id, actor_id=None):
    from app.models import WhatsAppConversation
    wa_id = digits_only(wa_id)
    row = is_blocked(company_id, wa_id)
    if row is not None:
        db.session.delete(row)
    for conv in WhatsAppConversation.query.filter_by(
            company_id=company_id, wa_id=wa_id).all():
        conv.is_blocked = False
    audit(company_id, "unblock_number", actor_id=actor_id,
          detail=wa_id)
    return row is not None


def match_lead_customer(company_id, wa_id, default_cc="966"):
    """Exact normalized-phone match first, then last-9 tail (the Lead
    Ads webhook pattern). Company-scoped; soft-deleted leads skipped.
    Returns (lead, customer) — either may be None."""
    from app.models import Customer, Lead
    target = _normalized(wa_id, default_cc)
    if len(target) < 8:
        return None, None
    tail = target[-9:]

    def _pick(rows, phone_attr):
        exact = tail_match = None
        for row in rows:
            norm = _normalized(getattr(row, phone_attr), default_cc)
            if norm == target:
                exact = exact or row
            elif norm and norm[-9:] == tail:
                tail_match = tail_match or row
        return exact or tail_match

    # Stored phones may be formatted ("+966 555 000 222"), so strip
    # separators in SQL before the tail match (replace() exists on
    # both SQLite and Postgres).
    from sqlalchemy import func

    def _stripped(column):
        expr = column
        for ch in (" ", "-", "(", ")", "+"):
            expr = func.replace(expr, ch, "")
        return expr

    leads = (Lead.query.filter(
        Lead.company_id == company_id, Lead.deleted_at.is_(None),
        _stripped(Lead.phone).ilike(f"%{tail}%"))
        .order_by(Lead.id.desc()).limit(50).all())
    customers = (Customer.query.filter(
        Customer.company_id == company_id,
        _stripped(Customer.phone).ilike(f"%{tail}%"))
        .order_by(Customer.id.desc()).limit(50).all())
    return _pick(leads, "phone"), _pick(customers, "phone")


def resolve_assignee(integration):
    """Default assignee if still a member, else first manager-ish
    member, else any member. None when the company has no users."""
    from app.models.user import user_companies
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == integration.company_id)
    ).fetchall()
    if not rows:
        return None
    member_ids = [r.user_id for r in rows]
    if integration.default_assignee_id in member_ids:
        return integration.default_assignee_id
    for wanted in ("owner", "admin", "sales_manager", "ceo",
                   "sales_rep"):
        for r in rows:
            if r.role == wanted:
                return r.user_id
    return member_ids[0]


def _campaign_for(company_id, name, actor_id=None):
    if not name:
        return None
    from app.models import Campaign
    name = str(name).strip()[:150]
    row = Campaign.query.filter_by(company_id=company_id,
                                   name=name).first()
    if row is None:
        row = Campaign(company_id=company_id, name=name,
                       created_by_id=actor_id,
                       notes="أُنشئت تلقائيًا من إحالة إعلان واتساب")
        db.session.add(row)
        db.session.flush()
    return row


def create_lead_for(integration, wa_id, profile_name, body,
                    referral=None):
    """Unknown number → new lead (source WHATSAPP) + NEW_LEAD bell.
    Referral (ad/campaign) is linked via campaign + notes."""
    from app.models import Lead
    from app.services.numbering import next_number
    assignee_id = resolve_assignee(integration)
    if not assignee_id:
        return None
    referral = referral or {}
    campaign = _campaign_for(
        integration.company_id,
        referral.get("campaign") or referral.get("headline"),
        actor_id=assignee_id)
    notes_bits = []
    if referral:
        if referral.get("headline"):
            notes_bits.append(f"إعلان: {referral['headline']}")
        if referral.get("source_id"):
            notes_bits.append(f"معرّف الإعلان: {referral['source_id']}")
        if referral.get("cost") is not None:
            notes_bits.append(f"تكلفة الإحالة: {referral['cost']}")
        if referral.get("url"):
            notes_bits.append(str(referral["url"])[:300])
    lead = Lead(
        company_id=integration.company_id,
        number=next_number(integration.company_id, "LEAD"),
        client_name=(profile_name or f"عميل واتساب {wa_id}")[:150],
        phone=wa_id,
        service_needed=(body or "رسالة واتساب واردة")[:500],
        source="WHATSAPP",
        assigned_to_id=assignee_id,
        campaign_id=campaign.id if campaign else None,
        notes="\n".join(notes_bits) or None,
    )
    db.session.add(lead)
    db.session.flush()
    return lead


def _notify_inbound(integration, conversation, body, new_lead=None):
    """Internal bell only. New lead → NEW_LEAD (unified channel);
    otherwise WHATSAPP_MESSAGE to assignee/managers."""
    try:
        from app.services.opsflow_extras import notify
        if new_lead is not None:
            from app.services.leads_automation import notify_new_lead
            notify_new_lead(new_lead, channel="whatsapp")
            return
        recipients = []
        if conversation.assigned_to_id:
            recipients.append(conversation.assigned_to_id)
        elif conversation.lead is not None and \
                conversation.lead.assigned_to_id:
            recipients.append(conversation.lead.assigned_to_id)
        if not recipients:
            # MARSOUD-REALTIME-SPEED-01 — unassigned conversation:
            # alert EVERY whatsapp.view_all holder (owner/admin/ceo/
            # sales_manager), not one arbitrary member. Previously a
            # single resolve_assignee fallback (possibly a role with
            # no WhatsApp access) was the only person pinged.
            from app.models.user import user_companies
            rows = db.session.execute(
                user_companies.select().where(
                    user_companies.c.company_id
                    == integration.company_id,
                    user_companies.c.role.in_(
                        ("owner", "admin", "ceo",
                         "sales_manager")))).fetchall()
            recipients.extend(r.user_id for r in rows)
            if not recipients:
                uid = resolve_assignee(integration)
                if uid:
                    recipients.append(uid)
        for uid in dict.fromkeys(r for r in recipients if r):
            notify(uid, company_id=integration.company_id,
                   kind="WHATSAPP_MESSAGE",
                   title=f"رسالة واتساب جديدة: "
                         f"{conversation.display_name}",
                   body=(body or "")[:160],
                   link_url=f"/whatsapp/{conversation.id}")
    except Exception:
        log.exception("whatsapp inbound notify failed")


def _parse_referral(msg):
    ref = msg.get("referral") or {}
    if not ref:
        return None
    cost = ref.get("cost") or ref.get("ctwa_clid_cost")
    try:
        cost = float(cost) if cost is not None else None
    except (TypeError, ValueError):
        cost = None
    return {
        "source_id": str(ref.get("source_id") or "")[:80] or None,
        "source_type": str(ref.get("source_type") or "")[:40] or None,
        "headline": str(ref.get("headline") or "")[:300] or None,
        "body": str(ref.get("body") or "")[:1000] or None,
        "url": str(ref.get("source_url") or ref.get("url") or "")
               [:500] or None,
        "campaign": str(ref.get("campaign") or
                        ref.get("campaign_name") or "")[:200] or None,
        "cost": cost,
        "raw": ref,
    }


def _extract_body(msg):
    mtype = msg.get("type") or "text"
    body = button_id = button_title = media_id = media_mime = None
    caption = None
    if mtype == "text":
        body = (msg.get("text") or {}).get("body")
    elif mtype in ("image", "video", "document", "audio", "sticker",
                   "voice"):
        media = msg.get(mtype) or {}
        media_id = media.get("id")
        media_mime = media.get("mime_type")
        caption = media.get("caption")
        body = caption or (media.get("filename") if mtype == "document"
                           else None)
    elif mtype == "location":
        loc = msg.get("location") or {}
        body = (f"موقع: {loc.get('latitude')}, {loc.get('longitude')}"
                + (f" — {loc.get('name')}" if loc.get("name") else ""))
    elif mtype == "contacts":
        body = "جهة اتصال مشاركة"
    elif mtype == "button":
        btn = msg.get("button") or {}
        button_id = btn.get("payload")
        button_title = btn.get("text")
        body = button_title
    elif mtype == "interactive":
        inter = msg.get("interactive") or {}
        reply = (inter.get("button_reply") or inter.get("list_reply")
                 or {})
        button_id = reply.get("id")
        button_title = reply.get("title")
        body = button_title or inter.get("type")
        # MARSOUD-WHATSAPP-REPORTS-01 (batch 6): completed Flow.
        if inter.get("type") == "nfm_reply":
            button_id = "flow:response"
            body = "نموذج واتساب مكتمل"
        mtype = "interactive"
    elif mtype == "reaction":
        body = (msg.get("reaction") or {}).get("emoji")
    else:
        body = json.dumps(msg.get(mtype) or {}, ensure_ascii=False)[:500]
    return {"type": mtype, "body": body, "button_id": button_id,
            "button_title": button_title, "media_id": media_id,
            "media_mime": media_mime, "caption": caption}


def _get_or_create_conversation(integration, wa_id, profile_name):
    from app.models import WhatsAppConversation
    conv = WhatsAppConversation.query.filter_by(
        company_id=integration.company_id,
        integration_id=integration.id, wa_id=wa_id).first()
    created = conv is None
    if created:
        conv = WhatsAppConversation(
            company_id=integration.company_id,
            integration_id=integration.id, wa_id=wa_id,
            profile_name=profile_name)
        db.session.add(conv)
        db.session.flush()
    elif profile_name and not conv.profile_name:
        conv.profile_name = profile_name
    return conv, created


def _flood_exceeded(company_id, wa_id):
    from app.models import WhatsAppMessage
    since = datetime.utcnow() - timedelta(minutes=FLOOD_WINDOW_MINUTES)
    count = WhatsAppMessage.query.filter(
        WhatsAppMessage.company_id == company_id,
        WhatsAppMessage.direction == "in",
        WhatsAppMessage.created_at >= since,
    ).join(WhatsAppMessage.conversation).filter(
        WhatsAppMessage.conversation.has(wa_id=wa_id)).count()
    return count > FLOOD_MAX


def _handle_inbound_message(integration, value, msg, contacts):
    """One inbound message. Returns a small stats dict. Idempotent
    on wamid; blocked numbers are stored but never create leads or
    notifications."""
    from app.models import WhatsAppMessage
    company_id = integration.company_id
    wa_id = digits_only(msg.get("from"))
    wamid = msg.get("id")
    if not wa_id:
        return {"skipped": "no_from"}
    if wamid and WhatsAppMessage.query.filter_by(
            company_id=company_id, wamid=wamid).first():
        return {"duplicate": 1}
    profile_name = None
    for contact in contacts or []:
        if digits_only(contact.get("wa_id")) == wa_id:
            profile_name = ((contact.get("profile") or {})
                            .get("name") or "")[:150] or None
    extracted = _extract_body(msg)
    referral = _parse_referral(msg)
    conv, conv_created = _get_or_create_conversation(
        integration, wa_id, profile_name)
    blocked = is_blocked(company_id, wa_id) is not None
    conv.is_blocked = blocked
    now = datetime.utcnow()
    try:
        wa_ts = datetime.utcfromtimestamp(int(msg.get("timestamp")))
    except (TypeError, ValueError, OSError):
        wa_ts = None
    message = WhatsAppMessage(
        company_id=company_id, conversation_id=conv.id,
        integration_id=integration.id, direction="in", wamid=wamid,
        msg_type=extracted["type"], body=extracted["body"],
        media_id=extracted["media_id"],
        media_mime=extracted["media_mime"],
        media_caption=extracted["caption"],
        button_id=extracted["button_id"],
        button_title=extracted["button_title"],
        context_wamid=(msg.get("context") or {}).get("id"),
        status="received", status_at=now, source="webhook",
        referral_json=(json.dumps(referral["raw"], ensure_ascii=False)
                       if referral else None),
        raw_payload=json.dumps(msg, ensure_ascii=False)[:20000],
        wa_timestamp=wa_ts)
    db.session.add(message)
    conv.last_inbound_at = wa_ts or now
    conv.last_message_at = now
    conv.unread_count = (conv.unread_count or 0) + 1
    if conv.status == "resolved":
        conv.status = "open"
    if referral and conv.referral_at is None:
        conv.referral_source_id = referral["source_id"]
        conv.referral_source_type = referral["source_type"]
        conv.referral_headline = referral["headline"]
        conv.referral_body = referral["body"]
        conv.referral_url = referral["url"]
        conv.referral_campaign = referral["campaign"]
        conv.referral_cost = referral["cost"]
        conv.referral_at = now
    db.session.flush()

    stats = {"messages": 1, "conversation_id": conv.id}
    if blocked:
        stats["blocked"] = 1
        return stats
    if _flood_exceeded(company_id, wa_id):
        block_number(company_id, wa_id,
                     reason="رسائل كثيفة في وقت قصير (حماية سبام)",
                     source="spam_flood")
        stats["spam_blocked"] = 1
        return stats

    # Link to lead/customer (match on every message until linked, so
    # a lead created later by hand still joins the thread).
    new_lead = None
    if conv.lead_id is None and conv.customer_id is None:
        lead, customer = match_lead_customer(
            company_id, wa_id, integration.default_country_code)
        if customer is not None:
            conv.customer_id = customer.id
        if lead is not None:
            conv.lead_id = lead.id
            if conv.assigned_to_id is None:
                conv.assigned_to_id = lead.assigned_to_id
        elif customer is None and integration.auto_create_lead:
            new_lead = create_lead_for(
                integration, wa_id, profile_name, extracted["body"],
                referral=referral)
            if new_lead is not None:
                conv.lead_id = new_lead.id
                conv.assigned_to_id = new_lead.assigned_to_id
                stats["lead_created"] = new_lead.id
    elif referral and conv.lead_id and conv.lead is not None \
            and conv.lead.campaign_id is None:
        campaign = _campaign_for(
            company_id,
            referral.get("campaign") or referral.get("headline"))
        if campaign is not None:
            conv.lead.campaign_id = campaign.id

    # Opt-in/out keywords (exact short message, Arabic + English).
    text = (extracted["body"] or "").strip().lower()
    if text in OPT_OUT_KEYWORDS:
        record_opt(company_id, wa_id, "opt_out", source="keyword",
                   conversation=conv, detail=text)
        stats["opt_out"] = 1
    elif text in OPT_IN_KEYWORDS and is_opted_out(company_id, wa_id):
        record_opt(company_id, wa_id, "opt_in", source="keyword",
                   conversation=conv, detail=text)
        stats["opt_in"] = 1

    # Lead activity trail keeps first-response reporting honest.
    if conv.lead_id:
        try:
            from app.models import LeadActivity, LeadActivityType
            actor = (conv.assigned_to_id
                     or resolve_assignee(integration))
            if actor:
                db.session.add(LeadActivity(
                    company_id=company_id, lead_id=conv.lead_id,
                    type=LeadActivityType.WHATSAPP,
                    subject="رسالة واتساب واردة",
                    body=(extracted["body"] or "")[:1000],
                    created_by_id=actor))
        except Exception:
            log.exception("whatsapp lead activity failed")

    _notify_inbound(integration, conv, extracted["body"],
                    new_lead=new_lead)
    # MARSOUD-WHATSAPP-INBOX-01 (batch 2): SLA clock, source label,
    # welcome/department routing + out-of-hours reply. Automation
    # failures never break webhook receiving.
    try:
        from app.models import Company
        from app.services.whatsapp_inbox import (
            handle_inbound_automation, note_inbound_for_sla)
        note_inbound_for_sla(conv, integration, when=wa_ts or now)
        if not conv.source_label:
            conv.source_label = ("إعلان واتساب" if referral else
                                 "رسالة واردة")
        db.session.commit()
        handle_inbound_automation(
            conv, integration,
            db.session.get(Company, company_id),
            button_id=extracted["button_id"], message=message)
    except Exception:
        db.session.rollback()
        log.exception("whatsapp inbound automation failed")
    # MARSOUD-WHATSAPP-EXTERNAL-01 (batch 5): signed outbound
    # webhook to the external system owning this thread/number
    # (reply or button click). Never breaks receiving.
    try:
        from app.services.whatsapp_external import on_inbound_message
        on_inbound_message(conv, integration, message)
    except Exception:
        db.session.rollback()
        log.exception("whatsapp external inbound hook failed")
    # MARSOUD-WHATSAPP-REPORTS-01 (batch 6): unified identity,
    # CSAT button, catalog pick, Flow completion, broadcast
    # opt-out reaction. Never breaks receiving.
    try:
        from app.services import whatsapp_reports as _reports
        _reports.unify_conversation_identity(conv)
        if stats.get("opt_out"):
            _reports.note_broadcast_reaction(
                company_id, wa_id, "opted_out")
        _reports.handle_csat_reply(conv, message)
        _reports.handle_catalog_reply(conv, message)
        if (message.button_id or "") == "flow:response":
            _reports.handle_flow_response(conv, message, raw=msg)
    except Exception:
        db.session.rollback()
        log.exception("whatsapp reports inbound hook failed")
    return stats


def _handle_status(integration, status):
    """Delivery status for an outbound wamid (sent/delivered/read/
    failed). Unknown wamids are recorded as events only."""
    from app.models import WhatsAppMessage
    from app.models.whatsapp import MSG_STATUS_RANK
    wamid = status.get("id")
    new_status = (status.get("status") or "").lower()
    if not wamid or new_status not in MSG_STATUS_RANK:
        return {"skipped": "bad_status"}
    message = WhatsAppMessage.query.filter_by(
        company_id=integration.company_id, wamid=wamid).first()
    if message is None:
        return {"status_unknown_wamid": 1}
    if MSG_STATUS_RANK[new_status] >= MSG_STATUS_RANK.get(
            message.status, 0):
        message.status = new_status
        try:
            message.status_at = datetime.utcfromtimestamp(
                int(status.get("timestamp")))
        except (TypeError, ValueError, OSError):
            message.status_at = datetime.utcnow()
        errors = status.get("errors") or []
        if errors:
            err = errors[0] or {}
            message.error_code = str(err.get("code") or "")[:40] or None
            message.error_message = str(
                err.get("title") or err.get("message") or "")[:500] \
                or None
    # MARSOUD-WHATSAPP-EXTERNAL-01 (batch 5): delivery status to
    # the external system (signed, ledgered). Never breaks it.
    try:
        db.session.commit()
        from app.services.whatsapp_external import on_message_status
        on_message_status(message, integration)
    except Exception:
        db.session.rollback()
        log.exception("whatsapp external status hook failed")
    return {"statuses": 1}


def process_payload(integration, payload):
    """Process one verified Meta webhook payload for this number.
    Company isolation: the phone_number_id in the payload must match
    this integration when both are known."""
    from app.models import Company
    stats = {"messages": 0, "statuses": 0, "duplicates": 0}
    company = db.session.get(Company, integration.company_id)
    if company is not None and company.whatsapp_superadmin_disabled:
        return {"skipped": "superadmin_disabled"}
    integration.last_webhook_at = datetime.utcnow()
    for entry in (payload or {}).get("entry") or []:
        # WABA-level quality alerts arrive as entry changes too.
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            field = change.get("field") or ""
            metadata = value.get("metadata") or {}
            phone_id = metadata.get("phone_number_id")
            if phone_id and integration.phone_number_id and \
                    str(phone_id) != str(integration.phone_number_id):
                stats["skipped_other_number"] = \
                    stats.get("skipped_other_number", 0) + 1
                continue
            if field == "message_template_status_update":
                # MARSOUD-WHATSAPP-INBOX-01: approval status sync.
                from app.services.whatsapp_inbox import (
                    handle_template_status_webhook)
                handle_template_status_webhook(integration, value)
                stats["quality_events"] = \
                    stats.get("quality_events", 0) + 1
                continue
            if field in ("phone_number_quality_update",
                         "account_update"):
                _handle_quality_change(integration, field, value)
                stats["quality_events"] = \
                    stats.get("quality_events", 0) + 1
                continue
            contacts = value.get("contacts") or []
            for msg in value.get("messages") or []:
                result = _handle_inbound_message(
                    integration, value, msg, contacts)
                if result.get("duplicate"):
                    stats["duplicates"] += 1
                stats["messages"] += result.get("messages", 0)
                for key in ("lead_created", "opt_out", "opt_in",
                            "blocked", "spam_blocked"):
                    if result.get(key):
                        stats[key] = stats.get(key, 0) + 1
            for status in value.get("statuses") or []:
                result = _handle_status(integration, status)
                stats["statuses"] += result.get("statuses", 0)
    db.session.commit()
    return stats


def _handle_quality_change(integration, field, value):
    quality = (value.get("current_limit") or value.get("quality")
               or value.get("quality_rating") or "")
    # Meta sends e.g. {"event": "FLAGGED", "current_limit": "TIER_1K"}
    # and quality in separate fields across versions — accept both.
    tier = value.get("current_limit") or value.get("messaging_limit")
    rating = (value.get("quality_rating") or value.get("quality")
              or value.get("rating"))
    update_number_quality(integration, rating=rating, tier=tier,
                          source=f"webhook:{field}")


def update_number_quality(integration, rating=None, tier=None,
                          source="manual", actor_id=None):
    """Store number quality/limit; alert managers when it degrades
    to YELLOW/RED (bell only, deduped by change)."""
    old_rating = (integration.quality_rating or "").upper()
    changed = False
    if rating:
        rating = str(rating).upper()[:16]
        if rating != old_rating:
            integration.quality_rating = rating
            changed = True
    if tier:
        tier = str(tier).upper()[:24]
        if tier != (integration.messaging_limit_tier or ""):
            integration.messaging_limit_tier = tier
            changed = True
    integration.quality_checked_at = datetime.utcnow()
    if changed:
        audit(integration.company_id, "quality_update",
              integration_id=integration.id, actor_id=actor_id,
              detail=f"{source}: quality="
                     f"{integration.quality_rating} tier="
                     f"{integration.messaging_limit_tier}")
        new_rating = (integration.quality_rating or "").upper()
        if new_rating in ("YELLOW", "RED") and \
                new_rating != old_rating:
            _notify_quality(integration)
    return changed


def _notify_quality(integration):
    try:
        from app.models.user import user_companies
        from app.services.opsflow_extras import notify
        rows = db.session.execute(
            user_companies.select().where(
                user_companies.c.company_id == integration.company_id,
                user_companies.c.role.in_(
                    ("owner", "admin", "sales_manager", "ceo")))
        ).fetchall()
        for r in rows:
            notify(r.user_id, company_id=integration.company_id,
                   kind="WHATSAPP_QUALITY",
                   title=f"جودة رقم واتساب "
                         f"{integration.display_label}: "
                         f"{integration.quality_label_ar}",
                   body="راجع حالة الرقم في إعدادات واتساب قبل "
                        "الإرسال بكميات كبيرة.",
                   link_url="/settings/whatsapp/")
    except Exception:
        log.exception("whatsapp quality notify failed")


def fetch_number_quality(integration, opener=None):
    """Graph API read of quality/limit (user-triggered from settings;
    tests inject a fake opener — no real call in audits)."""
    token = integration.get_access_token()
    if not token or not integration.phone_number_id:
        raise WhatsAppError(
            "اربط الرقم أولًا (معرّف الرقم والتوكن) ثم حدّث الحالة.")
    url = (f"https://graph.facebook.com/v20.0/"
           f"{integration.phone_number_id}"
           f"?fields=quality_rating,messaging_limit_tier,"
           f"display_phone_number,verified_name")
    if opener is None:
        from urllib.request import Request, urlopen
        req = Request(url, headers={
            "Authorization": f"Bearer {token}"}, method="GET")
        opener = lambda: urlopen(req, timeout=12)  # noqa: E731
    try:
        with opener() as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise WhatsAppError(
            "تعذّر جلب حالة الرقم من Meta. تأكد من التوكن وحاول "
            f"مجددًا. ({str(exc)[:120]})")
    if data.get("display_phone_number"):
        integration.display_phone_number = str(
            data["display_phone_number"])[:32]
    update_number_quality(
        integration, rating=data.get("quality_rating"),
        tier=data.get("messaging_limit_tier"), source="graph_api")
    db.session.commit()
    return data


def send_guard(company_id, integration, wa_id):
    """DB-backed anti-spam checks shared by every send path.
    Returns a refusal reason string or None when sending is allowed."""
    from app.models import Company, WhatsAppMessage
    company = db.session.get(Company, company_id)
    if company is not None and company.whatsapp_superadmin_disabled:
        return "superadmin_disabled"
    wa_id = digits_only(wa_id)
    if is_blocked(company_id, wa_id):
        return "blocked_number"
    if is_opted_out(company_id, wa_id):
        return "opted_out"
    now = datetime.utcnow()
    per_minute = WhatsAppMessage.query.filter(
        WhatsAppMessage.company_id == company_id,
        WhatsAppMessage.direction == "out",
        WhatsAppMessage.created_at >= now - timedelta(minutes=1),
    ).count()
    if per_minute >= max(1, integration.max_per_minute or 10):
        return "rate_limit_guard"
    if integration.daily_limit:
        today = WhatsAppMessage.query.filter(
            WhatsAppMessage.company_id == company_id,
            WhatsAppMessage.direction == "out",
            WhatsAppMessage.created_at >= now - timedelta(days=1),
        ).count()
        if today >= integration.daily_limit:
            return "daily_limit_guard"
    return None


def cleanup_retention(now=None):
    """Cron: delete messages/conversations older than each number's
    retention (default 24 months, company-tunable) and webhook
    events older than 30 days. Opt logs are consent evidence and
    are kept."""
    from app.models import (WhatsAppConversation, WhatsAppIntegration,
                            WhatsAppMessage, WhatsAppWebhookEvent)
    now = now or datetime.utcnow()
    deleted = {"messages": 0, "conversations": 0, "events": 0}
    for integration in WhatsAppIntegration.query.all():
        months = max(1, integration.retention_months or 24)
        cutoff = now - timedelta(days=30 * months)
        old_convs = WhatsAppConversation.query.filter(
            WhatsAppConversation.company_id == integration.company_id,
            WhatsAppConversation.integration_id == integration.id,
            WhatsAppConversation.last_message_at.isnot(None),
            WhatsAppConversation.last_message_at < cutoff).all()
        for conv in old_convs:
            deleted["messages"] += WhatsAppMessage.query.filter_by(
                conversation_id=conv.id).delete(
                    synchronize_session=False)
            # Opt logs are consent evidence: keep them, unlink only.
            from app.models import WhatsAppOptLog
            WhatsAppOptLog.query.filter_by(
                conversation_id=conv.id).update(
                    {"conversation_id": None},
                    synchronize_session=False)
            db.session.delete(conv)
            deleted["conversations"] += 1
    deleted["events"] = WhatsAppWebhookEvent.query.filter(
        WhatsAppWebhookEvent.created_at < now - timedelta(days=30)
    ).delete(synchronize_session=False)
    db.session.commit()
    return deleted


def superadmin_overview():
    """Cross-company view for /admin/whatsapp (no secrets, ever)."""
    from app.models import (Company, WhatsAppConversation,
                            WhatsAppIntegration, WhatsAppMessage)
    rows = []
    for company in Company.query.order_by(Company.id).all():
        integrations = WhatsAppIntegration.for_company(company.id)
        inbound = WhatsAppMessage.query.filter_by(
            company_id=company.id, direction="in").count()
        outbound = WhatsAppMessage.query.filter_by(
            company_id=company.id, direction="out").count()
        failed = WhatsAppMessage.query.filter_by(
            company_id=company.id, direction="out",
            status="failed").count()
        rows.append({
            "company": company,
            "integrations": integrations,
            "connected": sum(1 for i in integrations if i.is_ready),
            "conversations": WhatsAppConversation.query.filter_by(
                company_id=company.id).count(),
            "inbound": inbound, "outbound": outbound,
            "failed": failed,
            "superadmin_disabled":
                bool(company.whatsapp_superadmin_disabled),
        })
    return rows
