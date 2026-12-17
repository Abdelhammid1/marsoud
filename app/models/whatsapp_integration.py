"""MARSOUD-P125 + MARSOUD-WHATSAPP-FOUNDATION-01 (Abdelhamid
2026-12-17) — WhatsApp number connections per company.

Batch 1 (foundation + receiving): a company may connect SEVERAL
numbers / WABAs (the old unique company_id is gone); each row is one
number with its own webhook secret + verify token, encrypted Meta
credentials (services/crypto — plaintext columns are legacy and are
migrated + cleared by p137 and lazily on read), number quality /
messaging-limit state, and the per-number receiving settings
(auto-create lead, retention, rate caps). ``source_system`` is the
routing field for a later external-system split (which system a
number serves); today everything is ``marsoud``.
"""
import secrets as _secrets
from datetime import datetime

from app import db

QUALITY_LABELS_AR = {
    "GREEN": "ممتازة",
    "YELLOW": "تحتاج انتباه",
    "RED": "في خطر — راجع الرقم فورًا",
    "UNKNOWN": "غير معروفة بعد",
}
QUALITY_BADGES = {
    "GREEN": "badge-green",
    "YELLOW": "badge-amber",
    "RED": "badge-red",
    "UNKNOWN": "badge-gray",
}
# MARSOUD-WHATSAPP-AI-01 (batch 4)
AI_MODE_LABELS_AR = {
    "draft": "مسودة باعتماد موظف (الأأمن — يبدأ بها)",
    "auto": "إرسال تلقائي داخل مهلة الـ24 ساعة",
    "off": "موقوف لهذا الرقم",
}
LIMIT_TIER_LABELS_AR = {
    "TIER_50": "حتى 50 عميلًا يوميًا",
    "TIER_250": "حتى 250 عميلًا يوميًا",
    "TIER_1K": "حتى 1,000 عميل يوميًا",
    "TIER_10K": "حتى 10,000 عميل يوميًا",
    "TIER_100K": "حتى 100,000 عميل يوميًا",
    "TIER_UNLIMITED": "بدون حد يومي",
}


class WhatsAppIntegration(db.Model):
    __tablename__ = "whatsapp_integrations"
    __table_args__ = (
        db.UniqueConstraint("company_id", "phone_number_id",
                            name="uq_wa_integration_company_phone_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    label = db.Column(db.String(80), nullable=True)
    # Routing field for a later external-system split.
    source_system = db.Column(db.String(40), default="marsoud",
                              nullable=False, index=True)
    is_default = db.Column(db.Boolean, default=False, nullable=False)
    default_country_code = db.Column(db.String(8), default="966",
                                     nullable=False)
    is_cloud_enabled = db.Column(db.Boolean, default=False,
                                 nullable=False)
    phone_number_id = db.Column(db.String(64), nullable=True,
                                index=True)
    display_phone_number = db.Column(db.String(32), nullable=True)
    waba_id = db.Column(db.String(64), nullable=True, index=True)
    # Legacy plaintext (p125). p137 encrypts + clears it; never write
    # plaintext here again — see set_access_token().
    access_token = db.Column(db.Text, nullable=True)
    access_token_enc = db.Column(db.LargeBinary, nullable=True)
    app_secret_enc = db.Column(db.LargeBinary, nullable=True)
    webhook_secret = db.Column(db.String(80), nullable=True,
                               unique=True, index=True)
    webhook_verify_token = db.Column(db.String(80), nullable=True)
    quality_rating = db.Column(db.String(16), nullable=True)
    messaging_limit_tier = db.Column(db.String(24), nullable=True)
    quality_checked_at = db.Column(db.DateTime, nullable=True)
    last_webhook_at = db.Column(db.DateTime, nullable=True)
    auto_create_lead = db.Column(db.Boolean, default=True,
                                 nullable=False)
    default_assignee_id = db.Column(db.Integer,
                                    db.ForeignKey("users.id"),
                                    nullable=True)
    retention_months = db.Column(db.Integer, default=24,
                                 nullable=False)
    max_per_minute = db.Column(db.Integer, default=10, nullable=False)
    daily_limit = db.Column(db.Integer, nullable=True)
    booking_template_name = db.Column(
        db.String(120), default="booking_confirmation", nullable=False)
    booking_template_lang = db.Column(db.String(16), default="ar",
                                      nullable=False)
    invoice_footer_note = db.Column(db.String(300), nullable=True)
    # MARSOUD-WHATSAPP-INBOX-01 (batch 2): welcome/department routing,
    # out-of-hours auto reply, first-response SLA, test mode (sends
    # only to the company's own test number).
    welcome_enabled = db.Column(db.Boolean, default=False,
                                nullable=False)
    welcome_text = db.Column(db.Text, nullable=True)
    departments_json = db.Column(db.Text, nullable=True)
    ooo_enabled = db.Column(db.Boolean, default=False, nullable=False)
    ooo_text = db.Column(db.Text, nullable=True)
    work_start = db.Column(db.String(5), default="09:00",
                           nullable=False)
    work_end = db.Column(db.String(5), default="18:00", nullable=False)
    sla_first_response_minutes = db.Column(db.Integer, default=60,
                                           nullable=False)
    test_mode = db.Column(db.Boolean, default=False, nullable=False)
    test_phone = db.Column(db.String(32), nullable=True)
    # MARSOUD-WHATSAPP-AI-01 (batch 4) — smart reply per number.
    # Starts OFF, and when the company turns it on the default mode
    # is "draft": the AI proposes, a human approves/edits/rejects.
    # "auto" sends by itself inside the 24h window only. Reply
    # boundaries (final price / complaint / ask-for-human / custom
    # handoff keywords) always transfer to a human instead.
    ai_enabled = db.Column(db.Boolean, default=False, nullable=False)
    ai_mode = db.Column(db.String(10), default="draft",
                        nullable=False)  # draft / auto / off
    ai_instructions = db.Column(db.Text, nullable=True)
    ai_tone = db.Column(db.String(200), nullable=True)
    ai_handoff_keywords = db.Column(db.Text, nullable=True)
    ai_handoff_on_final_price = db.Column(
        db.Boolean, default=True, nullable=False)
    ai_handoff_on_complaint = db.Column(
        db.Boolean, default=True, nullable=False)
    ai_escalate_angry = db.Column(db.Boolean, default=True,
                                  nullable=False)
    ai_update_lead_stage = db.Column(db.Boolean, default=True,
                                     nullable=False)
    # AI work hours; empty = the number's work_start/work_end above.
    # ai_respect_work_hours=False = AI answers around the clock.
    ai_respect_work_hours = db.Column(db.Boolean, default=True,
                                      nullable=False)
    ai_work_start = db.Column(db.String(5), nullable=True)
    ai_work_end = db.Column(db.String(5), nullable=True)
    ai_max_per_conversation = db.Column(db.Integer, default=20,
                                        nullable=False)
    ai_max_per_day = db.Column(db.Integer, default=100,
                               nullable=False)
    messages_sent = db.Column(db.Integer, default=0, nullable=False)
    last_sent_at = db.Column(db.DateTime, nullable=True)
    last_error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    company = db.relationship("Company")

    def set_access_token(self, plain):
        from app.services.crypto import encrypt
        self.access_token_enc = encrypt(plain) or None
        self.access_token = None

    def get_access_token(self):
        from app.services.crypto import decrypt, encrypt
        if self.access_token_enc:
            return decrypt(self.access_token_enc)
        if self.access_token:
            plain = self.access_token
            self.access_token_enc = encrypt(plain) or None
            self.access_token = None
            db.session.commit()
            return plain
        return None

    @property
    def has_access_token(self):
        return bool(self.access_token_enc or self.access_token)

    def set_app_secret(self, plain):
        from app.services.crypto import encrypt
        self.app_secret_enc = encrypt(plain) or None

    def get_app_secret(self):
        from app.services.crypto import decrypt
        if self.app_secret_enc:
            return decrypt(self.app_secret_enc)
        return None

    @property
    def has_app_secret(self):
        return bool(self.app_secret_enc)

    def ensure_webhook_identity(self):
        changed = False
        if not self.webhook_secret:
            self.webhook_secret = _secrets.token_urlsafe(32)
            changed = True
        if not self.webhook_verify_token:
            self.webhook_verify_token = _secrets.token_urlsafe(24)
            changed = True
        return changed

    def rotate_webhook_secret(self):
        self.webhook_secret = _secrets.token_urlsafe(32)
        return self.webhook_secret

    def rotate_verify_token(self):
        self.webhook_verify_token = _secrets.token_urlsafe(24)
        return self.webhook_verify_token

    @property
    def quality_label_ar(self):
        return QUALITY_LABELS_AR.get(
            (self.quality_rating or "UNKNOWN").upper(),
            QUALITY_LABELS_AR["UNKNOWN"])

    @property
    def quality_badge_class(self):
        return QUALITY_BADGES.get(
            (self.quality_rating or "UNKNOWN").upper(), "badge-gray")

    @property
    def limit_label_ar(self):
        return LIMIT_TIER_LABELS_AR.get(
            (self.messaging_limit_tier or "").upper(),
            "غير معروف بعد")

    @property
    def display_label(self):
        return (self.label or self.display_phone_number
                or self.phone_number_id or "رقم واتساب")

    @property
    def is_ready(self):
        return bool(self.is_cloud_enabled and self.phone_number_id
                    and self.has_access_token and self.has_app_secret
                    and self.webhook_secret)

    @classmethod
    def for_company(cls, company_id):
        return (cls.query.filter_by(company_id=company_id)
                .order_by(cls.is_default.desc(), cls.id).all())

    @classmethod
    def default_for_company(cls, company_id):
        return (cls.query.filter_by(company_id=company_id)
                .order_by(cls.is_default.desc(), cls.id).first())

    @classmethod
    def get_or_create(cls, company_id: int) -> "WhatsAppIntegration":
        """Legacy single-row accessor: the company's default number."""
        row = cls.default_for_company(company_id)
        if row is None:
            row = cls(company_id=company_id, is_default=True)
            row.ensure_webhook_identity()
            db.session.add(row)
            db.session.commit()
        return row
