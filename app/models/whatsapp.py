"""MARSOUD-WHATSAPP-FOUNDATION-01 (Abdelhamid 2026-12-17) — batch 1
foundation tables: conversations, messages, webhook events,
opt-in/out log, blocked numbers, audit trail.

Every table is company-scoped + indexed. A conversation is unique
per (company, integration/number, customer wa_id) so the same
customer writing to two company numbers stays two threads (routing
by number/source_system later). Messages are idempotent on
(company, wamid). Button replies are stored + linked here; acting
on them is batch 3.
"""
from datetime import datetime

from app import db

CONV_OPEN = "open"
CONV_PENDING = "pending"
CONV_RESOLVED = "resolved"
CONV_STATUS_LABELS_AR = {
    CONV_OPEN: "مفتوحة",
    CONV_PENDING: "بانتظار العميل",
    CONV_RESOLVED: "مغلقة",
}
CONV_STATUS_BADGES = {
    CONV_OPEN: "badge-green",
    CONV_PENDING: "badge-amber",
    CONV_RESOLVED: "badge-gray",
}

MSG_IN = "in"
MSG_OUT = "out"
MSG_STATUS_LABELS_AR = {
    "received": "وصلت",
    "queued": "في الانتظار",
    "sent": "أُرسلت",
    "delivered": "وصلت للعميل",
    "read": "قرأها العميل",
    "failed": "فشل الإرسال",
}
# Delivery-status rank: a late "sent" must never downgrade "read".
MSG_STATUS_RANK = {"queued": 0, "sent": 1, "delivered": 2,
                   "read": 3, "failed": 4, "received": 1}

OPT_IN = "opt_in"
OPT_OUT = "opt_out"


class WhatsAppConversation(db.Model):
    __tablename__ = "whatsapp_conversations"
    __table_args__ = (
        db.UniqueConstraint("company_id", "integration_id", "wa_id",
                            name="uq_wa_conv_company_number_customer"),
    )

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    wa_id = db.Column(db.String(32), nullable=False, index=True)
    profile_name = db.Column(db.String(150), nullable=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"),
                        nullable=True, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=True, index=True)
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                               nullable=True, index=True)
    status = db.Column(db.String(20), default=CONV_OPEN,
                       nullable=False, index=True)
    # Click-to-WhatsApp ad attribution from the first message.
    referral_source_id = db.Column(db.String(80), nullable=True)
    referral_source_type = db.Column(db.String(40), nullable=True)
    referral_headline = db.Column(db.String(300), nullable=True)
    referral_body = db.Column(db.Text, nullable=True)
    referral_url = db.Column(db.Text, nullable=True)
    referral_campaign = db.Column(db.String(200), nullable=True)
    referral_cost = db.Column(db.Numeric(15, 2), nullable=True)
    referral_at = db.Column(db.DateTime, nullable=True)
    last_inbound_at = db.Column(db.DateTime, nullable=True)
    last_message_at = db.Column(db.DateTime, nullable=True,
                                index=True)
    unread_count = db.Column(db.Integer, default=0, nullable=False)
    opt_out_at = db.Column(db.DateTime, nullable=True)
    # MARSOUD-WHATSAPP-INBOX-01 (batch 2)
    tags_json = db.Column(db.Text, nullable=True)
    department = db.Column(db.String(80), nullable=True, index=True)
    source_label = db.Column(db.String(80), nullable=True, index=True)
    first_inbound_at = db.Column(db.DateTime, nullable=True)
    first_response_at = db.Column(db.DateTime, nullable=True)
    sla_due_at = db.Column(db.DateTime, nullable=True, index=True)
    sla_escalated_at = db.Column(db.DateTime, nullable=True)
    typing_user_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                               nullable=True)
    typing_until = db.Column(db.DateTime, nullable=True)
    lock_user_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                             nullable=True)
    lock_until = db.Column(db.DateTime, nullable=True)
    welcome_sent_at = db.Column(db.DateTime, nullable=True)
    ooo_sent_at = db.Column(db.DateTime, nullable=True)
    is_blocked = db.Column(db.Boolean, default=False, nullable=False)
    # MARSOUD-WHATSAPP-AI-01 (batch 4): smart-reply state for THIS
    # conversation. Any manual staff reply flips it to "handoff"
    # (AI stops until a human turns it back on); the instant
    # pause/resume button flips on/paused. Language/intent/
    # sentiment/next-step are the AI's latest read of the customer.
    ai_state = db.Column(db.String(12), default="on",
                         nullable=False, index=True)  # on/paused/handoff
    ai_paused_reason = db.Column(db.String(200), nullable=True)
    ai_language = db.Column(db.String(8), nullable=True)
    ai_intent = db.Column(db.String(40), nullable=True)
    ai_sentiment = db.Column(db.String(16), nullable=True)
    ai_next_step = db.Column(db.String(500), nullable=True)
    ai_reply_count = db.Column(db.Integer, default=0, nullable=False)
    ai_last_at = db.Column(db.DateTime, nullable=True)
    # MARSOUD-WHATSAPP-EXTERNAL-01 (batch 5): which external system
    # this thread belongs to (source tag) + that system's own
    # customer id, so the thread is findable from both sides.
    external_system_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_external_systems.id"),
        nullable=True, index=True)
    external_customer_id = db.Column(db.String(120), nullable=True,
                                     index=True)
    # MARSOUD-WHATSAPP-REPORTS-01 (batch 6): unified identity
    # profile, SLA breach-risk warning dedup, close timestamp
    # (CSAT cycle key).
    identity_profile_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_identity_profiles.id"),
        nullable=True, index=True)
    sla_risk_notified_at = db.Column(db.DateTime, nullable=True)
    closed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    lead = db.relationship("Lead", foreign_keys=[lead_id])
    customer = db.relationship("Customer", foreign_keys=[customer_id])
    integration = db.relationship("WhatsAppIntegration",
                                  foreign_keys=[integration_id])

    @property
    def status_label_ar(self):
        return CONV_STATUS_LABELS_AR.get(self.status, self.status)

    @property
    def status_badge_class(self):
        return CONV_STATUS_BADGES.get(self.status, "badge-gray")

    @property
    def tags(self):
        import json as _json
        try:
            return _json.loads(self.tags_json or "[]") or []
        except (ValueError, TypeError):
            return []

    @tags.setter
    def tags(self, value):
        import json as _json
        clean = []
        for tag in value or []:
            tag = str(tag).strip()[:40]
            if tag and tag not in clean:
                clean.append(tag)
        self.tags_json = _json.dumps(clean[:20], ensure_ascii=False)

    @property
    def ai_state_label_ar(self):
        return AI_STATE_LABELS_AR.get(self.ai_state or "on", "")

    @property
    def display_name(self):
        if self.customer is not None:
            return self.customer.name
        if self.lead is not None:
            return self.lead.client_name
        return self.profile_name or self.wa_id


class WhatsAppMessage(db.Model):
    __tablename__ = "whatsapp_messages"
    __table_args__ = (
        db.UniqueConstraint("company_id", "wamid",
                            name="uq_wa_msg_company_wamid"),
    )

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer,
        db.ForeignKey("whatsapp_conversations.id", ondelete="CASCADE"),
        nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    direction = db.Column(db.String(3), nullable=False, index=True)
    wamid = db.Column(db.String(120), nullable=True, index=True)
    msg_type = db.Column(db.String(30), default="text",
                         nullable=False)
    body = db.Column(db.Text, nullable=True)
    media_id = db.Column(db.String(120), nullable=True)
    media_mime = db.Column(db.String(80), nullable=True)
    media_caption = db.Column(db.Text, nullable=True)
    template_name = db.Column(db.String(120), nullable=True)
    template_params_json = db.Column(db.Text, nullable=True)
    # Private media storage (batch 2): relative path under the app
    # instance dir, never a public static URL.
    media_path = db.Column(db.String(300), nullable=True)
    media_filename = db.Column(db.String(200), nullable=True)
    media_size = db.Column(db.Integer, nullable=True)
    # Button / list reply payload (stored + linked; actions = batch 3)
    button_id = db.Column(db.String(200), nullable=True)
    button_title = db.Column(db.String(300), nullable=True)
    context_wamid = db.Column(db.String(120), nullable=True)
    status = db.Column(db.String(20), default="received",
                       nullable=False, index=True)
    status_at = db.Column(db.DateTime, nullable=True)
    error_code = db.Column(db.String(40), nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    # manual / ai / followup / system / webhook / external / widget
    source = db.Column(db.String(20), default="webhook",
                       nullable=False)
    # MARSOUD-WHATSAPP-EXTERNAL-01 (batch 5)
    external_system_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_external_systems.id"),
        nullable=True, index=True)
    sent_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                           nullable=True)
    referral_json = db.Column(db.Text, nullable=True)
    # MARSOUD-WHATSAPP-AI-01 (batch 4): voice transcript / image
    # understanding / on-demand staff translation. Audio has no
    # speech provider in Marsoud yet — the transcript column is the
    # documented hook (services/whatsapp_ai.transcribe_audio);
    # until it lands, voice notes hand off to a human.
    ai_transcript = db.Column(db.Text, nullable=True)
    ai_image_summary = db.Column(db.Text, nullable=True)
    ai_language = db.Column(db.String(8), nullable=True)
    ai_translation = db.Column(db.Text, nullable=True)
    ai_translation_lang = db.Column(db.String(8), nullable=True)
    raw_payload = db.Column(db.Text, nullable=True)
    wa_timestamp = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)

    conversation = db.relationship(
        "WhatsAppConversation",
        backref=db.backref("messages", lazy="dynamic",
                           order_by="WhatsAppMessage.id"))

    @property
    def status_label_ar(self):
        return MSG_STATUS_LABELS_AR.get(self.status, self.status)


class WhatsAppWebhookEvent(db.Model):
    """Raw inbound event log — replay/audit without losing payloads
    on a processing error. Pruned by retention cleanup (30 days)."""
    __tablename__ = "whatsapp_webhook_events"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=True, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    event_type = db.Column(db.String(60), nullable=True, index=True)
    payload = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), default="received",
                       nullable=False, index=True)
    error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
    processed_at = db.Column(db.DateTime, nullable=True)


class WhatsAppOptLog(db.Model):
    """Opt-in / opt-out with source + timestamp (consent evidence)."""
    __tablename__ = "whatsapp_opt_logs"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=True, index=True)
    wa_id = db.Column(db.String(32), nullable=False, index=True)
    action = db.Column(db.String(10), nullable=False)  # opt_in/out
    # keyword / button / manual / import / system
    source = db.Column(db.String(30), default="keyword",
                       nullable=False)
    detail = db.Column(db.String(300), nullable=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                         nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)


class WhatsAppBlockedNumber(db.Model):
    __tablename__ = "whatsapp_blocked_numbers"
    __table_args__ = (
        db.UniqueConstraint("company_id", "wa_id",
                            name="uq_wa_blocked_company_number"),
    )

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    wa_id = db.Column(db.String(32), nullable=False, index=True)
    reason = db.Column(db.String(300), nullable=True)
    # manual / spam_flood / superadmin
    source = db.Column(db.String(30), default="manual",
                       nullable=False)
    blocked_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)


class WhatsAppAuditEvent(db.Model):
    """Settings / secret / block / kill-switch audit trail. Never
    stores secret values — only that they changed."""
    __tablename__ = "whatsapp_audit_events"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=True, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                         nullable=True)
    action = db.Column(db.String(60), nullable=False, index=True)
    detail = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)


# ─── MARSOUD-WHATSAPP-INBOX-01 (Abdelhamid 2026-12-17) batch 2 ───
TEMPLATE_STATUS_LABELS_AR = {
    "APPROVED": "معتمد وجاهز للإرسال",
    "PENDING": "بانتظار اعتماد Meta",
    "REJECTED": "رفضته Meta — عدّله وحاول مجددًا",
    "PAUSED": "موقوف مؤقتًا من Meta",
    "DISABLED": "معطّل من Meta",
    "DRAFT": "مسودة محلية — لم تُقدَّم لاعتماد Meta بعد",
}
TEMPLATE_CATEGORY_LABELS_AR = {
    "UTILITY": "خدمة (متابعة طلب/فاتورة/موعد)",
    "MARKETING": "تسويق",
    "AUTHENTICATION": "رمز تحقق",
}


class WhatsAppTemplate(db.Model):
    """Meta message template mirrored per company/number: name,
    language, category, approval status, components (body/header/
    footer/buttons incl. quick-reply/URL/phone) and described
    variables. Created in Marsoud and submitted to Meta for
    approval, or synced down from Meta."""
    __tablename__ = "whatsapp_templates"
    __table_args__ = (
        db.UniqueConstraint("company_id", "integration_id", "name",
                            "language",
                            name="uq_wa_template_company_number_name_lang"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    meta_id = db.Column(db.String(80), nullable=True)
    name = db.Column(db.String(120), nullable=False, index=True)
    language = db.Column(db.String(16), default="ar", nullable=False)
    category = db.Column(db.String(24), default="UTILITY",
                         nullable=False)
    status = db.Column(db.String(24), default="DRAFT", nullable=False,
                       index=True)
    components_json = db.Column(db.Text, nullable=True)
    variables_json = db.Column(db.Text, nullable=True)
    rejected_reason = db.Column(db.String(500), nullable=True)
    source = db.Column(db.String(20), default="marsoud",
                       nullable=False)  # marsoud / meta / pack / starter
    # MARSOUD-WHATSAPP-STARTER-01: human title + «متى تستخدمه»
    # shown instead of the raw Meta name in the templates screen.
    title_ar = db.Column(db.String(120), nullable=True)
    usage_ar = db.Column(db.Text, nullable=True)
    last_synced_at = db.Column(db.DateTime, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    @property
    def status_label_ar(self):
        return TEMPLATE_STATUS_LABELS_AR.get(
            (self.status or "").upper(), "حالة غير معروفة بعد")

    @property
    def category_label_ar(self):
        return TEMPLATE_CATEGORY_LABELS_AR.get(
            (self.category or "").upper(), self.category or "")

    def components(self):
        import json as _json
        try:
            return _json.loads(self.components_json or "[]") or []
        except (ValueError, TypeError):
            return []

    def variables(self):
        import json as _json
        try:
            return _json.loads(self.variables_json or "[]") or []
        except (ValueError, TypeError):
            return []

    def body_text(self):
        for comp in self.components():
            if (comp.get("type") or "").upper() == "BODY":
                return comp.get("text") or ""
        return ""

    def buttons(self):
        for comp in self.components():
            if (comp.get("type") or "").upper() == "BUTTONS":
                return comp.get("buttons") or []
        return []


class WhatsAppSendQueue(db.Model):
    """Outbound send queue with retry + dead-letter. Every manual
    send lands here first; the worker (cron + immediate attempt)
    posts to Graph. After max attempts the row is dead-lettered
    and can be re-queued by hand from the inbox."""
    __tablename__ = "whatsapp_send_queue"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=True, index=True)
    message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=True, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    payload_json = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(16), default="queued",
                       nullable=False, index=True)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    max_attempts = db.Column(db.Integer, default=5, nullable=False)
    next_attempt_at = db.Column(db.DateTime, nullable=True,
                                index=True)
    last_error = db.Column(db.Text, nullable=True)
    error_code = db.Column(db.String(40), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)


class WhatsAppInternalNote(db.Model):
    """Staff-only note on a conversation (never sent to customer)."""
    __tablename__ = "whatsapp_internal_notes"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=False, index=True)
    body = db.Column(db.Text, nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                          nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)


class WhatsAppQuickReply(db.Model):
    """Company canned reply (رد جاهز) inserted into the composer."""
    __tablename__ = "whatsapp_quick_replies"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    body = db.Column(db.Text, nullable=False)
    department = db.Column(db.String(80), nullable=True)
    # MARSOUD-WHATSAPP-STARTER-01: marsoud / starter
    source = db.Column(db.String(20), default="marsoud",
                       nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)


# ─── MARSOUD-WHATSAPP-AUTOMATION-01 (Abdelhamid 2026-12-17) batch 3 ───
# Scheduled follow-ups + event automation rules/executions + button
# actions. Follow-ups send an APPROVED template (utility or
# marketing) at scheduled_at via cron; marketing needs a recorded
# opt-in, every send respects opt-out / company work hours+weekend /
# daily caps, and any customer reply cancels pending follow-ups.
FOLLOWUP_STATUS_LABELS_AR = {
    "scheduled": "مجدولة — ستُرسل في موعدها",
    "sent": "أُرسلت",
    "cancelled": "أُلغيت",
    "failed": "فشل الإرسال",
    "skipped": "تُخطّيت (لم تُرسل)",
}
FOLLOWUP_CANCEL_LABELS_AR = {
    "customer_reply": "ردّ العميل، فلا داعي للمتابعة",
    "opt_out": "العميل طلب إيقاف الرسائل",
    "manual": "أوقفها موظف يدويًا",
    "automation_off": "الأتمتة موقوفة عند الشركة",
    "platform_off": "الأتمتة موقوفة من إدارة المنصة",
    "marketing_no_optin": "رسالة تسويقية بلا موافقة مسجلة من العميل",
    "blocked": "الرقم محظور عند الشركة",
    "no_phone": "لا يوجد رقم هاتف صالح للعميل",
    "template_not_approved": "القالب غير معتمد من Meta",
}

EVENT_LABELS_AR = {
    "lead_created": "عميل محتمل جديد",
    "invoice_due": "فاتورة قرب استحقاقها",
    "invoice_overdue": "فاتورة تأخر سدادها",
    "payment_received": "استلام دفعة من عميل",
    "subscription_renewal": "قرب تجديد اشتراك/فاتورة متكررة",
    "sprint_delivered": "تسليم مرحلة في عقد",
    "sprint_accepted": "قبول العميل لمرحلة في عقد",
    "appointment_reminder": "قرب موعد/اجتماع مع عميل محتمل",
}
EVENT_DESCRIPTIONS_AR = {
    "lead_created": "عند إضافة عميل محتمل جديد برقم هاتف.",
    "invoice_due": "قبل تاريخ استحقاق الفاتورة بعدد أيام تختاره.",
    "invoice_overdue": "عندما تتأخر فاتورة عن تاريخ استحقاقها.",
    "payment_received": "عند تسجيل دفعة على فاتورة عميل (تأكيد استلام).",
    "subscription_renewal": "قبل موعد الفاتورة المتكررة التالية بعدد أيام.",
    "sprint_delivered": "عند تسليم مرحلة عقد للعميل للمراجعة.",
    "sprint_accepted": "عند قبول مرحلة عقد.",
    "appointment_reminder": "قبل اجتماع العميل المحتمل بساعات تختارها.",
}

EXECUTION_STATUS_LABELS_AR = {
    "scheduled": "مجدولة للإرسال",
    "sent": "أُرسلت",
    "skipped": "تُخطّيت",
    "failed": "فشلت",
    "cancelled": "أُلغيت",
}

BUTTON_ACTION_LABELS_AR = {
    "accept": "قبول",
    "reject": "رفض",
    "call_request": "طلب مكالمة",
    "opt_out": "إيقاف الرسائل",
    "transfer": "تحويل لموظف",
}


class WhatsAppFollowup(db.Model):
    """One scheduled template send to a lead/customer/conversation.
    dedupe_key is unique per company: scheduling the same follow-up
    twice returns the existing row, never a second send."""
    __tablename__ = "whatsapp_followups"
    __table_args__ = (
        db.UniqueConstraint("company_id", "dedupe_key",
                            name="uq_wa_followup_company_dedupe"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=True, index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"),
                        nullable=True, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=True, index=True)
    template_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_templates.id"),
        nullable=False, index=True)
    # Param templates: literal text or {placeholder} resolved fresh
    # at send time from context_json ids (balance etc. stay current).
    params_json = db.Column(db.Text, nullable=True)
    context_json = db.Column(db.Text, nullable=True)
    category = db.Column(db.String(24), default="UTILITY",
                         nullable=False)
    scheduled_at = db.Column(db.DateTime, nullable=False, index=True)
    status = db.Column(db.String(16), default="scheduled",
                       nullable=False, index=True)
    dedupe_key = db.Column(db.String(200), nullable=False)
    # manual / rule / payment_confirmation
    source = db.Column(db.String(30), default="manual",
                       nullable=False)
    rule_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_automation_rules.id"),
        nullable=True, index=True)
    respect_work_hours = db.Column(db.Boolean, default=True,
                                   nullable=False)
    cancel_reason = db.Column(db.String(60), nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    sent_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    template = db.relationship("WhatsAppTemplate")
    conversation = db.relationship("WhatsAppConversation")
    lead = db.relationship("Lead", foreign_keys=[lead_id])
    customer = db.relationship("Customer", foreign_keys=[customer_id])

    @property
    def status_label_ar(self):
        label = FOLLOWUP_STATUS_LABELS_AR.get(self.status,
                                              self.status)
        if self.cancel_reason:
            reason = FOLLOWUP_CANCEL_LABELS_AR.get(
                self.cancel_reason, self.cancel_reason)
            label = f"{label} — {reason}"
        return label

    @property
    def recipient_label(self):
        if self.customer is not None:
            return self.customer.name
        if self.lead is not None:
            return self.lead.client_name
        if self.conversation is not None:
            return self.conversation.display_name
        return "—"

    def params(self):
        import json as _json
        try:
            return _json.loads(self.params_json or "[]") or []
        except (ValueError, TypeError):
            return []

    def context(self):
        import json as _json
        try:
            return _json.loads(self.context_json or "{}") or {}
        except (ValueError, TypeError):
            return {}


class WhatsAppAutomationRule(db.Model):
    """Company rule: event → (simple condition) → delay → approved
    template with buttons. One primary action in the UI; condition
    + param mapping live in the folded advanced section."""
    __tablename__ = "whatsapp_automation_rules"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    name = db.Column(db.String(150), nullable=False)
    event_type = db.Column(db.String(40), nullable=False, index=True)
    template_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_templates.id"),
        nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    delay_minutes = db.Column(db.Integer, default=0, nullable=False)
    # {min_amount, max_amount, source, days_before, hours_before}
    condition_json = db.Column(db.Text, nullable=True)
    # Optional param templates with {placeholder}; empty = auto.
    params_json = db.Column(db.Text, nullable=True)
    respect_work_hours = db.Column(db.Boolean, default=True,
                                   nullable=False)
    is_enabled = db.Column(db.Boolean, default=True, nullable=False,
                           index=True)
    # MARSOUD-WHATSAPP-STARTER-01: marsoud / starter (examples,
    # seeded disabled)
    source = db.Column(db.String(20), default="marsoud",
                       nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    last_triggered_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    template = db.relationship("WhatsAppTemplate")

    @property
    def event_label_ar(self):
        return EVENT_LABELS_AR.get(self.event_type, self.event_type)

    def condition(self):
        import json as _json
        try:
            return _json.loads(self.condition_json or "{}") or {}
        except (ValueError, TypeError):
            return {}

    def params(self):
        import json as _json
        try:
            return _json.loads(self.params_json or "[]") or []
        except (ValueError, TypeError):
            return []


class WhatsAppAutomationExecution(db.Model):
    """Execution ledger: every rule firing (or skip/failure) once,
    deduped per company — the audit trail behind the rules screen
    and the superadmin view."""
    __tablename__ = "whatsapp_automation_executions"
    __table_args__ = (
        db.UniqueConstraint("company_id", "dedupe_key",
                            name="uq_wa_exec_company_dedupe"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    rule_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_automation_rules.id"),
        nullable=True, index=True)
    event_type = db.Column(db.String(40), nullable=False, index=True)
    dedupe_key = db.Column(db.String(220), nullable=False)
    status = db.Column(db.String(16), default="scheduled",
                       nullable=False, index=True)
    followup_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_followups.id"),
        nullable=True, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=True, index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"),
                        nullable=True, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=True, index=True)
    context_json = db.Column(db.Text, nullable=True)
    detail = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
    executed_at = db.Column(db.DateTime, nullable=True)

    rule = db.relationship("WhatsAppAutomationRule")
    followup = db.relationship("WhatsAppFollowup")

    @property
    def status_label_ar(self):
        return EXECUTION_STATUS_LABELS_AR.get(self.status,
                                              self.status)

    @property
    def event_label_ar(self):
        return EVENT_LABELS_AR.get(self.event_type, self.event_type)


class WhatsAppButtonAction(db.Model):
    """A quick-reply button press acted on (accept / reject / call
    request / opt-out / transfer to staff), linked to conversation
    + lead/customer + optional context (invoice/sprint/quote). One
    row per inbound message: replaying the webhook never re-acts."""
    __tablename__ = "whatsapp_button_actions"
    __table_args__ = (
        db.UniqueConstraint("company_id", "message_id",
                            name="uq_wa_button_company_message"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=False, index=True)
    message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=False, index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"),
                        nullable=True, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=True, index=True)
    action = db.Column(db.String(30), nullable=False, index=True)
    button_id = db.Column(db.String(200), nullable=True)
    button_title = db.Column(db.String(300), nullable=True)
    context_type = db.Column(db.String(30), nullable=True)
    context_id = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(16), default="done",
                       nullable=False)
    detail = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)

    @property
    def action_label_ar(self):
        return BUTTON_ACTION_LABELS_AR.get(self.action, self.action)


# ─── MARSOUD-WHATSAPP-AI-01 (Abdelhamid 2026-12-17) batch 4 ───
# Smart reply: per-company text knowledge base + AI drafts that a
# human approves (default) or that auto-send inside the 24h window.
# Every AI action is a draft row first, so usage/handoff/quota stops
# are auditable and superadmin can count tokens per company.
AI_STATE_LABELS_AR = {
    "on": "الرد الذكي يعمل في هذه المحادثة",
    "paused": "الرد الذكي موقوف مؤقتًا في هذه المحادثة",
    "handoff": "المحادثة مع موظف — الرد الذكي متوقف حتى تُعيده",
}
AI_DRAFT_STATUS_LABELS_AR = {
    "draft": "مسودة بانتظار اعتمادك — لم تُرسل للعميل",
    "sent": "أُرسلت للعميل",
    "rejected": "رفضها موظف — لم تُرسل",
    "cancelled": "أُلغيت (ردّ موظف بنفسه أو أُوقف الذكاء)",
    "handoff": "حوّلت لموظف بدل الرد الذكي",
    "quota_blocked": "توقف الرد الذكي لنفاد حصة التوكنات",
    "failed": "تعذّر تجهيز الرد الذكي",
}
AI_INTENT_LABELS_AR = {
    "interest": "مهتم ويسأل",
    "price_question": "يسأل عن السعر",
    "price_objection": "اعتراض على السعر",
    "ready_to_buy": "جاهز للشراء/البدء",
    "meeting": "يريد موعدًا/اجتماعًا",
    "support": "يحتاج دعمًا",
    "complaint": "شكوى",
    "human_request": "طلب موظفًا",
    "other": "أخرى",
}
AI_SENTIMENT_LABELS_AR = {
    "positive": "راضٍ",
    "neutral": "عادي",
    "negative": "غير راضٍ",
    "angry": "غاضب — يحتاج تدخل مدير",
}
AI_LANGUAGE_LABELS_AR = {
    "ar": "العربية", "en": "English", "fr": "Français",
    "es": "Español", "de": "Deutsch", "ur": "اردو",
}


class WhatsAppAiKnowledge(db.Model):
    """One text knowledge entry the smart reply may quote from.

    Scoped to the company, optionally to one number
    (integration_id) and to a source_system so a later external
    system serving its own number gets its own knowledge — the
    same routing field the integration already carries. Entries
    from another company/source are never read."""
    __tablename__ = "whatsapp_ai_knowledge"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    source_system = db.Column(db.String(40), default="marsoud",
                              nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    is_enabled = db.Column(db.Boolean, default=True, nullable=False,
                           index=True)
    # MARSOUD-WHATSAPP-STARTER-01: marsoud / starter (seeded
    # disabled until edited)
    source = db.Column(db.String(20), default="marsoud",
                       nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)


class WhatsAppAiDraft(db.Model):
    """One smart-reply attempt for one inbound message (unique per
    company+inbound message: webhook replay never drafts twice).

    status=draft is the human-approval queue; approving sends it
    as a WhatsAppMessage with source="ai". handoff/quota_blocked/
    failed rows carry the reason instead of a body."""
    __tablename__ = "whatsapp_ai_drafts"
    __table_args__ = (
        db.UniqueConstraint("company_id", "inbound_message_id",
                            name="uq_wa_ai_draft_company_inbound"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    inbound_message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=True, index=True)
    body = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(16), default="draft",
                       nullable=False, index=True)
    mode = db.Column(db.String(10), default="draft", nullable=False)
    language = db.Column(db.String(8), nullable=True)
    intent = db.Column(db.String(40), nullable=True)
    sentiment = db.Column(db.String(16), nullable=True)
    next_step = db.Column(db.String(500), nullable=True)
    handoff_reason = db.Column(db.String(300), nullable=True)
    provider = db.Column(db.String(20), nullable=True)
    model = db.Column(db.String(80), nullable=True)
    input_tokens = db.Column(db.Integer, default=0, nullable=False)
    output_tokens = db.Column(db.Integer, default=0, nullable=False)
    total_tokens = db.Column(db.Integer, default=0, nullable=False)
    sent_message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=True)
    decided_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    decided_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)

    conversation = db.relationship("WhatsAppConversation")

    @property
    def status_label_ar(self):
        return AI_DRAFT_STATUS_LABELS_AR.get(self.status, self.status)

    @property
    def intent_label_ar(self):
        return AI_INTENT_LABELS_AR.get(self.intent or "", "")

    @property
    def sentiment_label_ar(self):
        return AI_SENTIMENT_LABELS_AR.get(self.sentiment or "", "")


# ─── MARSOUD-WHATSAPP-EXTERNAL-01 (Abdelhamid 2026-12-17) ───────
# Batch 5: external systems + embeddable widget. A company registers
# its own other system (CRM/shop/booking…); that system talks to
# Marsoud with scoped API keys (hash only, shown once), receives
# HMAC-signed outbound webhooks, links its customer ids to
# leads/customers/conversations, and embeds the inbox widget with a
# short-lived signed token so staff reply without opening Marsoud.
EXT_SCOPE_LABELS_AR = {
    "whatsapp:read": "قراءة المحادثات",
    "whatsapp:send": "إرسال رسائل وبدء محادثات",
    "whatsapp:events": "استقبال أحداث (ردود العملاء وضغطات الأزرار)",
}
EXT_EVENT_STATUS_LABELS_AR = {
    "pending": "بانتظار الإرسال",
    "sent": "وصل للنظام الخارجي",
    "failed": "فشل — ستُعاد المحاولة",
    "dead": "توقف بعد محاولات كثيرة",
}


class WhatsAppExternalSystem(db.Model):
    """One external system registered by ONE company. ``source_key``
    is the routing slug: a WhatsApp number whose
    ``source_system`` equals it serves this system (batch 1 field),
    unless ``integration_id`` pins a number explicitly."""
    __tablename__ = "whatsapp_external_systems"
    __table_args__ = (
        db.UniqueConstraint("company_id", "source_key",
                            name="uq_wa_ext_system_company_key"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    source_key = db.Column(db.String(40), nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    webhook_url = db.Column(db.String(500), nullable=True)
    # Signing secret: encrypted at rest (services/crypto), shown
    # once at create/rotate, never listed again.
    webhook_secret_enc = db.Column(db.LargeBinary, nullable=True)
    # Domains allowed to frame the widget (CSV of origins/hosts).
    allowed_origins = db.Column(db.Text, nullable=True)
    is_enabled = db.Column(db.Boolean, default=True, nullable=False,
                           index=True)
    rate_limit_per_minute = db.Column(db.Integer, default=60,
                                      nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    integration = db.relationship("WhatsAppIntegration",
                                  foreign_keys=[integration_id])

    def set_webhook_secret(self, plain):
        from app.services.crypto import encrypt
        self.webhook_secret_enc = encrypt(plain) or None

    def get_webhook_secret(self):
        from app.services.crypto import decrypt
        if self.webhook_secret_enc:
            return decrypt(self.webhook_secret_enc)
        return None

    @property
    def has_webhook_secret(self):
        return bool(self.webhook_secret_enc)

    @property
    def status_label_ar(self):
        return "يعمل" if self.is_enabled else "موقوف"

    @property
    def status_badge_class(self):
        return "badge-green" if self.is_enabled else "badge-gray"

    def origins_list(self):
        out = []
        for raw in (self.allowed_origins or "").replace(
                "\n", ",").split(","):
            item = raw.strip().rstrip("/")
            if item and item not in out:
                out.append(item)
        return out


class WhatsAppExternalApiKey(db.Model):
    """Scoped API key for an external system. Only the SHA-256 hash
    + a short prefix are stored; the raw key is shown exactly once
    at creation/rotation."""
    __tablename__ = "whatsapp_external_api_keys"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    system_id = db.Column(
        db.Integer,
        db.ForeignKey("whatsapp_external_systems.id",
                      ondelete="CASCADE"),
        nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    key_hash = db.Column(db.String(64), nullable=False, unique=True,
                         index=True)
    key_prefix = db.Column(db.String(20), nullable=False)
    scopes = db.Column(db.Text, nullable=False,
                       default="whatsapp:read")
    expires_at = db.Column(db.DateTime, nullable=True)
    last_used_at = db.Column(db.DateTime, nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    system = db.relationship("WhatsAppExternalSystem",
                             foreign_keys=[system_id])

    @property
    def is_active(self):
        if self.revoked_at is not None:
            return False
        return self.expires_at is None or \
            self.expires_at > datetime.utcnow()

    @property
    def scope_set(self):
        return {x.strip() for x in (self.scopes or "").split(",")
                if x.strip()}

    @property
    def scopes_label_ar(self):
        return "، ".join(EXT_SCOPE_LABELS_AR.get(s, s)
                         for s in sorted(self.scope_set))


class WhatsAppExternalIdentity(db.Model):
    """The external system's customer id ⇄ Marsoud lead/customer +
    conversation. Unique per (system, external_customer_id)."""
    __tablename__ = "whatsapp_external_identities"
    __table_args__ = (
        db.UniqueConstraint("system_id", "external_customer_id",
                            name="uq_wa_ext_identity_system_customer"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    system_id = db.Column(
        db.Integer,
        db.ForeignKey("whatsapp_external_systems.id",
                      ondelete="CASCADE"),
        nullable=False, index=True)
    external_customer_id = db.Column(db.String(120), nullable=False,
                                     index=True)
    display_name = db.Column(db.String(150), nullable=True)
    wa_id = db.Column(db.String(32), nullable=True, index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"),
                        nullable=True, index=True)
    customer_id = db.Column(db.Integer,
                            db.ForeignKey("customers.id"),
                            nullable=True, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    system = db.relationship("WhatsAppExternalSystem",
                             foreign_keys=[system_id])
    conversation = db.relationship("WhatsAppConversation",
                                   foreign_keys=[conversation_id])


class WhatsAppExternalEvent(db.Model):
    """Outbound webhook ledger: one row per event to an external
    system, HMAC-signed, retried with backoff, dead-lettered."""
    __tablename__ = "whatsapp_external_events"
    __table_args__ = (
        db.UniqueConstraint("system_id", "dedupe_key",
                            name="uq_wa_ext_event_system_dedupe"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    system_id = db.Column(
        db.Integer,
        db.ForeignKey("whatsapp_external_systems.id",
                      ondelete="CASCADE"),
        nullable=False, index=True)
    event_type = db.Column(db.String(40), nullable=False, index=True)
    payload_json = db.Column(db.Text, nullable=False)
    dedupe_key = db.Column(db.String(200), nullable=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=True, index=True)
    message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=True, index=True)
    status = db.Column(db.String(16), default="pending",
                       nullable=False, index=True)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    max_attempts = db.Column(db.Integer, default=5, nullable=False)
    next_attempt_at = db.Column(db.DateTime, nullable=True,
                                index=True)
    response_code = db.Column(db.Integer, nullable=True)
    last_error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
    delivered_at = db.Column(db.DateTime, nullable=True)

    system = db.relationship("WhatsAppExternalSystem",
                             foreign_keys=[system_id])

    @property
    def status_label_ar(self):
        return EXT_EVENT_STATUS_LABELS_AR.get(self.status,
                                              self.status)


class WhatsAppExternalApiCall(db.Model):
    """One row per external API call: rate-limit source + audit."""
    __tablename__ = "whatsapp_external_api_calls"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    system_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_external_systems.id"),
        nullable=True, index=True)
    key_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_external_api_keys.id"),
        nullable=True, index=True)
    action = db.Column(db.String(60), nullable=False, index=True)
    status_code = db.Column(db.Integer, nullable=False, default=200)
    detail = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)


# ─── MARSOUD-WHATSAPP-REPORTS-01 (Abdelhamid 2026-12-17) ───────
# Batch 6 (final): reports + CSAT + safe segmented broadcast +
# catalog/orders + WhatsApp Flows + unified identity + customer
# data export/delete + superadmin completion. Every table is
# company-scoped; sends go through the batch-2 queue (mocked in
# audits — nothing real is ever sent while building).
CSAT_STATUS_LABELS_AR = {
    "sent": "أُرسل للعميل وبانتظار تقييمه",
    "answered": "قيّم العميل",
    "expired": "انتهت مهلة التقييم بلا رد",
    "failed": "تعذّر إرسال التقييم",
}
CSAT_SCORE_LABELS_AR = {5: "ممتاز", 3: "جيد", 1: "يحتاج تحسين"}
BROADCAST_STATUS_LABELS_AR = {
    "draft": "مسودة — لم تُرسل بعد",
    "running": "جارية — تُرسل على دفعات صغيرة",
    "paused": "موقوفة مؤقتًا",
    "stopped": "أُوقفت (يدويًا أو لحماية الرقم)",
    "completed": "اكتملت",
}
BROADCAST_RECIPIENT_LABELS_AR = {
    "pending": "بانتظار دوره",
    "sent": "أُرسلت",
    "failed": "فشل الإرسال",
    "skipped": "تُخطّي (لا موافقة/محظور/أوقف الرسائل)",
    "opted_out": "طلب إيقاف الرسائل بعد الحملة",
    "complained": "اشتكى/حظر بعد الحملة",
}
ORDER_STATUS_LABELS_AR = {
    "draft": "طلب مسودة — راجعه قبل تحويله لفاتورة",
    "converted": "حُوّل لفاتورة مسودة",
    "cancelled": "ملغي",
}
FLOW_KIND_LABELS_AR = {
    "booking": "حجز موعد",
    "order": "طلب منتج/خدمة",
    "survey": "استبيان قصير",
}
FLOW_STATUS_LABELS_AR = {
    "draft": "مسودة عندنا — لم تُنشر في Meta بعد",
    "published": "منشور في Meta وجاهز للإرسال",
    "disabled": "موقوف",
}
DATA_REQUEST_LABELS_AR = {
    "export": "تصدير بيانات العميل",
    "delete": "حذف بيانات العميل من واتساب",
}


class WhatsAppCsatSurvey(db.Model):
    """Post-close satisfaction survey sent with quick-reply
    buttons (ممتاز/جيد/يحتاج تحسين). One per conversation close
    cycle (closed_key); the button reply lands here, snapshotting
    the assignee + department for the per-staff/department report."""
    __tablename__ = "whatsapp_csat_surveys"
    __table_args__ = (
        db.UniqueConstraint("company_id", "conversation_id",
                            "closed_key",
                            name="uq_wa_csat_company_conv_close"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=False, index=True)
    closed_key = db.Column(db.String(40), nullable=False)
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                               nullable=True, index=True)
    department = db.Column(db.String(80), nullable=True, index=True)
    status = db.Column(db.String(16), default="sent",
                       nullable=False, index=True)
    score = db.Column(db.Integer, nullable=True)  # 5 / 3 / 1
    comment = db.Column(db.Text, nullable=True)
    message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=True)
    sent_at = db.Column(db.DateTime, default=datetime.utcnow,
                        nullable=False)
    answered_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)

    conversation = db.relationship("WhatsAppConversation",
                                   foreign_keys=[conversation_id])

    @property
    def status_label_ar(self):
        return CSAT_STATUS_LABELS_AR.get(self.status, self.status)

    @property
    def score_label_ar(self):
        return CSAT_SCORE_LABELS_AR.get(self.score or 0, "—")


class WhatsAppBroadcast(db.Model):
    """Safe segmented broadcast to an OPT-IN list only: gradual
    batches (batch_size per run, daily_cap per day), auto-stop
    when opt-out/complaint rate crosses the company threshold,
    optional A/B between two approved templates. Starting needs
    an explicit confirm guard + documented reason."""
    __tablename__ = "whatsapp_broadcasts"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    name = db.Column(db.String(150), nullable=False)
    template_a_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_templates.id"),
        nullable=False, index=True)
    template_b_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_templates.id"),
        nullable=True, index=True)
    params_json = db.Column(db.Text, nullable=True)
    # Segment: tag / department / source_label filters (all optional;
    # empty = every opted-in conversation of the company).
    segment_tag = db.Column(db.String(40), nullable=True)
    segment_department = db.Column(db.String(80), nullable=True)
    segment_source = db.Column(db.String(80), nullable=True)
    status = db.Column(db.String(16), default="draft",
                       nullable=False, index=True)
    batch_size = db.Column(db.Integer, default=20, nullable=False)
    daily_cap = db.Column(db.Integer, default=100, nullable=False)
    # Auto-stop guard: % of sent who opt out / complain.
    stop_rate_pct = db.Column(db.Integer, default=5, nullable=False)
    stop_reason = db.Column(db.String(300), nullable=True)
    reason = db.Column(db.String(500), nullable=True)
    confirmed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                                nullable=True)
    confirmed_at = db.Column(db.DateTime, nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    template_a = db.relationship("WhatsAppTemplate",
                                 foreign_keys=[template_a_id])
    template_b = db.relationship("WhatsAppTemplate",
                                 foreign_keys=[template_b_id])

    @property
    def status_label_ar(self):
        return BROADCAST_STATUS_LABELS_AR.get(self.status,
                                              self.status)

    def params(self):
        import json as _json
        try:
            return _json.loads(self.params_json or "[]") or []
        except (ValueError, TypeError):
            return []


class WhatsAppBroadcastRecipient(db.Model):
    """One recipient of a broadcast (opt-in verified at build AND
    again at send). Variant A/B is assigned deterministically."""
    __tablename__ = "whatsapp_broadcast_recipients"
    __table_args__ = (
        db.UniqueConstraint("broadcast_id", "wa_id",
                            name="uq_wa_broadcast_recipient"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    broadcast_id = db.Column(
        db.Integer,
        db.ForeignKey("whatsapp_broadcasts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=True, index=True)
    wa_id = db.Column(db.String(32), nullable=False, index=True)
    variant = db.Column(db.String(1), default="A", nullable=False)
    status = db.Column(db.String(16), default="pending",
                       nullable=False, index=True)
    message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    sent_at = db.Column(db.DateTime, nullable=True)
    reacted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    broadcast = db.relationship("WhatsAppBroadcast",
                                foreign_keys=[broadcast_id])
    conversation = db.relationship("WhatsAppConversation",
                                   foreign_keys=[conversation_id])

    @property
    def status_label_ar(self):
        return BROADCAST_RECIPIENT_LABELS_AR.get(self.status,
                                                 self.status)


class WhatsAppCatalogOrder(db.Model):
    """Draft order built from Marsoud inventory inside a WhatsApp
    conversation (staff-picked or customer list-reply / Flow).
    Converting creates a DRAFT invoice behind a confirm guard —
    never a posted sale by itself."""
    __tablename__ = "whatsapp_catalog_orders"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=False, index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"),
                        nullable=True, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=True, index=True)
    status = db.Column(db.String(16), default="draft",
                       nullable=False, index=True)
    # [{product_id, name, qty, unit_price, line_total}]
    items_json = db.Column(db.Text, nullable=False, default="[]")
    total = db.Column(db.Numeric(15, 2), default=0, nullable=False)
    currency = db.Column(db.String(8), default="SAR",
                         nullable=False)
    # staff / customer_list / flow
    source = db.Column(db.String(20), default="staff",
                       nullable=False)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"),
                           nullable=True, index=True)
    note = db.Column(db.String(500), nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    converted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                                nullable=True)
    converted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    conversation = db.relationship("WhatsAppConversation",
                                   foreign_keys=[conversation_id])

    @property
    def status_label_ar(self):
        return ORDER_STATUS_LABELS_AR.get(self.status, self.status)

    def items(self):
        import json as _json
        try:
            return _json.loads(self.items_json or "[]") or []
        except (ValueError, TypeError):
            return []


class WhatsAppFlow(db.Model):
    """WhatsApp Flow definition (booking/order/survey) kept in
    Marsoud. Sending needs the flow PUBLISHED in Meta first
    (meta_flow_id) — Marsoud never publishes silently; the send
    payload + nfm_reply handling are built and simulated in
    audits. See docs/whatsapp-flows.md for the explicit plan."""
    __tablename__ = "whatsapp_flows"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    integration_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_integrations.id"),
        nullable=True, index=True)
    name = db.Column(db.String(150), nullable=False)
    kind = db.Column(db.String(16), default="booking",
                     nullable=False, index=True)
    meta_flow_id = db.Column(db.String(80), nullable=True)
    status = db.Column(db.String(16), default="draft",
                       nullable=False, index=True)
    # {screens:[{id,title,fields:[{name,label,type,required}]}],
    #  cta_text, body_text}
    definition_json = db.Column(db.Text, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    @property
    def kind_label_ar(self):
        return FLOW_KIND_LABELS_AR.get(self.kind, self.kind)

    @property
    def status_label_ar(self):
        return FLOW_STATUS_LABELS_AR.get(self.status, self.status)

    def definition(self):
        import json as _json
        try:
            return _json.loads(self.definition_json or "{}") or {}
        except (ValueError, TypeError):
            return {}


class WhatsAppFlowResponse(db.Model):
    """One completed Flow (nfm_reply) from a customer, linked to
    the conversation and to what it created (draft order / lead
    activity). Unique per inbound message: replay never doubles."""
    __tablename__ = "whatsapp_flow_responses"
    __table_args__ = (
        db.UniqueConstraint("company_id", "message_id",
                            name="uq_wa_flow_response_message"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    flow_id = db.Column(db.Integer, db.ForeignKey("whatsapp_flows.id"),
                        nullable=True, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=False, index=True)
    message_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_messages.id"),
        nullable=True, index=True)
    data_json = db.Column(db.Text, nullable=True)
    order_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_catalog_orders.id"),
        nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)

    flow = db.relationship("WhatsAppFlow", foreign_keys=[flow_id])
    conversation = db.relationship("WhatsAppConversation",
                                   foreign_keys=[conversation_id])

    def data(self):
        import json as _json
        try:
            return _json.loads(self.data_json or "{}") or {}
        except (ValueError, TypeError):
            return {}


class WhatsAppIdentityProfile(db.Model):
    """ONE unified customer identity across phone number, WhatsApp
    username and external systems. Conversations point here;
    links (below) carry every identifier that resolves to it, so
    the same person never becomes two leads."""
    __tablename__ = "whatsapp_identity_profiles"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    display_name = db.Column(db.String(150), nullable=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"),
                        nullable=True, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=True, index=True)
    merged_into_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_identity_profiles.id"),
        nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    lead = db.relationship("Lead", foreign_keys=[lead_id])
    customer = db.relationship("Customer", foreign_keys=[customer_id])

    @property
    def name_label(self):
        if self.customer is not None:
            return self.customer.name
        if self.lead is not None:
            return self.lead.client_name
        return self.display_name or f"ملف هوية #{self.id}"


class WhatsAppIdentityLink(db.Model):
    """One identifier → identity profile. kind: phone (wa_id) /
    username (@handle, lowercased, no @) / external (system id +
    external_customer_id in value as "<system_id>:<customer>")."""
    __tablename__ = "whatsapp_identity_links"
    __table_args__ = (
        db.UniqueConstraint("company_id", "kind", "value",
                            name="uq_wa_identity_company_kind_value"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("whatsapp_identity_profiles.id",
                      ondelete="CASCADE"),
        nullable=False, index=True)
    kind = db.Column(db.String(16), nullable=False, index=True)
    value = db.Column(db.String(200), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    profile = db.relationship("WhatsAppIdentityProfile",
                              foreign_keys=[profile_id])

    @property
    def kind_label_ar(self):
        return {"phone": "رقم هاتف", "username": "يوزر نيم واتساب",
                "external": "نظام خارجي"}.get(self.kind, self.kind)


class WhatsAppDataRequest(db.Model):
    """Customer data export / deletion request, executed behind a
    confirm guard with a documented reason. The row itself (no
    message bodies) is the evidence that it happened."""
    __tablename__ = "whatsapp_data_requests"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_conversations.id"),
        nullable=True, index=True)
    wa_id_snapshot = db.Column(db.String(32), nullable=True)
    kind = db.Column(db.String(16), nullable=False, index=True)
    reason = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(16), default="done",
                       nullable=False)
    summary_json = db.Column(db.Text, nullable=True)
    requested_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                                nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
    completed_at = db.Column(db.DateTime, nullable=True)

    @property
    def kind_label_ar(self):
        return DATA_REQUEST_LABELS_AR.get(self.kind, self.kind)


class WhatsAppCostRate(db.Model):
    """Company-entered ESTIMATE rate for report costing (Meta
    prices vary by country/category and change; Marsoud never
    presents these as Meta's invoice). Keyed by category, with
    optional template / external-system overrides."""
    __tablename__ = "whatsapp_cost_rates"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    category = db.Column(db.String(24), default="UTILITY",
                         nullable=False, index=True)
    template_name = db.Column(db.String(120), nullable=True,
                              index=True)
    external_system_id = db.Column(
        db.Integer, db.ForeignKey("whatsapp_external_systems.id"),
        nullable=True, index=True)
    rate = db.Column(db.Numeric(12, 4), default=0, nullable=False)
    currency = db.Column(db.String(8), default="SAR",
                         nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)
