"""MARSOUD-AGENT-API-01 (Abdelhamid 2026-12-17) — company-level AI
agent integration on top of the existing API token infrastructure.

An agent key is pinned to ONE company, owned by a company user, and
carries limited scopes. Every call additionally requires the owner's
company-role permission for that scope (scopes narrow, never widen),
tenant isolation is strict (company comes from the key, never from
the request), external/financial actions need explicit confirmation,
and every call is audit-logged.
"""
import secrets
from datetime import datetime, timedelta

from app import db
from app.models import ApiToken, AgentApiAuditLog
from app.services.api_tokens import _hash, TOKEN_PREFIX, TOKEN_RANDOM_LEN
from app.services.permissions import has_permission, get_user_role

# scope -> (Arabic label, company-role permission it also requires)
SCOPES = {
    "contracts:read": ("قراءة العقود", "contracts.view"),
    "contracts:write": ("تنفيذ إجراءات عقود", "contracts.manage"),
    "contracts:create": ("إنشاء عقود من قوالب", "contracts.create"),
    "tasks:write": ("إنشاء وتحديث المهام", "tasks.manage"),
    "tasks:read": ("قراءة المهام", "tasks.view"),
    "projects:read": ("قراءة المشاريع", "projects.view"),
    "customers:read": ("قراءة العملاء", "customers.view"),
    "invoices:read": ("قراءة الفواتير", "invoices.view"),
}


class AgentApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def create_agent_key(user, company, name, scopes, expires_days=None,
                     rate_limit_per_minute=60):
    scopes = [s for s in (scopes or []) if s in SCOPES]
    if not name or not name.strip():
        raise AgentApiError("اسم المفتاح مطلوب")
    if not scopes:
        raise AgentApiError("اختر نطاق صلاحية واحدًا على الأقل")
    if get_user_role(user.id, company.id) is None:
        raise AgentApiError("المستخدم ليس عضوًا في الشركة", 403)
    raw = TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_RANDOM_LEN)
    row = ApiToken(
        user_id=user.id, company_id=company.id, name=name.strip()[:120],
        token_hash=_hash(raw), token_prefix=raw[:12] + "…",
        scopes=",".join(scopes),
        expires_at=(datetime.utcnow() + timedelta(days=expires_days)
                    if expires_days else None),
        rate_limit_per_minute=max(1, min(int(rate_limit_per_minute or 60),
                                         600)),
        created_by_id=user.id)
    db.session.add(row)
    db.session.commit()
    return raw, row


def rotate_agent_key(token):
    """Revoke the old key and issue a fresh one with same settings."""
    raw, row = create_agent_key(
        token.user, token.company, token.name, sorted(token.scope_set),
        expires_days=None,
        rate_limit_per_minute=token.rate_limit_per_minute)
    row.expires_at = token.expires_at
    token.revoked_at = datetime.utcnow()
    db.session.commit()
    return raw, row


def verify_agent_token(raw):
    """Resolve a bearer token to a company-pinned agent key or raise.
    Legacy mobile tokens (company NULL / scopes '*') are refused here:
    agent access is opt-in per company with limited scopes."""
    if not raw or not raw.startswith(TOKEN_PREFIX):
        raise AgentApiError("missing or invalid bearer token", 401)
    tok = ApiToken.query.filter_by(token_hash=_hash(raw)).first()
    if tok is None or not tok.is_active:
        raise AgentApiError("missing, revoked or expired bearer token", 401)
    if tok.company_id is None or "*" in tok.scope_set:
        raise AgentApiError(
            "هذا مفتاح API عام — ربط الوكلاء يحتاج مفتاح شركة "
            "بنطاقات محدودة من صفحة «ربط الوكلاء»", 403)
    company = tok.company
    if company is None or not getattr(company, "agent_api_enabled", True):
        raise AgentApiError("ربط الوكلاء موقف لهذه الشركة", 403)
    if not tok.user or not tok.user.is_active:
        raise AgentApiError("inactive user", 401)
    if get_user_role(tok.user_id, tok.company_id) is None:
        raise AgentApiError("صاحب المفتاح لم يعد عضوًا في الشركة", 403)
    # Per-key rate limit from the audit log (DB-backed, process-safe).
    since = datetime.utcnow() - timedelta(minutes=1)
    recent = AgentApiAuditLog.query.filter(
        AgentApiAuditLog.token_id == tok.id,
        AgentApiAuditLog.created_at >= since).count()
    if recent >= (tok.rate_limit_per_minute or 60):
        raise AgentApiError("rate limit exceeded", 429)
    tok.last_used_at = datetime.utcnow()
    db.session.commit()
    return tok


def require_scope(token, scope):
    if scope not in token.scope_set:
        raise AgentApiError(f"المفتاح لا يملك نطاق {scope}", 403)
    _label, permission = SCOPES[scope]
    if not has_permission(permission, user=token.user,
                          company=token.company):
        raise AgentApiError(
            f"دور صاحب المفتاح في الشركة لا يملك صلاحية {permission}",
            403)


def audit(token, method, path, action, scope, status_code, ip=None,
          detail=None):
    row = AgentApiAuditLog(
        company_id=token.company_id if token else None,
        token_id=token.id if token else None,
        user_id=token.user_id if token else None,
        method=method, path=path[:300], action=action, scope=scope,
        status_code=status_code, ip=ip, detail=detail)
    db.session.add(row)
    db.session.commit()
    return row
