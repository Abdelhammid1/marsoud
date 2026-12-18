"""MARSOUD-API-V1 — bearer token lifecycle (generate / verify / revoke).

The raw token is exposed exactly once in the response from
`generate_token()`. After that only the SHA-256 hash is persisted, and
all lookups go through `verify_token()` which uses constant-time
comparison to dodge timing attacks.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Optional, Tuple

from app import db
from app.models import ApiToken


TOKEN_PREFIX = "mrs_live_"
TOKEN_RANDOM_LEN = 32   # bytes-base ~43 url-safe chars


def _hash(raw: str) -> str:
    """SHA-256 hex of the full raw token. Stored in the DB."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_token(user, name: str) -> Tuple[str, ApiToken]:
    """Create a new bearer token for `user`.

    Returns (raw_token, ApiToken_row). The caller MUST surface
    `raw_token` to the user immediately — it cannot be recovered later.
    """
    if not name or not name.strip():
        raise ValueError("اسم المفتاح مطلوب")
    raw = TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_RANDOM_LEN)
    row = ApiToken(
        user_id=user.id,
        name=name.strip()[:120],
        token_hash=_hash(raw),
        token_prefix=raw[:12] + "…",   # e.g. "mrs_live_a1b…"
        scopes="*",
    )
    db.session.add(row)
    db.session.commit()
    return raw, row


# MARSOUD-REALTIME-SPEED-01 (Abdelhamid 2026-12-18) — last_used_at is
# stamped at most once per 5 minutes per token instead of a commit on
# every request (twice, via request_loader + blueprint guard).
LAST_USED_THROTTLE = timedelta(minutes=5)


def verify_token(raw: Optional[str]) -> Optional[ApiToken]:
    """Resolve a raw bearer token to its ApiToken row, or None if it's
    missing/invalid/revoked. Uses constant-time hash comparison via
    `hmac.compare_digest` so the lookup can't be timed.

    Revocation/expiry stay immediate: the DB row is read on every
    request. Within ONE request the verified row is reused from `g`
    (keyed by the request environ identity + token hash, so a reused
    app_context in tests can never leak a verdict into the next
    request) — request_loader and the blueprint guard no longer
    verify (and write) twice.
    """
    if not raw or not raw.startswith(TOKEN_PREFIX):
        return None
    expected = _hash(raw)
    cache_key = None
    try:
        from flask import g, has_request_context, request
        if has_request_context():
            cache_key = (id(request.environ), expected)
            cached = getattr(g, "_verified_api_token", None)
            if cached is not None and cached[0] == cache_key:
                return cached[1]
    except Exception:
        cache_key = None
    tok = ApiToken.query.filter_by(token_hash=expected).first()
    if not tok:
        return None
    if not hmac.compare_digest(tok.token_hash, expected):
        return None
    if tok.revoked_at is not None:
        return None
    if tok.expires_at is not None and tok.expires_at <= datetime.utcnow():
        return None
    if not tok.user or not tok.user.is_active:
        return None
    now = datetime.utcnow()
    if tok.last_used_at is None or \
            now - tok.last_used_at >= LAST_USED_THROTTLE:
        try:
            tok.last_used_at = now
            db.session.commit()
        except Exception:
            db.session.rollback()
    if cache_key is not None:
        try:
            from flask import g
            g._verified_api_token = (cache_key, tok)
            g.api_token_id = tok.id
        except Exception:
            pass
    return tok


def revoke_token(tok: ApiToken) -> ApiToken:
    if tok.revoked_at is None:
        tok.revoked_at = datetime.utcnow()
        db.session.commit()
    return tok
