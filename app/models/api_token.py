"""MARSOUD-API-V1 — ApiToken model.

One row per active or revoked bearer token. The raw token is never
stored; only its SHA-256 hash + a short visible prefix for UI display.
"""
from datetime import datetime
from app import db


class ApiToken(db.Model):
    __tablename__ = "api_tokens"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    name = db.Column(db.String(120), nullable=False)
    token_hash = db.Column(db.String(64), nullable=False,
                           unique=True, index=True)
    token_prefix = db.Column(db.String(20), nullable=False)
    scopes = db.Column(db.Text, nullable=False, default="*")
    # MARSOUD-AGENT-API-01 — company-scoped agent keys. Legacy mobile
    # tokens keep company_id NULL + scopes "*"; agent keys always pin
    # one company and carry limited scopes.
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           index=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    rate_limit_per_minute = db.Column(db.Integer, default=60,
                                      nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    last_used_at = db.Column(db.DateTime, nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref(
        "api_tokens",
        order_by="ApiToken.created_at.desc()",
        cascade="all, delete-orphan",
    ))

    company = db.relationship("Company", foreign_keys=[company_id])

    @property
    def is_active(self):
        if self.revoked_at is not None:
            return False
        return self.expires_at is None or self.expires_at > datetime.utcnow()

    @property
    def scope_set(self):
        return {x.strip() for x in (self.scopes or "").split(",")
                if x.strip()}


class AgentApiAuditLog(db.Model):
    """MARSOUD-AGENT-API-01 — one row per agent API call."""
    __tablename__ = "agent_api_audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    token_id = db.Column(db.Integer, db.ForeignKey("api_tokens.id",
                                                  ondelete="SET NULL"),
                         index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)
    method = db.Column(db.String(10), nullable=False)
    path = db.Column(db.String(300), nullable=False)
    action = db.Column(db.String(80), index=True)
    scope = db.Column(db.String(80))
    status_code = db.Column(db.Integer, nullable=False, default=200)
    ip = db.Column(db.String(64))
    detail = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
