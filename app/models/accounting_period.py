"""MARSOUD-ACCOUNTING-PERIOD-CLOSE-01 (Abdelhamid 2026-12-17) —
accounting period close (إقفال الفترة المحاسبية), batch B item 8.

The lock itself lives on ``Company.accounting_locked_through`` (a Date,
NULL = never locked = zero behaviour change). This table is the
immutable audit trail of every close / reopen: who, when, why, the
lock value before/after, and — on close — a JSON snapshot of the
trial-balance totals + per-account base balances as of the locked
date, so a later reopen + edit can be diffed against what was closed.
"""
import enum
from datetime import datetime

from app import db


class PeriodLockAction(str, enum.Enum):
    CLOSE = "CLOSE"
    REOPEN = "REOPEN"
    SUPERADMIN_REOPEN = "SUPERADMIN_REOPEN"

    @property
    def label_ar(self):
        return {
            "CLOSE": "إقفال فترة",
            "REOPEN": "فتح فترة",
            "SUPERADMIN_REOPEN": "فتح طارئ (سوبر أدمن)",
        }[self.value]

    @property
    def badge_class(self):
        return {
            "CLOSE": "bg-emerald-100 text-emerald-800",
            "REOPEN": "bg-amber-100 text-amber-800",
            "SUPERADMIN_REOPEN": "bg-red-100 text-red-800",
        }[self.value]


class AccountingPeriodLockLog(db.Model):
    __tablename__ = "accounting_period_lock_logs"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"),
        nullable=False, index=True)
    action = db.Column(db.String(24), nullable=False, index=True)
    locked_through_before = db.Column(db.Date, nullable=True)
    locked_through_after = db.Column(db.Date, nullable=True)
    reason = db.Column(db.Text, nullable=False)
    # JSON: {as_of, total_debit_base, total_credit_base, balanced,
    #        accounts: [{code, name, debit_base, credit_base, balance}]}
    snapshot_json = db.Column(db.Text, nullable=True)
    actor_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(
        db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    company = db.relationship("Company", backref=db.backref(
        "period_lock_logs", lazy="dynamic"))
    actor = db.relationship("User", foreign_keys=[actor_id])

    @property
    def action_enum(self):
        try:
            return PeriodLockAction(self.action)
        except ValueError:
            return None

    @property
    def label_ar(self):
        e = self.action_enum
        return e.label_ar if e else self.action

    @property
    def badge_class(self):
        e = self.action_enum
        return e.badge_class if e else "bg-slate-100 text-slate-700"
