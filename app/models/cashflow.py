"""MARSOUD-CASHFLOW-FORECAST-01 (Abdelhamid 2026-12-17) — manual
expected cash items for the 13-week forecast (batch D, item 5).

One-off expected in/out the system cannot know about (a loan
disbursement, a tax payment, an owner's injection). Read by
services/cashflow_forecast.py as just another event source; never
posts a journal. Scenarios/what-if toggles are NOT built yet.
"""
from datetime import datetime

from app import db

CASHFLOW_IN = "in"
CASHFLOW_OUT = "out"
CASHFLOW_DIRECTIONS = (CASHFLOW_IN, CASHFLOW_OUT)
CASHFLOW_DIRECTION_LABELS_AR = {CASHFLOW_IN: "داخل", CASHFLOW_OUT: "خارج"}


class CashflowManualItem(db.Model):
    __tablename__ = "cashflow_manual_items"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    direction = db.Column(db.String(3), nullable=False, default=CASHFLOW_OUT)
    amount = db.Column(db.Numeric(15, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False, default="SAR")
    due_date = db.Column(db.Date, nullable=False, index=True)
    note = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    company = db.relationship("Company", foreign_keys=[company_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])

    @property
    def direction_label_ar(self):
        return CASHFLOW_DIRECTION_LABELS_AR.get(self.direction, self.direction)
