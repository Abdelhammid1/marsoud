"""MARSOUD-BUDGETS-VARIANCE-01 (Abdelhamid 2026-12-17) — monthly
budgets per cost centre (batch E, item 6).

One Budget per company per month (draft → approved). Each BudgetLine
plans an amount for a cost centre, optionally narrowed to one
account, and typed EXPENSE or REVENUE so planned-vs-actual compares
like with like. Amounts are in the company's base currency; actuals
come from journal lines' *_base columns only.

BudgetEvent is the documented-reason trail: approval, reopening and
any edit of an APPROVED budget require confirmation + a reason and
land here. BudgetAlertLog is the dedup ledger for overrun bells
(one per budget line per threshold level).
"""
from datetime import datetime

from app import db

BUDGET_DRAFT = "DRAFT"
BUDGET_APPROVED = "APPROVED"
BUDGET_STATUSES = (BUDGET_DRAFT, BUDGET_APPROVED)
BUDGET_STATUS_LABELS_AR = {
    BUDGET_DRAFT: "مسودة",
    BUDGET_APPROVED: "معتمدة",
}
BUDGET_STATUS_BADGE = {
    BUDGET_DRAFT: "badge-warning",
    BUDGET_APPROVED: "badge-success",
}

BUDGET_LINE_EXPENSE = "EXPENSE"
BUDGET_LINE_REVENUE = "REVENUE"
BUDGET_LINE_TYPES = (BUDGET_LINE_EXPENSE, BUDGET_LINE_REVENUE)
BUDGET_LINE_TYPE_LABELS_AR = {
    BUDGET_LINE_EXPENSE: "مصروف",
    BUDGET_LINE_REVENUE: "إيراد",
}


class Budget(db.Model):
    __tablename__ = "budgets"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(12), nullable=False,
                       default=BUDGET_DRAFT, index=True)
    notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_at = db.Column(db.DateTime)
    approval_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    company = db.relationship("Company", foreign_keys=[company_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])
    lines = db.relationship(
        "BudgetLine", back_populates="budget",
        cascade="all, delete-orphan", order_by="BudgetLine.id")
    events = db.relationship(
        "BudgetEvent", back_populates="budget",
        cascade="all, delete-orphan", order_by="BudgetEvent.id")

    __table_args__ = (
        db.UniqueConstraint("company_id", "year", "month",
                            name="uq_budget_company_period"),
    )

    @property
    def status_label_ar(self):
        return BUDGET_STATUS_LABELS_AR.get(self.status, self.status)

    @property
    def status_badge_class(self):
        return BUDGET_STATUS_BADGE.get(self.status, "badge-secondary")

    @property
    def is_approved(self):
        return self.status == BUDGET_APPROVED

    @property
    def period_label_ar(self):
        return f"{self.month:02d}/{self.year}"


class BudgetLine(db.Model):
    __tablename__ = "budget_lines"

    id = db.Column(db.Integer, primary_key=True)
    budget_id = db.Column(db.Integer, db.ForeignKey("budgets.id"),
                          nullable=False, index=True)
    # Denormalised tenant key: isolation checks + teardown sweep.
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    cost_center_id = db.Column(
        db.Integer, db.ForeignKey("cost_centers.id"),
        nullable=False, index=True)
    # NULL = whole cost centre for this line_type; set = one account.
    # Mixing both granularities for the same centre+type in one
    # budget is refused in the service (would double-count planned).
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"),
                           nullable=True, index=True)
    line_type = db.Column(db.String(10), nullable=False,
                          default=BUDGET_LINE_EXPENSE)
    planned_amount = db.Column(db.Numeric(15, 2), nullable=False,
                               default=0)
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    budget = db.relationship("Budget", back_populates="lines")
    cost_center = db.relationship(
        "CostCenter", foreign_keys=[cost_center_id])
    account = db.relationship("Account", foreign_keys=[account_id])

    @property
    def line_type_label_ar(self):
        return BUDGET_LINE_TYPE_LABELS_AR.get(
            self.line_type, self.line_type)


class BudgetEvent(db.Model):
    """Append-only documented-reason trail for guarded budget acts."""
    __tablename__ = "budget_events"

    id = db.Column(db.Integer, primary_key=True)
    budget_id = db.Column(db.Integer, db.ForeignKey("budgets.id"),
                          nullable=False, index=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    action = db.Column(db.String(30), nullable=False)
    reason = db.Column(db.Text)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    budget = db.relationship("Budget", back_populates="events")
    actor = db.relationship("User", foreign_keys=[actor_id])


class BudgetAlertLog(db.Model):
    """Dedup ledger: one overrun bell per budget line per threshold
    level. account_key is '' for centre-total lines (NULLs would not
    dedup in a unique constraint)."""
    __tablename__ = "budget_alert_logs"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    budget_id = db.Column(db.Integer, db.ForeignKey("budgets.id"),
                          nullable=False, index=True)
    cost_center_id = db.Column(
        db.Integer, db.ForeignKey("cost_centers.id"), nullable=False)
    account_key = db.Column(db.String(20), nullable=False, default="")
    line_type = db.Column(db.String(10), nullable=False)
    threshold_pct = db.Column(db.Integer, nullable=False)
    consumption_pct = db.Column(db.Numeric(10, 2), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            "company_id", "budget_id", "cost_center_id", "account_key",
            "line_type", "threshold_pct",
            name="uq_budget_alert_dedup"),
    )
