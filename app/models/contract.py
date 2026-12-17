"""MARSOUD-CONTRACTS-01 (Abdelhamid 2026-12-17) — contracts module.

Company-scoped (tenant) entities for contract-linked project delivery:
contract -> sprints (baseline vs forecast) -> delivery/review cycles,
payments, change requests, append-only events and a client email log.
Internal sprint work lives in the existing Task system (project +
milestone mirror); acceptance items are what the client accepts on.
"""
import enum
from datetime import datetime
from decimal import Decimal

from app import db


def _enum_labels(mapping):
    return mapping


class ContractStatus(enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    TERMINATED = "terminated"

    @property
    def label_ar(self):
        return {"draft": "مسودة", "active": "نشط", "paused": "موقوف مؤقتًا",
                "completed": "مكتمل", "terminated": "منتهي"}[self.value]

    @property
    def badge_class(self):
        return {"draft": "badge-draft", "active": "badge-sent",
                "paused": "badge-partial", "completed": "badge-paid",
                "terminated": "badge-cancelled"}[self.value]


class SprintStatus(enum.Enum):
    PLANNED = "planned"
    IN_PROGRESS = "in_progress"
    DELIVERED = "delivered"
    IN_REVIEW = "in_review"
    REWORK = "rework"
    ACCEPTED = "accepted"
    CANCELLED = "cancelled"

    @property
    def label_ar(self):
        return {"planned": "مخطط", "in_progress": "قيد التنفيذ",
                "delivered": "تم التسليم", "in_review": "مراجعة العميل",
                "rework": "إصلاح ملاحظات", "accepted": "مقبول",
                "cancelled": "ملغي"}[self.value]

    @property
    def badge_class(self):
        return {"planned": "badge-draft", "in_progress": "badge-sent",
                "delivered": "badge-partial", "in_review": "badge-partial",
                "rework": "badge-overdue", "accepted": "badge-paid",
                "cancelled": "badge-cancelled"}[self.value]


class PaymentStatus(enum.Enum):
    SCHEDULED = "scheduled"
    DUE = "due"
    INVOICED = "invoiced"
    PARTIALLY_PAID = "partially_paid"
    OVERDUE = "overdue"
    PAID = "paid"
    WAIVED = "waived"

    @property
    def label_ar(self):
        return {"scheduled": "مجدولة", "due": "مستحقة", "invoiced": "مفوترة",
                "partially_paid": "مسددة جزئيًا", "overdue": "متأخرة",
                "paid": "مدفوعة", "waived": "معفاة"}[self.value]

    @property
    def badge_class(self):
        return {"scheduled": "badge-draft", "due": "badge-overdue",
                "invoiced": "badge-partial",
                "partially_paid": "badge-partial",
                "overdue": "badge-overdue", "paid": "badge-paid",
                "waived": "badge-cancelled"}[self.value]


class DeliveryStatus(enum.Enum):
    IN_REVIEW = "in_review"
    ISSUES_RECEIVED = "issues_received"
    IN_REWORK = "in_rework"
    ACCEPTED = "accepted"
    SUPERSEDED = "superseded"

    @property
    def label_ar(self):
        return {"in_review": "في مراجعة العميل",
                "issues_received": "وصلت ملاحظات",
                "in_rework": "قيد الإصلاح", "accepted": "مقبولة",
                "superseded": "استُبدلت بتسليم أحدث"}[self.value]

    @property
    def badge_class(self):
        return {"in_review": "badge-partial",
                "issues_received": "badge-overdue",
                "in_rework": "badge-sent", "accepted": "badge-paid",
                "superseded": "badge-draft"}[self.value]


class ChangeRequestStatus(enum.Enum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"

    @property
    def label_ar(self):
        return {"proposed": "مقترح", "approved": "معتمد",
                "rejected": "مرفوض"}[self.value]

    @property
    def badge_class(self):
        return {"proposed": "badge-partial", "approved": "badge-paid",
                "rejected": "badge-cancelled"}[self.value]


# Task classification (tasks.task_type, nullable for legacy rows).
TASK_TYPES = ("task", "bug", "feature", "change_request", "support")
TASK_TYPE_LABELS_AR = {
    "task": "مهمة", "bug": "عيب/خطأ", "feature": "ميزة",
    "change_request": "طلب تغيير", "support": "دعم",
}


class _Base(db.Model):
    __abstract__ = True
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)


class Contract(_Base):
    __tablename__ = "contracts"
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=False, index=True)
    # Mandatory link to a Project (auto-created when not chosen) so all
    # internal tickets classify inside the right project.
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"),
                           nullable=True, index=True)
    title = db.Column(db.String(200), nullable=False)
    contract_number = db.Column(db.String(50), index=True)
    value = db.Column(db.Numeric(14, 2), default=Decimal("0"), nullable=False)
    currency = db.Column(db.String(10), default="SAR", nullable=False)
    start_date = db.Column(db.Date, nullable=False)
    status = db.Column(db.Enum(ContractStatus), default=ContractStatus.DRAFT,
                       nullable=False, index=True)
    review_days = db.Column(db.Integer, default=5, nullable=False)
    rereview_days = db.Column(db.Integer, default=3, nullable=False)
    implicit_acceptance_enabled = db.Column(db.Boolean, default=False,
                                            nullable=False)
    notify_client = db.Column(db.Boolean, default=True, nullable=False)
    notify_emails = db.Column(db.Text)  # extra recipients, comma separated
    # MARSOUD-CONTRACTS-UX-01: per-contract override of the company
    # payment-terms default (business days from invoice issue).
    payment_terms_business_days = db.Column(db.Integer)
    # draft = invoice generated as draft for human accounting issue;
    # auto_send = post to ledger + email PDF immediately on due.
    invoice_mode = db.Column(db.String(20), default="draft", nullable=False)
    notes = db.Column(db.Text)
    document_url = db.Column(db.String(500))
    # Project/Task soft-delete pattern (not CalendarEvent.is_deleted).
    deleted_at = db.Column(db.DateTime, index=True)
    deleted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    deletion_reason = db.Column(db.Text)
    archived_at = db.Column(db.DateTime, index=True)

    company = db.relationship("Company", foreign_keys="Contract.company_id")
    customer = db.relationship("Customer", foreign_keys=[customer_id])
    project = db.relationship("Project", foreign_keys=[project_id])
    sprints = db.relationship("ContractSprint", back_populates="contract",
                              cascade="all, delete-orphan",
                              order_by="ContractSprint.seq")
    payments = db.relationship("ContractPayment", back_populates="contract",
                               cascade="all, delete-orphan")
    change_requests = db.relationship(
        "ContractChangeRequest", back_populates="contract",
        cascade="all, delete-orphan")
    events = db.relationship("ContractEvent", back_populates="contract",
                             cascade="all, delete-orphan",
                             order_by="ContractEvent.occurred_at")
    email_logs = db.relationship("ContractEmailLog", back_populates="contract",
                                 cascade="all, delete-orphan")

    @property
    def adjusted_value(self):
        extra = sum((cr.value_impact or Decimal("0"))
                    for cr in self.change_requests
                    if cr.status == ChangeRequestStatus.APPROVED)
        return (self.value or Decimal("0")) + extra

    @property
    def is_deleted(self):
        return self.deleted_at is not None


class ContractSprint(_Base):
    __tablename__ = "contract_sprints"
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    milestone_id = db.Column(db.Integer, db.ForeignKey("milestones.id"))
    seq = db.Column(db.Integer, nullable=False, default=1)
    title = db.Column(db.String(200), nullable=False)
    goal = db.Column(db.Text)
    duration_days = db.Column(db.Integer, nullable=False, default=5)
    baseline_start = db.Column(db.Date)
    baseline_end = db.Column(db.Date)
    forecast_start = db.Column(db.Date)
    forecast_end = db.Column(db.Date)
    status = db.Column(db.Enum(SprintStatus), default=SprintStatus.PLANNED,
                       nullable=False, index=True)
    accepted_at = db.Column(db.DateTime)
    accepted_by = db.Column(db.String(20))  # explicit / implicit

    contract = db.relationship("Contract", back_populates="sprints")
    milestone = db.relationship("Milestone", foreign_keys=[milestone_id])
    acceptance_items = db.relationship(
        "SprintAcceptanceItem", back_populates="sprint",
        cascade="all, delete-orphan", order_by="SprintAcceptanceItem.seq")
    deliveries = db.relationship(
        "ContractDelivery", back_populates="sprint",
        cascade="all, delete-orphan", order_by="ContractDelivery.cycle_no")


class SprintAcceptanceItem(_Base):
    __tablename__ = "sprint_acceptance_items"
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id", ondelete="CASCADE"),
        nullable=False, index=True)
    seq = db.Column(db.Integer, default=1, nullable=False)
    text = db.Column(db.Text, nullable=False)
    is_met = db.Column(db.Boolean, default=False, nullable=False)
    met_at = db.Column(db.DateTime)
    met_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    note = db.Column(db.Text)
    sprint = db.relationship("ContractSprint", back_populates="acceptance_items")


class ContractPayment(_Base):
    __tablename__ = "contract_payments"
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id", ondelete="SET NULL"),
        index=True)
    title = db.Column(db.String(200), nullable=False)
    percent = db.Column(db.Numeric(5, 2))
    amount = db.Column(db.Numeric(14, 2), default=Decimal("0"), nullable=False)
    trigger = db.Column(db.String(20), default="on_acceptance", nullable=False)
    due_date = db.Column(db.Date)
    status = db.Column(db.Enum(PaymentStatus), default=PaymentStatus.SCHEDULED,
                       nullable=False, index=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"))
    invoiced_at = db.Column(db.DateTime)
    paid_at = db.Column(db.DateTime)
    contract = db.relationship("Contract", back_populates="payments")
    sprint = db.relationship("ContractSprint", foreign_keys=[sprint_id])
    invoice = db.relationship("Invoice", foreign_keys=[invoice_id])
    sprint_links = db.relationship(
        "ContractPaymentSprint", back_populates="payment",
        cascade="all, delete-orphan")


class ContractPaymentSprint(_Base):
    """MARSOUD-CONTRACTS-UX-01 — a payment may be earned by several
    sprints (e.g. 2+3); due only when ALL linked sprints accepted."""
    __tablename__ = "contract_payment_sprints"
    payment_id = db.Column(
        db.Integer, db.ForeignKey("contract_payments.id", ondelete="CASCADE"),
        nullable=False, index=True)
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id", ondelete="CASCADE"),
        nullable=False, index=True)
    payment = db.relationship("ContractPayment", back_populates="sprint_links")
    sprint = db.relationship("ContractSprint", foreign_keys=[sprint_id])
    __table_args__ = (db.UniqueConstraint(
        "payment_id", "sprint_id", name="uq_contract_payment_sprint"),)


class ContractPortalToken(_Base):
    """MARSOUD-CONTRACTS-UX-01 — revocable/expiring client portal link.
    Only the SHA-256 hash is stored; the raw token is shown once."""
    __tablename__ = "contract_portal_tokens"
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True,
                           index=True)
    label = db.Column(db.String(120))
    expires_at = db.Column(db.DateTime)
    revoked_at = db.Column(db.DateTime)
    last_used_at = db.Column(db.DateTime)
    contract = db.relationship("Contract", foreign_keys=[contract_id])

    @property
    def is_active(self):
        if self.revoked_at is not None:
            return False
        return self.expires_at is None or self.expires_at > datetime.utcnow()


class ContractDelivery(_Base):
    __tablename__ = "contract_deliveries"
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id", ondelete="CASCADE"),
        nullable=False, index=True)
    cycle_no = db.Column(db.Integer, nullable=False, default=1)
    delivered_at = db.Column(db.DateTime, nullable=False)
    review_deadline = db.Column(db.Date)
    client_replied_at = db.Column(db.DateTime)
    reply_type = db.Column(db.String(20))  # accepted / issues / no_reply
    issues_text = db.Column(db.Text)
    classification = db.Column(db.String(20))  # defect/change_request/mixed
    fix_days = db.Column(db.Integer)
    fix_deadline = db.Column(db.Date)
    status = db.Column(db.Enum(DeliveryStatus), default=DeliveryStatus.IN_REVIEW,
                       nullable=False, index=True)
    sprint = db.relationship("ContractSprint", back_populates="deliveries")


class ContractChangeRequest(_Base):
    __tablename__ = "contract_change_requests"
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id", ondelete="SET NULL"),
        index=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    days_impact = db.Column(db.Integer, default=0, nullable=False)
    value_impact = db.Column(db.Numeric(14, 2), default=Decimal("0"),
                             nullable=False)
    status = db.Column(db.Enum(ChangeRequestStatus),
                       default=ChangeRequestStatus.PROPOSED, nullable=False,
                       index=True)
    decided_at = db.Column(db.DateTime)
    decided_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    contract = db.relationship("Contract", back_populates="change_requests")
    sprint = db.relationship("ContractSprint", foreign_keys=[sprint_id])


class ContractEvent(_Base):
    """Append-only timeline; no edit/delete from the UI."""
    __tablename__ = "contract_events"
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id", ondelete="SET NULL"),
        index=True)
    event_type = db.Column(db.String(50), nullable=False, index=True)
    actor = db.Column(db.String(20), default="us", nullable=False)
    occurred_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    days_impact = db.Column(db.Integer, default=0, nullable=False)
    cause = db.Column(db.String(40))
    summary = db.Column(db.Text, nullable=False)
    meta = db.Column(db.JSON)
    contract = db.relationship("Contract", back_populates="events")
    sprint = db.relationship("ContractSprint", foreign_keys=[sprint_id])


class ContractEmailLog(_Base):
    """Proof-of-notice log: distinguishes sent / log_only / failed."""
    __tablename__ = "contract_email_log"
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id", ondelete="SET NULL"),
        index=True)
    event_type = db.Column(db.String(50), nullable=False, index=True)
    recipient = db.Column(db.String(300), nullable=False)
    subject = db.Column(db.String(300), nullable=False)
    status = db.Column(db.String(20), nullable=False)  # sent/log_only/failed
    error = db.Column(db.Text)
    sent_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    contract = db.relationship("Contract", back_populates="email_logs")
    sprint = db.relationship("ContractSprint", foreign_keys=[sprint_id])


class ContractReminderSent(_Base):
    """Dedup for cron review/payment reminders (InvoiceReminderSent pattern)."""
    __tablename__ = "contract_reminders_sent"
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    delivery_id = db.Column(
        db.Integer, db.ForeignKey("contract_deliveries.id", ondelete="CASCADE"),
        index=True)
    payment_id = db.Column(
        db.Integer, db.ForeignKey("contract_payments.id", ondelete="CASCADE"),
        index=True)
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id", ondelete="CASCADE"),
        index=True)
    kind = db.Column(db.String(40), nullable=False)
    threshold = db.Column(db.String(40), nullable=False)
    dedupe_key = db.Column(db.String(200), unique=True, index=True)
    __table_args__ = (
        db.UniqueConstraint("delivery_id", "kind", "threshold",
                            name="uq_contract_reminder"),
    )


class ContractTemplate(_Base):
    """MARSOUD-CONTRACTS-SUITE-01 — reusable company contract structure.

    Payload holds relative sprints/acceptance items/payments (percent
    of value, trigger, sprint seq links) and optional internal task
    titles — never customer data."""
    __tablename__ = "contract_templates"
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    payload = db.Column(db.JSON, nullable=False, default=dict)
    source_contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="SET NULL"),
        index=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    deleted_at = db.Column(db.DateTime, index=True)
    deleted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    deletion_reason = db.Column(db.Text)


class AcceptanceMinute(_Base):
    """MARSOUD-CONTRACTS-SUITE-01 — electronic acceptance minute.

    Immutable snapshot generated on sprint/contract acceptance
    (explicit, portal, or implicit). Implicit minutes are worded as
    entitlement minutes, never as deemed conformity."""
    __tablename__ = "contract_acceptance_minutes"
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"),
        nullable=False, index=True)
    sprint_id = db.Column(
        db.Integer, db.ForeignKey("contract_sprints.id",
                                  ondelete="SET NULL"), index=True)
    payment_id = db.Column(
        db.Integer, db.ForeignKey("contract_payments.id",
                                  ondelete="SET NULL"), index=True)
    number = db.Column(db.String(40), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False,
                     default="explicit")  # explicit/portal/implicit/contract
    accepted_at = db.Column(db.DateTime, nullable=False,
                            default=datetime.utcnow)
    snapshot = db.Column(db.JSON, nullable=False, default=dict)
    contract = db.relationship("Contract", foreign_keys=[contract_id])
    sprint = db.relationship("ContractSprint", foreign_keys=[sprint_id])
    payment = db.relationship("ContractPayment", foreign_keys=[payment_id])
    __table_args__ = (db.UniqueConstraint(
        "company_id", "number", name="uq_acceptance_minute_number"),)


class ContractDigestSent(_Base):
    """MARSOUD-CONTRACTS-DIGEST-01 — daily dedupe for the internal
    morning digest. One row per company per local digest date; the
    unique constraint is the race guard against double cron ticks."""
    __tablename__ = "contract_digest_sent"
    digest_date = db.Column(db.Date, nullable=False, index=True)
    recipients_count = db.Column(db.Integer, default=0, nullable=False)
    status = db.Column(db.String(30), nullable=False, default="sent")
    sent_at = db.Column(db.DateTime, nullable=False,
                        default=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint(
        "company_id", "digest_date", name="uq_contract_digest_day"),)
