"""MARSOUD-MOBILE-OFFLINE-01 (Abdelhamid 2026-12-17) — batch 6:
server-side idempotency ledger for the mobile offline action queue.

The phone may queue ONLY low-risk, retry-safe actions while offline
(task status change, task comment, WhatsApp internal note). Each
queued action carries a client-generated idempotency key; the first
delivery executes through the same services/permissions as the
online endpoints and records its result here. A retry with the same
key (same company + user) returns the recorded result WITHOUT
re-executing, so a flaky reconnect can never duplicate a comment,
a note, or a status-change notification.

Payments, WhatsApp sends, contract acceptance/delivery and manager
approvals are NEVER queueable — the endpoint refuses them outright
(422 offline_action_forbidden); they require a live connection and
their existing confirm:true guards.
"""
from datetime import datetime

from app import db

# The only action types the offline queue may ever carry.
OFFLINE_ACTION_TYPES = ("task_status", "task_comment",
                        "whatsapp_note")


class MobileOfflineAction(db.Model):
    __tablename__ = "mobile_offline_actions"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id", ondelete="CASCADE"),
        nullable=False, index=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # Client-generated (timestamp + random); unique per
    # company+user so one tenant/user can never replay or probe
    # another's keys.
    idempotency_key = db.Column(db.String(80), nullable=False)
    action_type = db.Column(db.String(32), nullable=False)
    target_type = db.Column(db.String(32), nullable=False)
    target_id = db.Column(db.Integer, nullable=False)
    # JSON of the result returned on first execution.
    result_json = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)

    __table_args__ = (
        db.UniqueConstraint(
            "company_id", "user_id", "idempotency_key",
            name="uq_mobile_offline_company_user_key"),
    )

    def __repr__(self):
        return (f"<MobileOfflineAction {self.action_type} "
                f"company={self.company_id} user={self.user_id}>")
