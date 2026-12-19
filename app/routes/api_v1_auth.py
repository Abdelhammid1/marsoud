"""MARSOUD-MOBILE-FLUTTER — JSON auth endpoints for the mobile app.

Mounted at /api/v1/auth. Endpoints:

    POST /api/v1/auth/login           — email + password → bearer token
    POST /api/v1/auth/logout          — revoke current bearer token
    POST /api/v1/auth/change-password — old + new → 200 (also usable by web)

Design:
- Login is the only endpoint in the whole `/api/*` tree that must work
  WITHOUT a bearer — it's what mints the bearer in the first place. So
  it lives on its own blueprint (this file), NOT under `api_v1_bp` whose
  before_request forces bearer auth on every route.
- Failed logins bump `User.failed_login_attempts` and lock the account
  for 15 minutes at 5 failures — same policy as `auth.login` (web).
  A locked account rejects even the correct password until the window
  passes, so the "wrong pw is faster than correct pw" timing signal
  can't be used mid-brute-force.
- Tokens are named `mobile:<device>` so they're distinguishable from
  Ibrahim's manually-minted CLI tokens on /settings/api-tokens/.
- All responses follow the `/api/*` JSON error contract enforced by the
  global `_api_http_error` handler in `app/__init__.py`.
"""
import threading
from collections import deque
from datetime import datetime, timedelta

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user

from app import db
from app.models import User
from app.services.api_tokens import (
    generate_token, verify_token, revoke_token,
)
from app.services.password_policy import validate_password


bp = Blueprint("api_v1_auth", __name__)


# ─── Login-attempt throttle ───────────────────────────────────────────
# Complements the per-user 5-strikes-in-15min lockout with a per-IP
# + per-email sliding-window limiter. Solves two attacks the lockout
# alone cannot:
#   · **Password spray**: `POST /login` for many DIFFERENT unknown
#     emails from one IP. The lockout counter intentionally does not
#     bump on unknown emails (that would leak email existence), so
#     without an IP throttle the attacker is unrestricted.
#   · **Targeted lockout DoS**: 5 POSTs to any real email locks that
#     user for 15 minutes. Without an IP throttle a single attacker can
#     enumerate the org's mailing list and knock everyone out.
#
# Keys are (ip, ~) and (~, email); either exhausting its window returns
# 429. In-memory + threading.Lock — same pattern as
# app/services/rate_limit.py, no external cache needed.
_LOGIN_WINDOW_SECS = 60
_LOGIN_MAX_PER_IP = 20            # unique-ish emails per minute per IP
_LOGIN_MAX_PER_EMAIL = 6          # attempts per minute per email
_LOGIN_HISTORY = {}                # key -> deque[datetime]
_LOGIN_LOCK = threading.Lock()


def _login_throttled(key, cap):
    """Sliding-window counter. Returns (True, retry_after_secs) if
    `cap` requests have already landed in the last `_LOGIN_WINDOW_SECS`.
    Also records the current attempt when returning (False, 0), so
    every call counts — a rejected caller cannot dodge the window by
    checking-first."""
    now = datetime.utcnow()
    horizon = now - timedelta(seconds=_LOGIN_WINDOW_SECS)
    with _LOGIN_LOCK:
        dq = _LOGIN_HISTORY.get(key)
        if dq is None:
            dq = deque()
            _LOGIN_HISTORY[key] = dq
        while dq and dq[0] < horizon:
            dq.popleft()
        if len(dq) >= cap:
            oldest = dq[0]
            retry = _LOGIN_WINDOW_SECS - int((now - oldest).total_seconds())
            return True, max(1, retry)
        dq.append(now)
        # Periodic prune of empty keys so the dict doesn't grow forever
        # on a busy public endpoint.
        if len(_LOGIN_HISTORY) > 4096:
            for k in list(_LOGIN_HISTORY.keys()):
                if not _LOGIN_HISTORY[k]:
                    _LOGIN_HISTORY.pop(k, None)
        return False, 0


def _throttle_response(retry_after):
    r = jsonify({
        "error": "rate_limited",
        "retry_after_seconds": retry_after,
    })
    r.status_code = 429
    r.headers["Retry-After"] = str(retry_after)
    return r


# ─── Helpers ──────────────────────────────────────────────────────────
def _err(message, status=400, **extra):
    payload = {"error": message}
    payload.update(extra)
    resp = jsonify(payload)
    resp.status_code = status
    return resp


def _user_public(u):
    """Same shape mobile expects everywhere (matches api_v1._user_brief)."""
    return {"id": u.id, "name": u.full_name, "email": u.email}


def _entry_preference(user, active_companies):
    """MARSOUD-DEFAULT-LAST-COMPANY-01 (2026-12-19) — resolve the
    entry company (last → default → first), remember it as the
    new «last», and return (entry_company, payload_fields).

    ``default_company_id`` keeps its historical meaning («the
    company to open on») so shipped mobile builds keep working;
    the user-chosen default travels as
    ``preferred_default_company_id``."""
    from app.services.company_preference import (
        preference_payload, record_last_company,
        resolve_entry_company)
    entry = resolve_entry_company(user, companies=active_companies)
    if entry:
        record_last_company(user, entry.id, companies=active_companies)
    return entry, preference_payload(user, companies=active_companies)


def _company_public(c, role=None, user=None):
    # MARSOUD-MOBILE-COMPANY-LOGO-01 (2026-09-17) — added logo_url
    # so the mobile top-bar can render the tenant's own mark instead
    # of a plain "م" placeholder.  Resolution order matches how the
    # web templates read it:
    #   1. `logo_url` — the tenant pasted a full URL (custom CDN,
    #      external image host)
    #   2. `logo_path` — an uploaded file on our /static/logos/ path;
    #      returned as an absolute URL rooted at SITE_URL so the
    #      mobile can Image.network it without knowing the API
    #      host layout
    # NULL when the tenant hasn't set either — the mobile falls
    # back to the Marsoud logo, same behaviour as before.
    logo_url = None
    raw = getattr(c, "logo_url", None)
    if raw and str(raw).strip():
        logo_url = str(raw).strip()
    else:
        logo_path = getattr(c, "logo_path", None)
        if logo_path and str(logo_path).strip():
            base = current_app.config.get("SITE_URL", "").rstrip("/")
            rel = str(logo_path).lstrip("/")
            logo_url = f"{base}/{rel}" if base else f"/{rel}"
    from app.services.permissions import ROLE_LABELS_AR
    return {
        "id": c.id,
        "name": c.name,
        "role": role,
        # MARSOUD-MOBILE-UX18-01 (item 12) — Arabic role label.
        "role_label_ar": ROLE_LABELS_AR.get(role, "عضو الشركة"),
        "logo_url": logo_url,
        # MARSOUD-DEFAULT-LAST-COMPANY-01 — switcher star state.
        "is_default": bool(user is not None and getattr(
            user, "default_company_id", None) == c.id),
        "is_last": bool(user is not None and getattr(
            user, "last_company_id", None) == c.id),
    }


# ─── Login ────────────────────────────────────────────────────────────
@bp.route("/login", methods=["POST"])
def login():
    """Body: `{email, password, device_name?}`

    Success: `200 {token, user, companies, default_company_id}`
    - `token` — raw bearer, shown once. Store in flutter_secure_storage.
    - `companies[i].role` — the caller's role in that company (owner /
      admin / hr_manager / employee / …). Mobile uses this to pick nav.
    - `default_company_id` — the company to open on (entry:
      last → user-chosen default → first;
      MARSOUD-DEFAULT-LAST-COMPANY-01). The chosen default itself
      is `preferred_default_company_id`, the last opened is
      `last_company_id`, and `entry_company_id` mirrors
      `default_company_id`. Mobile can override per request via
      `?company_id=N` (same as any api_v1 endpoint).

    Failure:
    - 400 `missing_credentials` — email/password blank
    - 401 `invalid_credentials` — wrong password OR unknown email
      (same message to avoid enumerating valid emails)
    - 403 `account_locked` — 5 failures in 15 min
    - 403 `account_inactive` — pending activation / disabled
    - 403 `no_companies` — user exists but is in zero companies
    """
    body = request.get_json(silent=True) or request.form
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    device = (body.get("device_name") or "").strip()[:40]

    # Throttle BEFORE looking anything up in the DB — cheap probes
    # shouldn't warm caches or waste bcrypt cycles.
    ip = request.headers.get(
        "X-Forwarded-For", request.remote_addr or "unknown"
    ).split(",")[0].strip() or "unknown"
    blocked, retry = _login_throttled(("ip", ip), _LOGIN_MAX_PER_IP)
    if blocked:
        return _throttle_response(retry)
    if email:
        blocked, retry = _login_throttled(
            ("email", email), _LOGIN_MAX_PER_EMAIL)
        if blocked:
            return _throttle_response(retry)

    if not email or not password:
        return _err("missing_credentials", 400)

    user = User.query.filter_by(email=email).first()

    # Lock window check FIRST — reject even a correct password while
    # locked so brute-force can't use timing to distinguish.
    if user and user.locked_until and user.locked_until > datetime.utcnow():
        remaining = int(
            (user.locked_until - datetime.utcnow()).total_seconds() // 60) + 1
        return _err("account_locked", 403,
                    retry_after_minutes=remaining)

    if not user or not user.check_password(password):
        # Only count failed attempts when the user exists — avoid the
        # lockout counter itself becoming an email-enumeration oracle.
        if user:
            user.failed_login_attempts = (
                (user.failed_login_attempts or 0) + 1)
            if user.failed_login_attempts >= 5:
                user.locked_until = datetime.utcnow() + timedelta(minutes=15)
            db.session.commit()
        return _err("invalid_credentials", 401)

    if not user.is_active:
        return _err("account_inactive", 403)

    # Which companies is this user in? Filter out SUSPENDED, mirroring
    # web /login behaviour.
    active_companies = [c for c in user.companies
                        if (c.status or "ACTIVE") != "SUSPENDED"]
    if user.companies and not active_companies and not user.is_superadmin:
        return _err("all_companies_suspended", 403)
    if not active_companies and not user.is_superadmin:
        return _err("no_companies", 403)

    # Resolve role per company through the user_companies association
    # table. Same source of truth the web sidebar reads.
    from app.models.user import user_companies
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.user_id == user.id
        )
    ).fetchall()
    role_by_cid = {r.company_id: r.role for r in rows}

    # Reset failure counter + stamp last-login now that we know it's a
    # real successful login.
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = datetime.utcnow()
    db.session.commit()

    # Pre-flight the same before_request gates the API surface enforces
    # so mobile users don't get a bearer they can't actually use. Each
    # returns 403 with a specific error code the Flutter side humanizes;
    # `web_action_url` points to the web page that resolves it (mobile
    # doesn't yet have verify-email / accept-terms / choose-plan
    # screens, so the current recovery path is a browser hand-off).
    if getattr(user, "is_pending_verification", False):
        return _err("email_verification_required", 403,
                    web_action_url="/auth/verify-pending")
    try:
        from app.services.legal import (
            get_terms_version, has_published_legal,
        )
        if has_published_legal():
            current_v = get_terms_version()
            if current_v and getattr(user, "terms_version", None) != current_v:
                return _err("terms_acceptance_required", 403,
                            web_action_url="/re-accept-terms")
    except Exception:
        # Legal service unavailable at boot → don't block login.
        pass
    # Plan selection is an OWNER-only gate. Applied to the DEFAULT
    # (first) company — if that owner picks a token whose default
    # company still hasn't chosen, they'd 403 on the very first call.
    # MARSOUD-DEFAULT-LAST-COMPANY-01 — entry company is
    # last → default → first; the plan gate follows the company
    # the user will actually open on.
    default_co, _pref = _entry_preference(user, active_companies)
    if (default_co is not None and not default_co.plan_id
            and not default_co.intended_plan_id
            and role_by_cid.get(default_co.id) == "owner"):
        return _err("plan_selection_required", 403,
                    web_action_url="/auth/choose-plan")

    # Mint the token — name it after the device so revoking from the
    # web /settings/api-tokens page is legible.
    token_name = f"mobile:{device or 'unknown'}"
    try:
        raw_token, tok = generate_token(user, token_name)
    except ValueError as e:
        return _err(str(e), 400)

    return jsonify({
        "token": raw_token,
        "token_id": tok.id,
        "user": _user_public(user),
        "companies": [
            _company_public(c, role=role_by_cid.get(c.id), user=user)
            for c in active_companies
        ],
        # MARSOUD-DEFAULT-LAST-COMPANY-01 — default_company_id
        # stays «company to open on» (entry); chosen default and
        # last travel alongside it.
        **_pref,
    })


# ─── Accept updated terms ─────────────────────────────────────────────
# MARSOUD-MOBILE-REACCEPT-TERMS-01 (2026-09-12) — the /login endpoint
# above refuses to mint a bearer when the user's terms_version is
# stale, and today the mobile app just shows an error asking the user
# to "open the browser" — that's neither Apple-compliant nor useful
# to a Google Play reviewer. This endpoint gives the mobile app an
# in-app path to accept updated terms and get its bearer in one go:
#
#   1. Client re-sends email + password + agreed=true
#   2. Server re-checks credentials the same way login does (same
#      throttle, same lockout policy) so this can't be used to skip
#      the brute-force guard
#   3. Server updates user.terms_version + terms_accepted_at
#      + records consent via record_consent() for the audit log
#   4. Server mints the bearer + returns the SAME response shape as
#      /login so the mobile side can reuse its login handler wholesale
@bp.route("/accept-terms", methods=["POST"])
def accept_terms():
    body = request.get_json(silent=True) or request.form
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    agreed = body.get("agreed") in (True, "true", "on", "1", 1)
    device = (body.get("device_name") or "").strip()[:40]

    if not agreed:
        return _err("agreement_required", 400)

    # Same throttle knob as /login so this endpoint can't be used to
    # bypass rate-limits.
    ip = request.headers.get(
        "X-Forwarded-For", request.remote_addr or "unknown"
    ).split(",")[0].strip() or "unknown"
    blocked, retry = _login_throttled(("ip", ip), _LOGIN_MAX_PER_IP)
    if blocked:
        return _throttle_response(retry)
    if email:
        blocked, retry = _login_throttled(
            ("email", email), _LOGIN_MAX_PER_EMAIL)
        if blocked:
            return _throttle_response(retry)

    if not email or not password:
        return _err("missing_credentials", 400)

    user = User.query.filter_by(email=email).first()
    if user and user.locked_until and user.locked_until > datetime.utcnow():
        remaining = int(
            (user.locked_until - datetime.utcnow()).total_seconds() // 60) + 1
        return _err("account_locked", 403,
                    retry_after_minutes=remaining)
    if not user or not user.check_password(password):
        if user:
            user.failed_login_attempts = (
                (user.failed_login_attempts or 0) + 1)
            if user.failed_login_attempts >= 5:
                user.locked_until = datetime.utcnow() + timedelta(minutes=15)
            db.session.commit()
        return _err("invalid_credentials", 401)
    if not user.is_active:
        return _err("account_inactive", 403)

    active_companies = [c for c in user.companies
                        if (c.status or "ACTIVE") != "SUSPENDED"]
    if user.companies and not active_companies and not user.is_superadmin:
        return _err("all_companies_suspended", 403)
    if not active_companies and not user.is_superadmin:
        return _err("no_companies", 403)

    from app.models.user import user_companies
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.user_id == user.id)
    ).fetchall()
    role_by_cid = {r.company_id: r.role for r in rows}

    # Now the actual consent bit — update user + record for audit.
    from app.services.legal import get_terms_version, record_consent
    current_v = get_terms_version()
    user.terms_version = current_v
    user.terms_accepted_at = datetime.utcnow()
    try:
        record_consent(user, source="mobile_reaccept",
                        company_id=(active_companies[0].id
                                     if active_companies else None),
                        document_version=current_v, request=request)
    except Exception:
        # Consent-log failure must not block the login itself.
        import logging
        logging.getLogger("ledgeros.legal").exception(
            "record_consent failed on mobile reaccept for user %s",
            user.id)

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = datetime.utcnow()
    db.session.commit()

    # Still enforce plan-selection AFTER accepting terms, matching what
    # /login does — otherwise an owner without a plan would land on
    # the home screen and start hitting 403s.
    # MARSOUD-DEFAULT-LAST-COMPANY-01 — entry company is
    # last → default → first; the plan gate follows the company
    # the user will actually open on.
    default_co, _pref = _entry_preference(user, active_companies)
    if (default_co is not None and not default_co.plan_id
            and not default_co.intended_plan_id
            and role_by_cid.get(default_co.id) == "owner"):
        return _err("plan_selection_required", 403,
                    web_action_url="/auth/choose-plan")

    token_name = f"mobile:{device or 'unknown'}"
    try:
        raw_token, tok = generate_token(user, token_name)
    except ValueError as e:
        return _err(str(e), 400)

    return jsonify({
        "token": raw_token,
        "token_id": tok.id,
        "user": _user_public(user),
        "companies": [
            _company_public(c, role=role_by_cid.get(c.id), user=user)
            for c in active_companies
        ],
        # MARSOUD-DEFAULT-LAST-COMPANY-01 — default_company_id
        # stays «company to open on» (entry); chosen default and
        # last travel alongside it.
        **_pref,
    })


# ─── Fetch the current terms + privacy content for the mobile UI ──
# MARSOUD-MOBILE-REACCEPT-TERMS-01 — small companion endpoint so the
# accept-terms screen can render the CURRENT (super-admin-published)
# text right inside the mobile UI, no browser handoff required.
@bp.route("/legal", methods=["GET"])
def legal_content():
    from app.services.legal import get_terms_version
    try:
        from app.models import PlatformSetting
        def _get(k):
            r = PlatformSetting.query.filter_by(key=k).first()
            return r.value if r and r.value else ""
        terms_html = _get("terms_content_html")
        privacy_html = _get("privacy_content_html")
    except Exception:
        terms_html = ""
        privacy_html = ""
    # MARSOUD-REALTIME-SPEED-01 — 108KB of legal text revalidated
    # with ETag/304 instead of re-sent on every open.
    from app.services.http_cache import etag_jsonify
    return etag_jsonify({
        "terms_version": get_terms_version(),
        "terms_html": terms_html,
        "privacy_html": privacy_html,
    }, max_age=3600)


# ─── Logout ───────────────────────────────────────────────────────────
@bp.route("/logout", methods=["POST"])
def logout():
    """Revokes the bearer token the request came in with. The raw token
    itself is never persisted, so we resolve it from the header, look up
    the ApiToken row by hash, and set `revoked_at`.

    Idempotent: hitting /logout twice with the same token returns
    `{ok: true}` both times."""
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return _err("missing bearer token", 401)
    tok = verify_token(auth[7:].strip())
    if not tok:
        # Already revoked / invalid — still return OK. A mobile client
        # calling logout on an already-dead token expects success.
        return jsonify({"ok": True})
    revoke_token(tok)
    return jsonify({"ok": True})


# ─── Change password ──────────────────────────────────────────────────
@bp.route("/change-password", methods=["POST"])
def change_password():
    """Body: `{old, new}` — must be authenticated by bearer or session.

    Same password-policy validator the web self-service uses. Reused
    from portal_emp.change_password (hr_self_service.py:398).
    """
    # This endpoint requires an authenticated user. Since it lives on
    # its own blueprint (not api_v1_bp), the before_request bearer
    # gate doesn't run here — enforce auth manually.
    if not current_user.is_authenticated:
        return _err("missing or invalid bearer token", 401)

    # Same throttle shape as /login — an attacker who's captured a bearer
    # can otherwise brute-force `old` at wire speed until they match.
    ip = request.headers.get(
        "X-Forwarded-For", request.remote_addr or "unknown"
    ).split(",")[0].strip() or "unknown"
    blocked, retry = _login_throttled(
        ("chpw-user", current_user.id), _LOGIN_MAX_PER_EMAIL)
    if blocked:
        return _throttle_response(retry)
    blocked, retry = _login_throttled(
        ("chpw-ip", ip), _LOGIN_MAX_PER_IP)
    if blocked:
        return _throttle_response(retry)

    body = request.get_json(silent=True) or request.form
    old = body.get("old") or body.get("old_password") or ""
    new = body.get("new") or body.get("new_password") or ""

    if not current_user.check_password(old):
        return _err("wrong_old_password", 400)
    ok, reason = validate_password(new)
    if not ok:
        return _err(reason, 400)
    if new == old:
        return _err("new_must_differ", 400)

    current_user.set_password(new)
    db.session.commit()
    return jsonify({"ok": True})
