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
    is_blocked = db.Column(db.Boolean, default=False, nullable=False)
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
    # Button / list reply payload (stored + linked; actions = batch 3)
    button_id = db.Column(db.String(200), nullable=True)
    button_title = db.Column(db.String(300), nullable=True)
    context_wamid = db.Column(db.String(120), nullable=True)
    status = db.Column(db.String(20), default="received",
                       nullable=False, index=True)
    status_at = db.Column(db.DateTime, nullable=True)
    error_code = db.Column(db.String(40), nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    # manual / ai / followup / system / webhook
    source = db.Column(db.String(20), default="webhook",
                       nullable=False)
    sent_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                           nullable=True)
    referral_json = db.Column(db.Text, nullable=True)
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
