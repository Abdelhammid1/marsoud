"""MARSOUD-REALTIME-SPEED-01 (Abdelhamid 2026-12-18) — company change
feed: one append-only row per tracked entity change, so the mobile
app can poll `GET /api/v1/changes?since=<cursor>` and refresh only
the surfaces a colleague actually touched, instead of re-fetching
everything or waiting for a manual pull-to-refresh.

Rows carry NO payload beyond (surface, entity id, action) — the app
re-fetches the surface through its normal permission-gated endpoint,
so the feed can never leak a row the caller may not open. Retention
is bounded (see services/change_log.prune_change_log).
"""
from datetime import datetime

from app import db


class CompanyChangeLog(db.Model):
    __tablename__ = "company_change_log"
    __table_args__ = (
        db.Index("ix_change_log_company_id_id", "company_id", "id"),
        db.Index("ix_change_log_company_surface_id",
                 "company_id", "surface", "id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"),
        nullable=False, index=True)
    # Mobile surface key: tasks/leads/whatsapp/approvals/invoices/
    # contracts/customers/notifications/my_day/badges…
    surface = db.Column(db.String(40), nullable=False, index=True)
    entity_type = db.Column(db.String(60), nullable=False)
    entity_id = db.Column(db.Integer, nullable=True)
    # created / updated / deleted
    action = db.Column(db.String(20), nullable=False, default="updated")
    actor_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(
        db.DateTime, default=datetime.utcnow, nullable=False, index=True)
