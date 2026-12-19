import json
import re
from datetime import datetime
from app import db


# MARSOUD-SAAS-SUBDOMAIN — shared between register() and the nginx
# tenant-resolution middleware so the reserved list only lives in one place.
RESERVED_SUBDOMAINS = {"www", "api", "admin", "mail", "static", "cdn", "app"}
SUBDOMAIN_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]{1,61}[a-z0-9])?$")


def is_valid_subdomain(value: str) -> bool:
    """3-63 chars, lowercase letters/digits/hyphens, not reserved."""
    if not value or value in RESERVED_SUBDOMAINS:
        return False
    if len(value) < 3 or len(value) > 63:
        return False
    return bool(SUBDOMAIN_PATTERN.match(value))


DEFAULT_REMINDER_CONFIG = {
    "enabled": True,
    "days_before": [7, 3],   # send N days before due_date
    "overdue_days": [0],     # send N days after due_date (0 = on due_date itself)
    "overdue_bcc": "",  # MARSOUD-OVERDUE-BCC-P90: internal BCC for overdue emails
}


class Company(db.Model):
    __tablename__ = "companies"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    # MARSOUD-SAAS-SUBDOMAIN — tenant identity for *.marsoud.com routing.
    # Nullable until backfill script runs; enforced unique+indexed in DB.
    subdomain = db.Column(db.String(63), unique=True, nullable=True, index=True)
    base_currency = db.Column(db.String(3), default="SAR", nullable=False)
    logo_url = db.Column(db.Text)
    logo_path = db.Column(db.String(300))   # uploaded logo on disk, served from /static/logos/
    address = db.Column(db.Text)
    tax_number = db.Column(db.String(50))
    # MARSOUD-REGISTRATION-PHONES-01 (Batch 6 Ticket 4, 2026-07-29) —
    # company's official contact number. Shown on invoices/PDFs +
    # /admin/companies. Nullable so existing tenants keep working.
    phone = db.Column(db.String(50), nullable=True)
    # MARSOUD-COMPANY-LEGAL — official metadata surfaced on every
    # invoice / quotation / receipt / email / PDF. All three nullable
    # so an existing tenant keeps working with just `name` until they
    # bother to fill them in. Templates read via the helper properties
    # (display_name / etc) so a missing value gracefully falls back
    # to `name`.
    legal_name = db.Column(db.String(200))
    brand_name = db.Column(db.String(150))
    commercial_register_no = db.Column(db.String(50))
    vat_rate = db.Column(db.Numeric(5, 2), default=15.00)
    reminder_config = db.Column(db.Text)  # JSON: {enabled, days_before:[int], overdue_days:[int]}
    # MARSOUD-CONTRACTS-UX-01 — default contract invoice terms
    # (business days from issue); contracts may override.
    contract_payment_terms_business_days = db.Column(
        db.Integer, default=5, nullable=False)
    # MARSOUD-CONTRACTS-SUITE-01 — when on, contract client emails are
    # redirected to the acting user as [تجريبي] instead of the client.
    contract_email_test_mode = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-AGENT-API-01 — superadmin/company kill switch for agent keys.
    agent_api_enabled = db.Column(db.Boolean, default=True, nullable=False)
    # MARSOUD-CONTRACTS-DIGEST-01 — internal morning digest settings.
    contract_digest_enabled = db.Column(
        db.Boolean, default=False, nullable=False)
    contract_digest_time = db.Column(
        db.String(5), default="08:00", nullable=False)
    # CSV of Python weekday ints; empty = company workdays.
    contract_digest_weekdays = db.Column(db.String(30))
    # CSV of company role codes that receive the digest.
    contract_digest_roles = db.Column(
        db.String(200),
        default="owner,admin,ceo,project_manager", nullable=False)
    contract_digest_last_sent_on = db.Column(db.Date)
    contract_digest_last_status = db.Column(db.String(30))
    # MARSOUD-INVOICE-RECOGNITION-01 (Abdelhamid 2026-12-17) — sent
    # invoices post NO journal until first money arrives
    # ("first_payment", the default for newly sent invoices); the
    # company may switch back to accrual-at-send. The basis is
    # snapshotted onto each invoice at send time, so toggling this
    # never rewrites already-sent invoices.
    invoice_recognition_basis = db.Column(
        db.String(20), default="first_payment", nullable=False)
    # MARSOUD-ACCOUNTING-PERIOD-CLOSE-01 (Abdelhamid 2026-12-17) —
    # accounting period lock: journals dated on/before this date are
    # refused in services/ledger.py:post_journal. NULL (default) =
    # never locked, zero behaviour change. Close/reopen audit trail
    # in accounting_period_lock_logs.
    accounting_locked_through = db.Column(db.Date, nullable=True)
    # MARSOUD-LEADS-AUTOMATION-01 (Abdelhamid 2026-12-17) — lead
    # follow-up automation thresholds per company. Internal bell/Push
    # reminders only; never auto-reassign, never contact the lead.
    lead_auto_enabled = db.Column(db.Boolean, default=True, nullable=False)
    # Superadmin kill switch (company cannot override it).
    lead_auto_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    lead_first_response_hours = db.Column(
        db.Integer, default=4, nullable=False)
    lead_followup_grace_hours = db.Column(
        db.Integer, default=24, nullable=False)
    lead_stale_days = db.Column(db.Integer, default=7, nullable=False)
    lead_meeting_reminder_hours = db.Column(
        db.Integer, default=24, nullable=False)
    lead_escalation_hours = db.Column(
        db.Integer, default=24, nullable=False)
    lead_work_start = db.Column(db.String(5), default="09:00",
                                nullable=False)
    lead_work_end = db.Column(db.String(5), default="18:00",
                              nullable=False)
    # MARSOUD-CASHFLOW-FORECAST-01 (Abdelhamid 2026-12-17) — 13-week
    # cash-flow forecast (batch D, item 5): monthly payroll payday
    # (clamped to month end), company on/off, superadmin kill switch
    # the company cannot override.
    payroll_payday_day = db.Column(db.Integer, default=28, nullable=False)
    cashflow_forecast_enabled = db.Column(
        db.Boolean, default=True, nullable=False)
    cashflow_forecast_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-BUDGETS-VARIANCE-01 (Abdelhamid 2026-12-17) — budget
    # overrun bell threshold (% of planned consumed, company-tunable)
    # + superadmin kill switch the company cannot override.
    budget_alert_threshold_pct = db.Column(
        db.Integer, default=90, nullable=False)
    budgets_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-CLIENT-PORTAL-UNIFIED-01 (Abdelhamid 2026-12-17) — the
    # unified client portal (/portal/): company on/off, superadmin
    # kill switch the company cannot override, and which sections the
    # client sees (CSV of projects/contracts/invoices/quotes/files/
    # support; empty/NULL = all sections).
    client_portal_enabled = db.Column(
        db.Boolean, default=True, nullable=False)
    client_portal_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-WHATSAPP-FOUNDATION-01 — platform kill switch for the
    # WhatsApp module (company cannot override it).
    whatsapp_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-WHATSAPP-AUTOMATION-01 (batch 3) — scheduled follow-ups
    # + event rules: company master switch (stops every automated
    # send), platform kill switch the company cannot override, daily
    # cap for automated sends, optional EXISTING payment-gateway link
    # pattern the company already uses ({invoice_number}/{amount}/
    # {invoice_id} placeholders; Marsoud adds no new provider), and
    # the approved template used to confirm payment receipt.
    whatsapp_automation_enabled = db.Column(
        db.Boolean, default=True, nullable=False)
    whatsapp_automation_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    whatsapp_auto_daily_limit = db.Column(
        db.Integer, default=100, nullable=False)
    whatsapp_payment_link_url = db.Column(db.String(500),
                                          nullable=True)
    whatsapp_payment_template_id = db.Column(db.Integer,
                                             nullable=True)
    # MARSOUD-WHATSAPP-AI-01 (batch 4) — smart reply: company master
    # switch (OFF by default: a human approves every draft until the
    # company opts in per number) + platform kill switch the company
    # cannot override. Per-number mode/instructions live on
    # whatsapp_integrations; token quota is the existing company
    # ai_tokens_month quota enforced inside run_agent_turn.
    whatsapp_ai_enabled = db.Column(
        db.Boolean, default=False, nullable=False)
    whatsapp_ai_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-WHATSAPP-EXTERNAL-01 (batch 5) — external systems +
    # embeddable widget: company master switch + platform kill
    # switch the company cannot override (API keys, outbound
    # webhooks and widget tokens all stop; manual inbox keeps
    # working).
    whatsapp_external_enabled = db.Column(
        db.Boolean, default=True, nullable=False)
    whatsapp_external_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-WHATSAPP-REPORTS-01 (batch 6) — reports completion:
    # post-close CSAT survey (OFF by default: it messages the
    # customer, so the company opts in), safe segmented broadcast
    # master switch + platform kill switch the company cannot
    # override (broadcast stops; manual inbox keeps working).
    whatsapp_csat_enabled = db.Column(
        db.Boolean, default=False, nullable=False)
    whatsapp_broadcast_enabled = db.Column(
        db.Boolean, default=True, nullable=False)
    whatsapp_broadcast_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-WHATSAPP-STARTER-01 — starter pack («الأساسيات
    # الجاهزة»): when the company seeded it, platform kill switch
    # for seeding, and suggested conversation tags (JSON list).
    whatsapp_starter_seeded_at = db.Column(
        db.DateTime, nullable=True)
    whatsapp_starter_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-REALTIME-SPEED-01 (Abdelhamid 2026-12-18) — company
    # change feed (mobile realtime polling): company on/off +
    # platform kill switch the company cannot override.
    change_feed_enabled = db.Column(
        db.Boolean, default=True, nullable=False)
    change_feed_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    # MARSOUD-PERF-QUEUE-01 / MARSOUD-PERF-WEBP-01 (Abdelhamid
    # 2026-12-19) — background job queue (company on/off + platform
    # kill switch the company cannot override; off = the old
    # synchronous path, never a silent drop) and WebP variants for
    # uploaded logos.
    background_queue_enabled = db.Column(
        db.Boolean, default=True, nullable=False)
    background_queue_superadmin_disabled = db.Column(
        db.Boolean, default=False, nullable=False)
    webp_enabled = db.Column(
        db.Boolean, default=True, nullable=False)
    whatsapp_suggested_tags_json = db.Column(db.Text, nullable=True)
    def whatsapp_suggested_tags(self):
        import json as _json
        try:
            tags = _json.loads(
                self.whatsapp_suggested_tags_json or "[]") or []
        except (ValueError, TypeError):
            return []
        return [str(t) for t in tags if str(t).strip()][:30]

    client_portal_sections = db.Column(
        db.String(200),
        default="projects,contracts,invoices,quotes,files,support",
        nullable=False)
    weekend_days = db.Column(db.String(20))  # CSV of Python weekday ints, "4,5" = Fri,Sat
    timezone = db.Column(db.String(50), default="Asia/Riyadh")
    parent_id = db.Column(db.Integer, db.ForeignKey("companies.id"))  # sub-company hierarchy
    is_active = db.Column(db.Boolean, default=True)
    status = db.Column(db.String(20), default="ACTIVE", nullable=False)
    plan = db.Column(db.String(30), default="FREE", nullable=False)
    # ERP-01 — when True, a sale that would overdraw stock is refused.
    stock_strict_mode = db.Column(db.Boolean, default=True, nullable=False)
    # ERP-03 — inventory + POS toggles. Columns exist in DB from migrations
    # m1a4e7c9b3f6 (stock_strict_mode) + o3c9f6d8e2a4 (the rest).
    cost_method = db.Column(db.String(10), default="AVERAGE", nullable=False)
    shift_required_for_pos = db.Column(db.Boolean, default=False, nullable=False)
    barcode_format = db.Column(db.String(20), default="CODE128", nullable=False)
    # MARSOUD-LOYALTY-POINTS-01 — per-tenant loyalty program. Disabled
    # by default so every existing company is untouched until the
    # owner turns it on from the settings page. Every hook in
    # record_payment + void_pos_order returns fast when disabled.
    loyalty_enabled = db.Column(db.Boolean, default=False, nullable=False)
    # How many currency units earn one point (e.g. 10 → every 10 EGP
    # in taxable_base earns 1 point).
    loyalty_earn_rate = db.Column(
        db.Numeric(10, 2), default=10, nullable=False)
    # Cash value of one point at redemption (e.g. 0.10 → each point
    # is worth 10 piasters as a discount).
    loyalty_redemption_value = db.Column(
        db.Numeric(10, 4), default=0.10, nullable=False)
    # MARSOUD-51 — bank info for the invoice PDF
    bank_name = db.Column(db.String(150))
    bank_account_holder = db.Column(db.String(150))
    bank_account_number = db.Column(db.String(50))
    iban = db.Column(db.String(50))
    # MARSOUD-INVOICE-PAYMENT-CHANNELS-01 (2026-09-08) — two extra
    # payment channels the customer can use straight from the invoice
    # PDF alongside bank transfer:
    #   · InstaPay handle (e.g. `owner@instapay` or the phone number)
    #   · e-wallet number + provider label (Vodafone Cash / Etisalat
    #     Cash / Orange Cash / We Pay …). Provider is a free string
    #     so a tenant on an unlisted provider still fits.
    # All nullable — every field that stays empty is silently hidden
    # from the invoice; no "empty line" ever renders.
    instapay_handle = db.Column(db.String(100))
    ewallet_number = db.Column(db.String(30))
    ewallet_provider = db.Column(db.String(60))
    # MARSOUD-INVOICE-BRAND-COLOR (2026-09-26) — the tenant's chosen
    # brand color for their PDF invoice. Stored as a 7-char hex string
    # (`#RRGGBB`). NULL means "use the app-wide Marsoud green default
    # (#059669)", so a fresh company that never touched the setting
    # still renders exactly as before. See app/templates/pdfs/invoice.html
    # for how it's applied (single-color model — every green surface on
    # the PDF re-tints together; PAID/OVERDUE stay semantic).
    invoice_brand_color = db.Column(db.String(9))
    # MARSOUD-57.2 + 57.3 — commercial plan + subscription window
    plan_id = db.Column(db.Integer, db.ForeignKey("plans.id"))
    # MARSOUD-CHOOSE-PLAN (Abdelhamid 2026-07-22) — plan the OWNER
    # picked on the post-signup /choose-plan page. Nullable until they
    # pick. During the trial window (subscription_expires_at > now)
    # the app grants full-feature access regardless of this field;
    # after trial expiry, plan_gating enforces this plan's modules.
    intended_plan_id = db.Column(db.Integer,
                                 db.ForeignKey("plans.id",
                                               name="fk_companies_intended_plan_id"))
    # MARSOUD-DISCOUNT-COUPONS wiring (Abdelhamid 2026-07-29) —
    # coupon the owner entered on /choose-plan. Applied to the
    # first subscription invoice + redeemed after payment. NULL
    # when no coupon; cleared after redemption.
    applied_coupon_id = db.Column(
        db.Integer,
        db.ForeignKey("coupons.id",
                      name="fk_companies_applied_coupon_id"),
        nullable=True,
    )
    # MARSOUD-SAAS-BILLING-01 (Batch 5 Ticket 7, 2026-07-29) — SaaS
    # billing loop. Picked on /choose-plan alongside the plan.
    # subscription_frequency drives next-invoice timing; price_lock
    # protects the customer from plan-price changes; saas_customer_id
    # is Manasty's mirror of this tenant (auto-created lazily on
    # first billing invoice).
    subscription_frequency = db.Column(db.String(10), nullable=True)
    saas_customer_id = db.Column(
        db.Integer,
        db.ForeignKey("customers.id",
                      name="fk_companies_saas_customer_id"),
        nullable=True)
    price_lock = db.Column(db.Numeric(15, 2), nullable=True)
    subscription_started_at = db.Column(db.DateTime)
    subscription_expires_at = db.Column(db.DateTime)
    # MARSOUD-SAAS-DEFERRED-INVOICE-01 (Batch 8 Ticket 2,
    # 2026-07-30) — when a SaaS payment lands, we set this to
    # the future date we WANT to create the next-cycle invoice
    # on (3 days before expiry for MONTHLY, 30 days before for
    # YEARLY — computed via next_billing_date()). The cron
    # sweep in process_saas_next_invoices() picks up companies
    # whose date has arrived, creates the invoice, and clears
    # the column. NULL = no pending invoice.
    next_billing_date = db.Column(db.Date, nullable=True, index=True)
    # MARSOUD-INACTIVE-COMPANIES-MONITORING (Abdelhamid 2026-07-22) —
    # stamped by start_session() on every user login. Used by
    # /admin/companies/inactive to answer "who hasn't touched the
    # system in N days?" without scanning UserSession.
    last_activity_at = db.Column(db.DateTime, nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # MARSOUD — soft-delete. Owners may close their own company; super-
    # admin can restore or wipe permanently from the admin panel.
    deleted_at = db.Column(db.DateTime, index=True)
    deleted_by_id = db.Column(db.Integer,
                              db.ForeignKey("users.id"), nullable=True)
    deletion_reason = db.Column(db.Text, nullable=True)

    # Named `subscription_plan` to avoid collision with the legacy `plan`
    # String column (kept for back-compat with the super-admin form).
    subscription_plan = db.relationship("Plan", foreign_keys=[plan_id])
    # MARSOUD-CHOOSE-PLAN — what the owner picked at signup. Used by
    # sales team + billing when trial ends. Separate from plan_id so
    # a super-admin can override with a comped/custom plan without
    # losing the record of what the client originally intended.
    intended_plan = db.relationship("Plan", foreign_keys=[intended_plan_id])
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def is_fifo(self):
        return self.cost_method == "FIFO"

    @property
    def reminders(self):
        """Decoded reminder config with default fallback."""
        if not self.reminder_config:
            return dict(DEFAULT_REMINDER_CONFIG)
        try:
            cfg = json.loads(self.reminder_config)
        except (ValueError, TypeError):
            return dict(DEFAULT_REMINDER_CONFIG)
        out = dict(DEFAULT_REMINDER_CONFIG)
        out.update({k: v for k, v in cfg.items() if k in DEFAULT_REMINDER_CONFIG})
        return out

    def set_reminders(self, cfg):
        self.reminder_config = json.dumps(cfg)

    @property
    def rest_weekdays(self):
        """Set of Python weekday integers (Mon=0..Sun=6) that count as
        weekly rest. Defaults to {4, 5} (Fri/Sat) when unset — Gulf default.
        """
        if not self.weekend_days:
            return {4, 5}
        out = set()
        for piece in self.weekend_days.split(","):
            piece = piece.strip()
            if not piece:
                continue
            try:
                n = int(piece)
                if 0 <= n <= 6:
                    out.add(n)
            except ValueError:
                continue
        return out or {4, 5}

    parent = db.relationship("Company", remote_side=[id], backref="children")

    # ─── MARSOUD-COMPANY-LEGAL — official metadata helpers ────────────
    @property
    def display_name(self):
        """The name to show on customer-facing documents. Preference:
        brand_name (marketing identity) → legal_name (official) →
        the tenancy's built-in `name` field. Never returns None."""
        for candidate in (self.brand_name, self.legal_name, self.name):
            v = (candidate or "").strip()
            if v:
                return v
        return ""

    @property
    def official_name(self):
        """The name for signature blocks + tax filings. Preference:
        legal_name → name."""
        for candidate in (self.legal_name, self.name):
            v = (candidate or "").strip()
            if v:
                return v
        return ""

    def document_context(self):
        """One-shot dict of every company field a template might want
        to embed in an invoice / quotation / receipt / email / PDF.
        Keeps callers from re-copying the same 10 lines everywhere and
        gives us a single point to add new fields (e.g. license number)
        without editing every consumer."""
        return {
            "id": self.id,
            "name": (self.name or "").strip(),
            "display_name": self.display_name,
            "official_name": self.official_name,
            "legal_name": (self.legal_name or "").strip(),
            "brand_name": (self.brand_name or "").strip(),
            "commercial_register_no":
                (self.commercial_register_no or "").strip(),
            "tax_number": (self.tax_number or "").strip(),
            "address": (self.address or "").strip(),
            "base_currency": self.base_currency,
            "vat_rate": float(self.vat_rate or 0),
            "logo_url": self.logo_url,
            "logo_path": self.logo_path,
        }

    # MARSOUD-P101 — per-tenant industry preset & active capability flags.
    industry_code = db.Column(db.String(32), default="general", nullable=False, server_default="general")
    industry_features = db.Column(db.Text)  # JSON dict of feature flags

    @property
    def features(self):
        from app.services.industry_presets import parse_company_features
        return parse_company_features(self)

    def has_feature(self, key):
        return bool(self.features.get(key, False))

    @property
    def industry_label_ar(self):
        from app.services.industry_presets import get_preset
        return get_preset(self.industry_code)["label_ar"]

    def __repr__(self):
        return f"<Company {self.name}>"


# MARSOUD-SAAS-SUBDOMAIN-DEFAULT (Ibrahim 2026-07-18) — the NOT NULL
# constraint from migration d5133e40815c breaks every fixture that
# creates a Company without an explicit subdomain (57 audit scripts,
# any future test, seed_defaults, etc). Rather than churn every call
# site, this hook auto-generates a valid subdomain right before the
# INSERT fires — but only when the caller didn't set one.
#
# The signup path in app/routes/auth.py sets `subdomain` explicitly
# so this listener is a no-op there. Production flows are unchanged;
# the generated form is only for fixture / bulk-seed cases where the
# tenant identity truly doesn't matter.
import uuid as _uuid
from sqlalchemy import event as _sa_event


@_sa_event.listens_for(Company, "before_insert")
def _fill_default_subdomain(mapper, connection, target):
    if target.subdomain:
        return
    # 11 chars, always lowercase alphanumeric — always passes
    # is_valid_subdomain() and can't collide with the reserved list.
    target.subdomain = "co-" + _uuid.uuid4().hex[:8]
