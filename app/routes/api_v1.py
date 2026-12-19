"""MARSOUD-API-V1 — JSON API for Ibrahim + Claude Code.

All endpoints under `/api/v1/`. Auth is bearer-token only (see
`@login_manager.request_loader` in app/__init__.py). Every response is
JSON; every error is `{"error": "..."}` with the right status code.

Helpers reused from the existing codebase (no logic duplication):
  - tasks_extras.visible_tasks_query / assignee_ids_for / add_comment
  - crm.set_task_status
  - permissions.has_permission

Files under /static/docs are served through `/api/v1/documents/<id>/download`
so the API enforces company + visibility checks instead of relying on the
URL path to act as a secret.
"""
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (
    Blueprint, jsonify, request, g, current_app, send_file, abort,
)
from flask_login import current_user
from sqlalchemy import case, func, or_
from sqlalchemy.orm import joinedload, selectinload

from app import db
from app.models import (
    Project, ProjectStatus, Task, TaskStatus, TaskPriority,
    TaskComment, TaskActivityLog, Document, User, Company, Customer,
    Invoice, InvoiceStatus, PaymentMethod,
    task_assignees,
)
from app.services.tasks_extras import (
    add_comment, visible_tasks_query, assignee_ids_for, is_visible_to,
    TaskError,
)
from app.services.crm import set_task_status, CRMError
from app.services.permissions import has_permission

bp = Blueprint("api_v1", __name__)


# ─── Error helpers ──────────────────────────────────────────────────────
def _err(message, status=400, **extra):
    payload = {"error": message}
    payload.update(extra)
    resp = jsonify(payload)
    resp.status_code = status
    return resp


@bp.errorhandler(404)
def _e404(e):
    return _err("not found", 404)


@bp.errorhandler(405)
def _e405(e):
    return _err("method not allowed", 405)


@bp.errorhandler(500)
def _e500(e):
    return _err("internal error", 500)


# ─── Auth guard ─────────────────────────────────────────────────────────
@bp.before_request
def _require_api_token():
    """Every endpoint requires a valid bearer token.

    MARSOUD-PLAN-SSOT (2026-08-17) — trusts the Authorization header
    as the sole source of truth for bearer identity, never
    `current_user` alone. Flask 2+ binds `flask.g` to the app_context,
    not the request context; a test harness that pushes an app_context
    and then makes multiple test_client requests (or a session-cookie
    login in one call followed by a bearer call in the next) would
    see `g._login_user` leak between requests and falsely authorize
    the bearer call. Verifying the bearer header fresh on every
    request kills that leak.

    Company resolution:
      - `?company_id=N` query param → use that company if the caller is
        a member; 403 otherwise.
      - Otherwise → first company in the token owner's companies.
    """
    # ── Fresh bearer verify ──────────────────────────────────────
    auth = request.headers.get("Authorization", "")
    tok = None
    if auth.startswith("Bearer "):
        raw = auth[7:].strip()
        if raw:
            try:
                from app.services.api_tokens import verify_token
                tok = verify_token(raw)
            except Exception:
                tok = None
    if tok is None:
        return _err("missing or invalid bearer token", 401)
    if not tok.user or not tok.user.is_active:
        return _err("inactive user", 401)
    # MARSOUD-AGENT-API-01 — scoped company agent keys only work on
    # /api/v1/agent/*; they must not unlock the broad mobile API.
    if getattr(tok, "company_id", None) is not None or \
            (tok.scopes or "*") != "*":
        return _err("scoped agent key: use /api/v1/agent/*", 403)

    # ── Load current_user for the view, without polluting session ──
    from flask_login import login_user
    if not (current_user.is_authenticated
            and getattr(current_user, "id", None) == tok.user_id):
        # Directly install on g — do NOT call login_user() with force,
        # which writes session["_user_id"] and lets a proxy leak the
        # bearer-authenticated session to future non-bearer requests.
        g._login_user = tok.user

    # ── Always re-resolve active company from the fresh user ──────
    companies = list(tok.user.companies)
    if not companies:
        return _err("user has no company", 403)
    # MARSOUD-DEFAULT-LAST-COMPANY-01 (2026-12-19) — a suspended /
    # deleted company is never opened through the API, and a
    # request without ?company_id= lands on the entry company
    # (last → default → first) instead of blindly the first one.
    # The preference + companies endpoints stay reachable with a
    # stale company so the app can re-sync itself.
    from app.services.company_preference import (
        is_eligible, resolve_entry_company)
    _pref_endpoints = {
        "api_v1.my_companies",
        "api_v1.set_last_company_preference",
        "api_v1.set_default_company_preference",
    }
    cid_arg = request.args.get("company_id", type=int)
    if cid_arg:
        match = next((c for c in companies if c.id == cid_arg), None)
        if not match:
            return _err(
                f"you are not a member of company {cid_arg}", 403)
        if not is_eligible(match):
            if request.endpoint not in _pref_endpoints:
                return _err("company_suspended", 403)
            g.active_company = resolve_entry_company(
                tok.user, companies=companies) or match
        else:
            g.active_company = match
    else:
        entry = resolve_entry_company(tok.user, companies=companies)
        if entry is None:
            if request.endpoint not in _pref_endpoints:
                return _err("all_companies_suspended", 403)
            entry = companies[0]
        g.active_company = entry

    # ── Rate limit — reuse the token we already verified. ─────────
    token_id = tok.id
    if token_id is not None:
        from app.services.rate_limit import check_and_increment
        ok, retry_after = check_and_increment(token_id)
        if not ok:
            # Log for forensics (ticket asks for this explicitly).
            from flask import current_app
            try:
                current_app.logger.warning(
                    "api rate-limit exceeded: token=%s company=%s "
                    "endpoint=%s ip=%s retry_after=%ss",
                    token_id,
                    g.active_company.id if g.get("active_company") else None,
                    request.endpoint, request.remote_addr,
                    retry_after,
                )
            except Exception:
                pass
            resp = jsonify({
                "success": False,
                "message": "Rate limit exceeded. Please try again later.",
                "retry_after_seconds": retry_after,
            })
            resp.status_code = 429
            resp.headers["Retry-After"] = str(retry_after)
            return resp


# ─── Serializers ────────────────────────────────────────────────────────
def _iso(dt):
    # MARSOUD-REALTIME-SPEED-01 — explicit UTC (Z) for datetimes;
    # naive ISO was parsed as local time by the app («منذ 3 ساعات»).
    from app.services.time import iso_utc
    return iso_utc(dt)


def _user_brief(u):
    if not u:
        return None
    return {"id": u.id, "name": u.full_name, "email": u.email}


def _project_brief(p):
    if not p:
        return None
    return {
        "id": p.id,
        "name": p.name,
        "status": p.status.value if p.status else None,
    }


def _task_counts_for_project(project_id):
    rows = db.session.query(Task.status, db.func.count(Task.id)).filter(
        Task.project_id == project_id,
    ).group_by(Task.status).all()
    out = {s.value.lower(): 0 for s in TaskStatus}
    for status, n in rows:
        out[status.value.lower()] = n
    return out


def _project_full(p, task_counts=None):
    return {
        "id": p.id,
        "name": p.name,
        "status": p.status.value if p.status else None,
        "type": p.type,
        "manager": _user_brief(p.manager),
        "customer": ({"id": p.customer.id, "name": p.customer.name}
                     if p.customer else None),
        "progress_pct": float(p.progress_pct or 0),
        "start_date": p.start_date.isoformat() if p.start_date else None,
        "end_date": p.end_date.isoformat() if p.end_date else None,
        "notes": p.notes,
        "task_counts": (task_counts if task_counts is not None
                        else _task_counts_for_project(p.id)),
        "created_at": _iso(p.created_at),
        "updated_at": _iso(p.updated_at),
    }


def _task_brief(t, assignee_count=None):
    return {
        "id": t.id,
        "title": t.title,
        "status": t.status.value if t.status else None,
        "priority": t.priority.value if t.priority else None,
        "deadline": t.deadline.isoformat() if t.deadline else None,
        "project": _project_brief(t.project),
        "is_overdue": t.is_overdue,
        "assignee_count": (assignee_count if assignee_count is not None
                           else len(assignee_ids_for(t))),
        "created_at": _iso(t.created_at),
    }


def _attachment_brief(doc):
    return {
        "id": doc.id,
        "name": doc.name,
        "size_bytes": doc.size_bytes,
        "mimetype": doc.mimetype,
        "download_url": f"/api/v1/documents/{doc.id}/download",
        "uploaded_by": (_user_brief(doc.uploaded_by)
                         if doc.uploaded_by else None),
        "created_at": _iso(doc.created_at),
    }


def _task_full(t):
    assignee_ids = assignee_ids_for(t)
    users_map = {u.id: u for u in
                 User.query.filter(User.id.in_(assignee_ids)).all()}
    attachments = Document.query.filter_by(
        source_type="TASK", source_id=t.id,
    ).order_by(Document.created_at.desc()).all()
    comments = sorted(t.comments, key=lambda c: c.created_at)
    activity = sorted(t.activity, key=lambda a: a.created_at, reverse=True)
    return {
        "id": t.id,
        "title": t.title,
        "description": t.description,
        "status": t.status.value if t.status else None,
        "priority": t.priority.value if t.priority else None,
        "deadline": t.deadline.isoformat() if t.deadline else None,
        "notes": t.notes,
        "project": _project_brief(t.project),
        "milestone": ({"id": t.milestone.id, "name": t.milestone.name}
                       if t.milestone else None),
        "created_by": _user_brief(t.created_by),
        "assignees": [_user_brief(users_map[uid])
                       for uid in assignee_ids if uid in users_map],
        "is_overdue": t.is_overdue,
        "comments": [{
            "id": c.id,
            "user": _user_brief(c.user),
            "content": c.content,
            "attachment_url": c.attachment_url,
            "attachment_name": c.attachment_name,
            "created_at": _iso(c.created_at),
        } for c in comments],
        "activity": [{
            "id": a.id,
            "action": a.action,
            "user": _user_brief(a.user),
            "before": json.loads(a.before_json) if a.before_json else None,
            "after": json.loads(a.after_json) if a.after_json else None,
            "created_at": _iso(a.created_at),
        } for a in activity],
        "attachments": [_attachment_brief(d) for d in attachments],
        "created_at": _iso(t.created_at),
        "updated_at": _iso(t.updated_at),
        "completed_at": _iso(t.completed_at),
    }


# ─── Visibility helpers ─────────────────────────────────────────────────
def _full_task_visibility():
    return has_permission("tasks.view_all") or (
        has_permission("tasks.manage") and getattr(current_user, "id", 0) > 0
        and _role_in(("owner", "admin"))
    )


def _role_in(roles):
    from app.services.permissions import get_user_role
    return get_user_role(current_user.id, g.active_company.id) in roles


def _pm_project_ids():
    return [r[0] for r in db.session.query(Project.id).filter(
        Project.company_id == g.active_company.id,
        Project.manager_id == current_user.id,
    ).all()]


# ─── Endpoints ──────────────────────────────────────────────────────────
@bp.route("/ping", methods=["GET"])
def ping():
    return jsonify({
        "ok": True,
        "user": _user_brief(current_user),
        "company": {"id": g.active_company.id,
                    "name": g.active_company.name},
        "server_time": _iso(datetime.utcnow()),
    })


@bp.route("/me/companies", methods=["GET"])
def my_companies():
    """List every company the token holder is a member of, with the
    role in each. Use this to discover which company_id to pass on
    subsequent calls (e.g. /api/v1/projects?company_id=N).

    MARSOUD-DEFAULT-LAST-COMPANY-01 (2026-12-19) — suspended /
    deleted companies are no longer listed (they cannot be
    opened), each row carries logo_url + is_default/is_last, and
    the payload carries the preference block so session restore
    can open on the entry company (last → default → first)."""
    from app.models.user import user_companies
    from app.models import Company
    from app.services.company_preference import (
        is_eligible, preference_payload)
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.user_id == current_user.id,
        )
    ).fetchall()
    out = []
    eligible = []
    for r in rows:
        c = db.session.get(Company, r.company_id)
        if not c or not is_eligible(c):
            continue
        eligible.append(c)
        from app.services.permissions import ROLE_LABELS_AR
        from app.routes.api_v1_auth import _company_public
        row = _company_public(c, role=r.role, user=current_user)
        row["is_active_company_for_request"] = bool(
            g.active_company and g.active_company.id == c.id)
        out.append(row)
    payload = {"count": len(out), "companies": out}
    payload.update(preference_payload(current_user, companies=eligible))
    return jsonify(payload)


# ─── MARSOUD-DEFAULT-LAST-COMPANY-01 (2026-12-19) ────────────────────
# Per-user company preference, synced web + mobile. The mobile
# switcher reports every switch to /last immediately and stars a
# default through /default; both validate active membership, so a
# user can only ever point at their own openable companies.
def _company_preference_write(kind):
    from app.services.company_preference import (
        is_eligible, preference_payload, record_last_company,
        set_default_company)
    body = request.get_json(silent=True) or {}
    company_id = body.get("company_id")
    if company_id is not None:
        try:
            company_id = int(company_id)
        except (TypeError, ValueError):
            return _err("invalid_company_id", 400)
    member_ids = {c.id for c in current_user.companies}
    if company_id is not None and company_id not in member_ids:
        return _err("not_a_member", 403)
    if company_id is not None:
        company = next(c for c in current_user.companies
                       if c.id == company_id)
        if not is_eligible(company):
            return _err("company_suspended", 403)
    if kind == "last":
        if company_id is None:
            return _err("missing_company_id", 400)
        record_last_company(current_user, company_id)
    else:
        set_default_company(current_user, company_id)
    payload = {"ok": True}
    payload.update(preference_payload(current_user))
    return jsonify(payload)


@bp.route("/me/company-preference/last", methods=["POST"])
def set_last_company_preference():
    """Body: {company_id} — remember the last opened company."""
    return _company_preference_write("last")


@bp.route("/me/company-preference/default", methods=["POST"])
def set_default_company_preference():
    """Body: {company_id} sets the default; {company_id: null}
    clears it."""
    return _company_preference_write("default")


@bp.route("/me/tasks", methods=["GET"])
def my_tasks_global():
    """MARSOUD — every task in the system where the token holder is the
    primary assignee (assigned_to_id) OR a multi-assignee member.
    Scope intentionally crosses company boundaries — if Abdelhamid in
    company A assigned a ticket to ibrahimfakhreyams@gmail.com, this
    surfaces it even when Ibrahim isn't a member of company A.

    Useful for "show me everything I owe" dashboards. To get the full
    detail (comments / attachments / activity) follow up with
    `/api/v1/tasks/<id>?company_id=<task_company_id>` — the response
    includes the company_id for each row so you know which to use.

    Query params:
      status=...           optional filter (TODO / IN_PROGRESS / REVIEW /
                            DONE / BLOCKED)
      include_archived=1   include archived rows too (default: exclude)
      limit=N              cap at 200
    """
    from app.models import Task, TaskStatus, task_assignees as _ta, Company
    status_arg = (request.args.get("status") or "").strip()
    include_archived = request.args.get("include_archived", "0") == "1"
    # MARSOUD-MOBILE-UX18-01 (2026-12-18, items 2+4) — instant
    # search (q) + limit/offset/total so the list never stops
    # silently at a cap.
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        offset = max(int(request.args.get("offset", 0)), 0)
    except (TypeError, ValueError):
        return _err("limit/offset must be integers", 400)

    # Build the OR(primary, multi-assignee) base, no company filter.
    sub = db.session.query(_ta.c.task_id).filter(
        _ta.c.user_id == current_user.id,
    )
    q = Task.query.filter(or_(
        Task.assigned_to_id == current_user.id,
        Task.id.in_(sub),
    ))
    if not include_archived:
        q = q.filter(Task.archived_at.is_(None))
    # MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 4) — web parity:
    # future-scheduled TODO tasks (contract sprint tasks) are hidden
    # by default on the web list; mobile showed them, which read as
    # "a task that doesn't exist on the web". ?show_scheduled=1 opts in.
    if request.args.get("show_scheduled", "0") != "1":
        from datetime import date as _date
        from app.models import TaskStatus as _TS
        q = q.filter(or_(
            Task.start_date.is_(None),
            Task.start_date <= _date.today(),
            Task.status != _TS.TODO,
        ))
    if status_arg:
        try:
            q = q.filter(Task.status == TaskStatus[status_arg])
        except KeyError:
            return _err(f"unknown status: {status_arg}", 400)
    q_arg = (request.args.get("q") or "").strip()
    if q_arg:
        q = q.filter(Task.title.ilike(f"%{q_arg}%"))
    total = q.count()
    tasks = (q.options(joinedload(Task.project),
                       joinedload(Task.created_by))
             .order_by(Task.deadline.asc().nullslast(),
                       Task.created_at.desc())
             .offset(offset).limit(limit).all())
    # Resolve every distinct company in one go for the response payload.
    cid_set = {t.company_id for t in tasks}
    companies = {c.id: c for c in
                  Company.query.filter(Company.id.in_(cid_set)).all()}

    def _row(t):
        c = companies.get(t.company_id)
        return {
            "id": t.id,
            "title": t.title,
            "status": t.status.value if t.status else None,
            "priority": t.priority.value if t.priority else None,
            "deadline": t.deadline.isoformat() if t.deadline else None,
            "start_date": t.start_date.isoformat()
            if getattr(t, "start_date", None) else None,
            "is_overdue": t.is_overdue,
            "project": _project_brief(t.project),
            # Critical for cross-company follow-ups: tells the caller
            # which company_id to pass when fetching task detail.
            "company": ({"id": c.id, "name": c.name} if c else
                         {"id": t.company_id, "name": None}),
            "created_by": _user_brief(t.created_by),
            "created_at": _iso(t.created_at),
            "archived_at": _iso(t.archived_at),
        }
    return jsonify({
        "count": len(tasks), "total": total,
        "limit": limit, "offset": offset,
        "tasks": [_row(t) for t in tasks],
    })


def _me_payload():
    from app.services.permissions import get_user_role, P, _IMPLIES
    from app.services.plan_snapshot import plan_snapshot
    role = get_user_role(current_user.id, g.active_company.id)
    # List every permission this user has (via DB-backed role + legacy)
    perms = sorted([code for code in P
                    if has_permission(code)])
    # MARSOUD-PLAN-SSOT (2026-08-17) — include the plan snapshot so
    # mobile clients + third-party integrations read the plan from
    # the SAME single source of truth the web uses. Trial is a
    # subscription STATUS, not a plan — never returns "Free".
    ps = plan_snapshot(g.active_company)
    # MARSOUD-MOBILE-FOUNDATION-CRM-01 — mobile navigation uses the
    # same unified access decision as web (permission + plan +
    # platform/company overrides), not role guesses in Flutter.
    from app.services.access import can_access
    _mobile_endpoints = {
        "customers": "customers.index",
        "leads": "leads.index",
        "whatsapp": "whatsapp_inbox.index",
        "contracts": "contracts.index",
        "invoices": "invoices.index",
        "projects": "projects.index",
        "tasks": "tasks.index",
        # MARSOUD-MOBILE-UX18-01 (item 14, 2026-12-18) — honest
        # navigation: drawer / home / «المزيد» hide what the
        # role+plan cannot open instead of showing everything
        # and letting the employee hit an error.
        "treasury": "treasury.index",
        "inventory": "inventory.index",
        "hr": "hr.index",
        "settings": "users.index",
    }
    access = {}
    for key, endpoint in _mobile_endpoints.items():
        allowed, reason = can_access(endpoint, current_user,
                                     g.active_company)
        access[key] = {"allowed": bool(allowed), "reason": reason}
    # MARSOUD-MOBILE-APPROVALS-REPORTS-01 — approvals/reports are
    # multi-module surfaces: visible when ANY of their gated
    # types/sections is allowed (each item re-checks server-side).
    _appr = _approvals_access_map()
    access["approvals"] = {
        "allowed": any(v["allowed"] for v in _appr.values()),
        "reason": None if any(v["allowed"] for v in _appr.values())
        else "permission",
    }
    # MARSOUD-MOBILE-AGENTS-01 — visible when ANY of the three
    # distinct agents is allowed (each re-checks server-side).
    _agents = _agents_access_map()
    access["agents"] = {
        "allowed": any(v["allowed"] for v in _agents.values()),
        "reason": None if any(v["allowed"]
                              for v in _agents.values())
        else "permission",
    }
    _rep = _reports_access()
    access["reports"] = {
        "allowed": any(v["allowed"] for v in _rep.values()),
        "reason": None if any(v["allowed"] for v in _rep.values())
        else "permission",
    }
    # Item 14 — hr.index is role-gated by @hr_required (no
    # permission stamp for can_access to read) and settings is
    # users.view; apply those gates on top of plan access.
    if role not in ("owner", "admin", "hr_manager") \
            and not getattr(current_user, "is_superadmin", False):
        access["hr"] = {"allowed": False, "reason": "permission"}
    if not has_permission("users.view"):
        access["settings"] = {"allowed": False,
                              "reason": "permission"}
    # Item 14 — «المزيد» badges: real waiting counts, only for
    # surfaces this user may open.
    badges = {}
    try:
        from app.models import Notification
        badges["notifications"] = Notification.query.filter_by(
            user_id=current_user.id,
            company_id=g.active_company.id,
        ).filter(Notification.read_at.is_(None)).count()
    except Exception:
        badges["notifications"] = 0
    if access["approvals"]["allowed"]:
        badges["approvals"] = sum(
            _pending_approvals_query(k).count()
            for k in _APPROVAL_TYPES if _appr[k]["allowed"])
    if access["whatsapp"]["allowed"]:
        try:
            from app.models.whatsapp import WhatsAppConversation
            badges["whatsapp"] = WhatsAppConversation.query.filter(
                WhatsAppConversation.company_id
                == g.active_company.id,
                WhatsAppConversation.unread_count > 0).count()
        except Exception:
            badges["whatsapp"] = 0
    # MARSOUD-DEFAULT-LAST-COMPANY-01 (2026-12-19) — preference
    # block so a refreshed session knows the chosen default, the
    # last opened company, and the entry company to open on.
    from app.services.company_preference import preference_payload
    _pref = preference_payload(current_user)
    return {
        "user": _user_brief(current_user),
        "company": {"id": g.active_company.id,
                    "name": g.active_company.name,
                    "base_currency": g.active_company.base_currency},
        "company_preference": _pref,
        "entry_company_id": _pref["entry_company_id"],
        "preferred_default_company_id":
            _pref["preferred_default_company_id"],
        "last_company_id": _pref["last_company_id"],
        "role": role,
        "permissions": perms,
        "access": access,
        "badges": badges,
        "subscription": {
            "plan_code":    ps["plan_code"],
            "plan_name_ar": ps["plan_name_ar"],
            "status":       ps["status"],
            "access_mode":  ps["access_mode"],
            "trial_ends_at": _iso(ps["trial_ends_at"]),
            "subscription_started_at": _iso(ps["subscription_started_at"]),
            "subscription_expires_at": _iso(ps["subscription_expires_at"]),
            "warning_days_left": ps["warning_days_left"],
        },
    }


@bp.route("/me", methods=["GET"])
def me():
    from app.services.http_cache import etag_jsonify
    return etag_jsonify(_me_payload(), max_age=30)


def _meetings_week_payload():
    """Next 7 days of meetings for /home (same sources as the
    meetings screen: calendar events + lead-activity meetings)."""
    from app.models import CalendarEvent, Lead
    from app.models.crm_expansion import LeadActivity, LeadActivityType
    now = datetime.utcnow()
    horizon = now + timedelta(days=7)
    events = (CalendarEvent.query.filter(
        CalendarEvent.company_id == g.active_company.id,
        CalendarEvent.is_deleted.is_(False),
        CalendarEvent.starts_at >= now,
        CalendarEvent.starts_at <= horizon)
        .order_by(CalendarEvent.starts_at.asc()).limit(20).all())
    lead_meetings = (LeadActivity.query
                     .join(Lead, LeadActivity.lead_id == Lead.id)
                     .filter(
                         LeadActivity.company_id
                         == g.active_company.id,
                         LeadActivity.type
                         == LeadActivityType.MEETING,
                         Lead.assigned_to_id == current_user.id,
                         Lead.deleted_at.is_(None),
                         LeadActivity.activity_date >= now,
                         LeadActivity.activity_date <= horizon)
                     .order_by(LeadActivity.activity_date.asc())
                     .limit(20).all())
    rows = [{
        "id": e.id, "source": "calendar_event", "title": e.title,
        "starts_at": _iso(e.starts_at), "ends_at": _iso(e.ends_at),
        "location": e.location, "lead_id": None,
    } for e in events] + [{
        "id": a.id, "source": "lead_activity",
        "title": a.subject or "اجتماع مع عميل محتمل",
        "starts_at": _iso(a.activity_date), "ends_at": None,
        "location": None, "lead_id": a.lead_id,
    } for a in lead_meetings]
    rows.sort(key=lambda r: r["starts_at"] or "")
    return rows[:20]


@bp.route("/home", methods=["GET"])
def home():
    """MARSOUD-REALTIME-SPEED-01 — one round trip for app open:
    capabilities/badges (same payload as /me) + «يومي» + this week's
    meetings + the change-feed cursor to start polling from."""
    from app.services.change_log import feed_enabled, latest_cursor
    me_payload = _me_payload()
    return jsonify({
        "me": me_payload,
        "badges": me_payload.get("badges", {}),
        "my_day": _my_day_payload(),
        "meetings_week": _meetings_week_payload(),
        "change_feed_enabled": feed_enabled(g.active_company.id),
        "change_cursor": latest_cursor(g.active_company.id),
        "server_time": _iso(datetime.utcnow()),
    })


@bp.route("/changes", methods=["GET"])
def changes():
    """MARSOUD-REALTIME-SPEED-01 — company change feed polling.

    ``?since=<cursor>`` returns only the surfaces/entities that
    changed after the cursor (company-isolated), fresh badge counts,
    and the new cursor. ``since=0`` (first poll) returns just the
    current cursor + badges. ETag/304 when nothing changed, so an
    idle poller costs one indexed query and an empty body.
    """
    from app.models.change_log import CompanyChangeLog
    from app.services.change_log import feed_enabled, prune_change_log
    from app.services import perf_cache
    try:
        since = max(0, int(request.args.get("since", 0)))
    except (TypeError, ValueError):
        return _err("since must be an integer cursor", 400)
    cid = g.active_company.id
    if not feed_enabled(cid):
        return jsonify({
            "enabled": False, "cursor": since, "changes": [],
            "surfaces": [], "badges": _badges_payload(),
            "server_time": _iso(datetime.utcnow()),
        })
    # Bounded retention, throttled to once an hour per company.
    prune_key = f"change_log_prune:{cid}"
    if perf_cache.get(prune_key) is None:
        perf_cache.set(prune_key, True, 3600)
        try:
            prune_change_log(cid)
        except Exception:
            db.session.rollback()
    rows = []
    if since:
        rows = (CompanyChangeLog.query.filter(
            CompanyChangeLog.company_id == cid,
            CompanyChangeLog.id > since)
            .order_by(CompanyChangeLog.id.asc()).limit(200).all())
    from app.services.change_log import latest_cursor
    cursor = rows[-1].id if rows else max(since, latest_cursor(cid))
    # Collapse to the latest action per entity; surfaces are what the
    # app invalidates, entities let it patch/remove single rows.
    by_entity = {}
    for r in rows:
        by_entity[(r.surface, r.entity_type, r.entity_id)] = r
    payload = {
        "enabled": True,
        "cursor": cursor,
        "has_more": len(rows) == 200,
        "surfaces": sorted({r.surface for r in rows}),
        "changes": [{
            "surface": r.surface, "entity_type": r.entity_type,
            "entity_id": r.entity_id, "action": r.action,
            "at": _iso(r.created_at),
        } for r in by_entity.values()],
        "badges": _badges_payload(),
        "server_time": _iso(datetime.utcnow()),
    }
    from app.services.http_cache import etag_jsonify
    # server_time changes every poll; exclude it from the ETag by
    # hashing only the stable part via a trimmed payload copy.
    stable = {k: v for k, v in payload.items() if k != "server_time"}
    resp = etag_jsonify(stable, max_age=0)
    if resp.status_code == 200:
        resp = jsonify(payload)
        resp.headers["ETag"] = etag_jsonify(stable, max_age=0).headers["ETag"]
        resp.headers["Cache-Control"] = "private, max-age=0, must-revalidate"
    return resp


@bp.route("/company/change-feed", methods=["POST"])
def company_change_feed_toggle():
    """MARSOUD-REALTIME-SPEED-01 — company owner/admin switch for the
    change feed (the superadmin kill switch still overrides)."""
    from app.services.permissions import get_user_role
    role = get_user_role(current_user.id, g.active_company.id)
    if role not in ("owner", "admin") and not getattr(
            current_user, "is_superadmin", False):
        return _err("ليست لديك صلاحية تغيير إعدادات الشركة", 403,
                    reason="permission")
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("enabled"), bool):
        return _err("enabled must be true or false", 400)
    g.active_company.change_feed_enabled = body["enabled"]
    db.session.commit()
    from app.services.change_log import feed_enabled, invalidate_company
    invalidate_company(g.active_company.id)
    return jsonify({
        "ok": True,
        "change_feed_enabled": bool(
            g.active_company.change_feed_enabled),
        "effective_enabled": feed_enabled(g.active_company.id),
        "superadmin_disabled": bool(getattr(
            g.active_company, "change_feed_superadmin_disabled",
            False)),
    })


def _badges_payload():
    """Badge counts for surfaces this user may open (same gates as
    /me). Used by /changes so polling also refreshes «المزيد»."""
    badges = {}
    try:
        from app.models import Notification
        badges["notifications"] = Notification.query.filter_by(
            user_id=current_user.id,
            company_id=g.active_company.id,
        ).filter(Notification.read_at.is_(None)).count()
    except Exception:
        badges["notifications"] = 0
    try:
        appr = _approvals_access_map()
        if any(v["allowed"] for v in appr.values()):
            badges["approvals"] = sum(
                _pending_approvals_query(k).count()
                for k in _APPROVAL_TYPES if appr[k]["allowed"])
    except Exception:
        pass
    try:
        from app.services.access import can_access
        allowed, _reason = can_access(
            "whatsapp_inbox.index", current_user, g.active_company)
        if allowed:
            from app.models.whatsapp import WhatsAppConversation
            badges["whatsapp"] = WhatsAppConversation.query.filter(
                WhatsAppConversation.company_id
                == g.active_company.id,
                WhatsAppConversation.unread_count > 0).count()
    except Exception:
        pass
    return badges


# ─── Customers (CRM) ─────────────────────────────────────────────
# MARSOUD-MOBILE-FOUNDATION-CRM-01 — first company CRM surface in
# the mobile API. Read-only in this batch; creation/conversion stay
# on web until their guarded write batch. Company isolation is in
# every query, and access uses can_access(customers.index) so role
# permission, plan module/sub-item and overrides all apply exactly
# as on web.
def _customer_brief(c, balance=None):
    return {
        "id": c.id,
        "name": c.name,
        "contact_person": c.contact_person,
        "email": c.email,
        "phone": c.phone,
        "whatsapp_username": c.whatsapp_username,
        "address": c.address,
        "tax_number": c.tax_number,
        "is_active": bool(c.is_active),
        "balance": float(balance if balance is not None
                         else (c.balance or 0)),
        # MARSOUD-REALTIME-SPEED-01 — active company currency instead
        # of a lazy c.company load per row.
        "currency": (g.active_company.base_currency
                     if g.get("active_company") else None),
        "sales_rep_id": c.sales_rep_id,
        "commission_rate": (float(c.commission_rate)
                            if c.commission_rate is not None else None),
        "sales_rep": _user_brief(c.sales_rep),
        "created_at": _iso(c.created_at),
    }


def _customers_access_or_error():
    from app.services.access import can_access
    allowed, reason = can_access("customers.index", current_user,
                                 g.active_company)
    if allowed:
        return None
    return _err("customers access denied", 403, reason=reason)


@bp.route("/crm/counts", methods=["GET"])
def crm_counts():
    """MARSOUD-MOBILE-REALTIME-SCREENS-01 (plan ب3) — CRM hub
    counters in ONE request instead of fetching 50 leads plus a
    customers page just to count them. Same visibility rules as
    the lists themselves; a surface the user cannot open counts
    as null (the card hides its number), never leaks a total."""
    from app.models.crm import Lead
    leads = None
    from app.services.access import can_access
    allowed, _reason = can_access("leads.index", current_user,
                                  g.active_company)
    if allowed:
        q = Lead.query.filter(
            Lead.company_id == g.active_company.id,
            Lead.deleted_at.is_(None))
        if not has_permission("leads.view_all"):
            q = q.filter(Lead.assigned_to_id == current_user.id)
        leads = q.count()
    customers = None
    if _customers_access_or_error() is None:
        customers = Customer.query.filter(
            Customer.company_id == g.active_company.id,
            Customer.is_active.is_(True)).count()
    return jsonify({"leads": leads, "customers": customers})


@bp.route("/customers", methods=["GET"])
def customers_list():
    denied = _customers_access_or_error()
    if denied:
        return denied
    q = (request.args.get("q") or "").strip()
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        offset = max(int(request.args.get("offset", 0)), 0)
    except (TypeError, ValueError):
        return _err("limit/offset must be integers", 400)
    query = Customer.query.filter(
        Customer.company_id == g.active_company.id)
    if request.args.get("active", "1") != "0":
        query = query.filter(Customer.is_active.is_(True))
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            Customer.name.ilike(like),
            Customer.contact_person.ilike(like),
            Customer.email.ilike(like),
            Customer.phone.ilike(like),
            Customer.whatsapp_username.ilike(like),
        ))
    total = query.count()
    rows = (query.options(joinedload(Customer.sales_rep),
                          joinedload(Customer.account))
            .order_by(Customer.name.asc(), Customer.id.asc())
            .offset(offset).limit(limit).all())
    # MARSOUD-REALTIME-SPEED-01 — legacy customers (no sub-account)
    # summed ALL their invoices per row; batch that fallback in one
    # GROUP BY. Account-backed balances use the per-request rollup.
    legacy_ids = [c.id for c in rows if not c.account_id]
    legacy_balances = {}
    if legacy_ids:
        legacy_balances = dict(db.session.query(
            Invoice.customer_id,
            func.coalesce(func.sum(
                Invoice.total - Invoice.paid_amount), 0))
            .filter(Invoice.customer_id.in_(legacy_ids),
                    Invoice.status.notin_((InvoiceStatus.CANCELLED,
                                           InvoiceStatus.REFUNDED)))
            .group_by(Invoice.customer_id).all())
    return jsonify({
        "count": len(rows), "total": total,
        "limit": limit, "offset": offset,
        "customers": [_customer_brief(
            c, balance=(float(legacy_balances.get(c.id, 0))
                        if not c.account_id else None))
            for c in rows],
    })


@bp.route("/customers/<int:customer_id>", methods=["GET"])
def customer_detail(customer_id):
    denied = _customers_access_or_error()
    if denied:
        return denied
    c = (Customer.query.options(joinedload(Customer.sales_rep),
                                joinedload(Customer.account))
         .filter_by(id=customer_id,
                    company_id=g.active_company.id).first())
    if not c:
        return _err("customer not found", 404)
    return jsonify({"customer": _customer_brief(c)})

# ─── Mobile write parity (trial fixes) ───────────────────────────
# MARSOUD-MOBILE-TRIAL-FIXES-01 (Abdelhamid 2026-12-18) — items
# 13/14/16/19/23: customers create/edit/delete, invoice create +
# send-draft, acceptance-item toggle. Every endpoint reuses the
# exact web services/permissions (partners.manage, invoices.create,
# invoices.send, contracts.manage) and company isolation; the
# first-payment recognition rule lives in post_invoice_to_ledger
# and is untouched. External/financial sends require confirm:true.

def _customer_write_or_error():
    denied = _customers_access_or_error()
    if denied:
        return denied
    if not has_permission("partners.manage"):
        return _err("ليست لديك صلاحية إدارة العملاء", 403,
                    reason="permission")
    return None


def _apply_customer_body(c, body):
    from app.services.leads_automation import validate_whatsapp_username
    wa_user, wa_err = validate_whatsapp_username(
        body.get("whatsapp_username"))
    if wa_err:
        return wa_err
    c.name = (body.get("name") or "").strip()
    c.contact_person = (body.get("contact_person") or "").strip() or None
    c.email = (body.get("email") or "").strip() or None
    c.phone = (body.get("phone") or "").strip() or None
    c.whatsapp_username = wa_user
    c.address = (body.get("address") or "").strip() or None
    c.tax_number = (body.get("tax_number") or "").strip() or None
    rep = body.get("sales_rep_id")
    if rep in (None, ""):
        c.sales_rep_id = None
    else:
        try:
            rep_id = int(rep)
        except (TypeError, ValueError):
            return "اختر مندوب مبيعات صحيحًا"
        from app.models.user import user_companies
        member = db.session.execute(
            user_companies.select().where(
                user_companies.c.company_id == g.active_company.id,
                user_companies.c.user_id == rep_id)).first()
        rep_user = db.session.get(User, rep_id)
        if (member is None or rep_user is None
                or not rep_user.is_active
                or rep_user.linked_customer_id is not None):
            return "مندوب المبيعات لا يخص شركتك"
        c.sales_rep_id = rep_id
    rate = body.get("commission_rate")
    try:
        rate = float(rate) if rate not in (None, "") else None
    except (TypeError, ValueError):
        rate = None
    c.commission_rate = rate if rate is not None and 0 <= rate <= 100 else None
    return None


@bp.route("/customers/options", methods=["GET"])
def customer_options():
    """Web customer-form parity: eligible sales reps for this company."""
    denied = _customers_access_or_error()
    if denied:
        return denied
    from app.routes.customers import _company_reps
    from app.services.http_cache import etag_jsonify
    return etag_jsonify({
        "sales_reps": [_user_brief(u) for u in _company_reps()],
        "currency": g.active_company.base_currency,
    }, max_age=300)


@bp.route("/customers", methods=["POST"])
def customer_create():
    denied = _customer_write_or_error()
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    c = Customer(company_id=g.active_company.id, name="")
    err = _apply_customer_body(c, body)
    if err:
        return _err(err, 400)
    if not c.name:
        return _err("اسم العميل مطلوب", 400)
    db.session.add(c)
    db.session.flush()
    try:
        from app.services.subsidiary import ensure_customer_account
        ensure_customer_account(c)
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        return _err(f"تعذّر إنشاء الحساب الفرعي للعميل: {e}", 400)
    ob = body.get("opening_balance")
    try:
        ob_amount = float(ob) if ob not in (None, "") else 0.0
    except (TypeError, ValueError):
        ob_amount = 0.0
    if abs(ob_amount) > 0.001:
        from app.services.subsidiary import (
            record_customer_opening_balance)
        from app.services.ledger import LedgerError
        try:
            record_customer_opening_balance(
                c, ob_amount, created_by=current_user.id)
        except LedgerError as e:
            db.session.rollback()
            return _err(str(e), 400)
    db.session.commit()
    try:
        from app.services.activity import log_action
        log_action(action_type="CREATE", entity_type="customer",
                   entity_id=c.id, entity_label=c.name,
                   company_id=c.company_id)
    except Exception:
        pass
    return jsonify({"ok": True, "customer": _customer_brief(c)}), 201


@bp.route("/customers/<int:customer_id>", methods=["PUT", "PATCH"])
def customer_update(customer_id):
    denied = _customer_write_or_error()
    if denied:
        return denied
    c = (Customer.query.options(joinedload(Customer.sales_rep),
                                joinedload(Customer.account))
         .filter_by(id=customer_id,
                    company_id=g.active_company.id).first())
    if not c:
        return _err("customer not found", 404)
    body = request.get_json(silent=True) or {}
    err = _apply_customer_body(c, body)
    if err:
        db.session.rollback()
        return _err(err, 400)
    if not c.name:
        db.session.rollback()
        return _err("اسم العميل مطلوب", 400)
    if "is_active" in body:
        c.is_active = bool(body["is_active"])
    db.session.commit()
    return jsonify({"ok": True, "customer": _customer_brief(c)})


@bp.route("/customers/<int:customer_id>", methods=["DELETE"])
def customer_delete(customer_id):
    """Delete = deactivate when the customer has financial history
    (invoices/balance) so journals never orphan; a customer with no
    history is removed for real. The web has no customer delete at
    all — this is the safe mobile equivalent, confirm-guarded."""
    denied = _customer_write_or_error()
    if denied:
        return denied
    c = (Customer.query.options(joinedload(Customer.sales_rep),
                                joinedload(Customer.account))
         .filter_by(id=customer_id,
                    company_id=g.active_company.id).first())
    if not c:
        return _err("customer not found", 404)
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل حذف العميل", 400,
                    code="confirmation_required",
                    summary=f"حذف العميل «{c.name}»")
    has_invoices = Invoice.query.filter_by(
        company_id=c.company_id, customer_id=c.id).first() is not None
    if has_invoices or abs(float(c.balance or 0)) > 0.005:
        c.is_active = False
        db.session.commit()
        return jsonify({
            "ok": True, "deactivated": True,
            "message": "العميل له فواتير أو رصيد، فتم تعطيله بدل "
                       "حذفه نهائيًا حفاظًا على القيود.",
            "customer": _customer_brief(c)})
    name = c.name
    db.session.delete(c)
    db.session.commit()
    return jsonify({"ok": True, "deleted": True,
                    "message": f"تم حذف العميل «{name}»."})


class _JsonForm:
    """Adapt a JSON invoice body to the form interface the web
    _populate_invoice_from_form expects (get/getlist), so mobile
    creation runs the identical population/recalc path as web."""
    def __init__(self, body):
        self._body = body or {}
        self._items = self._body.get("items") or []

    def get(self, key, default=None):
        v = self._body.get(key, default)
        if v is None:
            return default
        if isinstance(v, bool):
            return "1" if v else "0"
        return str(v)

    def getlist(self, key):
        if key in ("custom_due_date[]", "custom_amount[]"):
            rows = (self._body.get("custom_installments")
                    or self._body.get("installments") or [])
            field = ("due_date" if key == "custom_due_date[]"
                     else "amount")
            return ["" if (r or {}).get(field) is None
                    else str((r or {}).get(field)) for r in rows]
        field = {
            "item_product_id[]": "product_id",
            "item_description[]": "description",
            "item_quantity[]": "quantity",
            "item_unit_price[]": "unit_price",
            "item_discount_type[]": "discount_type",
            "item_discount_value[]": "discount_value",
            "item_unit_id[]": "unit_id",
            "item_serial_numbers[]": "serial_numbers",
            "item_cost_center_id[]": "cost_center_id",
        }.get(key)
        if field is None:
            return []
        return ["" if (it or {}).get(field) is None
                else str((it or {}).get(field)) for it in self._items]


@bp.route("/invoices/create-options", methods=["GET"])
def invoice_create_options():
    denied = _invoices_access_or_error()
    if denied:
        return denied
    from app.services.currency import CURRENCY_ORDER, currency_name_ar
    customers = (Customer.query.filter_by(
        company_id=g.active_company.id, is_active=True)
        .order_by(Customer.name).limit(200).all())
    products = []
    try:
        from app.models import Product
        rows = (Product.query.filter_by(
            company_id=g.active_company.id)
            .order_by(Product.name).limit(200).all())
        products = [{
            "id": p.id, "name": p.name,
            "price": float(getattr(p, "default_price", 0) or 0),
            # Web invoice-form parity: sellable units per product.
            "units": [{
                "id": u.id,
                "name": u.unit_name,
                "label": u.display_label,
                "sale_price": float(u.effective_sale_price or 0),
                "is_base": bool(u.is_base),
                "conversion_factor": float(u.conversion_factor or 1),
            } for u in (getattr(p, "units", None) or [])
                if u.company_id == g.active_company.id],
        } for p in rows]
    except Exception:
        products = []
    payment_methods = (PaymentMethod.query.filter_by(
        company_id=g.active_company.id, is_active=True)
        .order_by(PaymentMethod.is_default.desc(),
                  PaymentMethod.name).all())
    cost_centers = []
    try:
        from app.routes.invoices import _company_cost_centers
        cost_centers = [{"id": c.id, "name": c.name,
                         "code": getattr(c, "code", None)}
                        for c in _company_cost_centers(
                            g.active_company.id)]
    except Exception:
        cost_centers = []
    from app.services.http_cache import etag_jsonify
    return etag_jsonify({
        "currencies": [{"code": c, "name_ar": currency_name_ar(c)}
                       for c in CURRENCY_ORDER],
        "base_currency": g.active_company.base_currency,
        "vat_rate": float(g.active_company.vat_rate or 0),
        "customers": [{"id": c.id, "name": c.name,
                       "email": c.email} for c in customers],
        "products": products,
        "payment_methods": [{"id": m.id, "name": m.name}
                            for m in payment_methods],
        "cost_centers": cost_centers,
    }, max_age=120)


@bp.route("/invoices", methods=["POST"])
def invoice_create():
    denied = _invoices_access_or_error(write=True)
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    try:
        customer_id = int(body.get("customer_id") or 0)
    except (TypeError, ValueError):
        customer_id = 0
    customer = Customer.query.filter_by(
        id=customer_id, company_id=g.active_company.id,
        is_active=True).first()
    if not customer:
        return _err("اختر عميلًا صحيحًا أولًا", 400)
    items = [it for it in (body.get("items") or [])
             if (it or {}).get("description")]
    if not items:
        return _err("أضف بندًا واحدًا على الأقل للفاتورة", 400)
    body["items"] = items
    send = body.get("send") is True
    if send and body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل إرسال الفاتورة", 400,
                    code="confirmation_required",
                    summary="إنشاء الفاتورة وإرسالها للعميل الآن")
    from app.routes.invoices import (
        _next_number, _populate_invoice_from_form,
        _ALLOWED_INVOICE_CURRENCIES, _validate_installment_form,
        _apply_create_form_installments, _persist_quote_plan)
    picked = (body.get("currency") or "").strip().upper()
    currency = (picked if picked in _ALLOWED_INVOICE_CURRENCIES
                else g.active_company.base_currency)
    invoice = Invoice(
        company_id=g.active_company.id,
        number=_next_number(g.active_company.id),
        customer_id=customer.id,
        issue_date=date.today(),
        due_date=date.today() + timedelta(days=30),
        currency=currency,
        tax_rate=(g.active_company.vat_rate
                  if g.active_company.vat_rate is not None else 0),
        status=InvoiceStatus.DRAFT,
        created_by_id=current_user.id,
    )
    db.session.add(invoice)
    db.session.flush()
    try:
        form = _JsonForm(body)
        _populate_invoice_from_form(invoice, form)
        if send:
            _validate_installment_form(
                form, float(invoice.total or 0), invoice.currency,
                g.active_company.base_currency or "EGP")
            from app.services.invoicing import post_invoice_to_ledger
            invoice.status = InvoiceStatus.SENT
            post_invoice_to_ledger(invoice, created_by=current_user.id)
            _apply_create_form_installments(
                invoice, form, current_user.id)
        else:
            _persist_quote_plan(invoice, form)
        db.session.commit()
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        return _err(str(e) or "تعذّر إنشاء الفاتورة", 400)
    emailed = False
    if send and body.get("email_customer") is True:
        try:
            # Installment creation already sends the plan email from
            # _apply_create_form_installments when email_customer=1;
            # do not double-notify with the generic invoice email.
            if not invoice.installments:
                from app.services.email import send_invoice_notification
                emailed = bool(send_invoice_notification(invoice))
            else:
                emailed = True
        except Exception:
            emailed = False
    return jsonify({"ok": True, "emailed": emailed,
                    "invoice": _invoice_brief(invoice)}), 201


@bp.route("/invoices/<int:invoice_id>/send", methods=["POST"])
def invoice_send_draft(invoice_id):
    """Item 14: draft → sent from mobile, same path as web send
    (post_invoice_to_ledger + pending plan + optional email),
    confirm-guarded because it is external/financial."""
    denied = _invoices_access_or_error()
    if denied:
        return denied
    if not has_permission("invoices.send"):
        return _err("ليست لديك صلاحية إرسال الفواتير", 403,
                    reason="permission")
    invoice = Invoice.query.filter_by(
        id=invoice_id, company_id=g.active_company.id).first()
    if not invoice:
        return _err("invoice not found", 404)
    if invoice.status != InvoiceStatus.DRAFT:
        return _err("الفاتورة ليست مسودة — تم إرسالها بالفعل", 422)
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل إرسال الفاتورة", 400,
                    code="confirmation_required",
                    summary=(f"إرسال الفاتورة {invoice.number} "
                             f"إلى العميل الآن"))
    from app.services.invoicing import post_invoice_to_ledger
    from app.services.ledger import LedgerError
    try:
        invoice.status = InvoiceStatus.SENT
        post_invoice_to_ledger(invoice, created_by=current_user.id)
        from app.services.installments import (
            apply_pending_plan, InstallmentError)
        had_plan = bool(invoice.pending_plan_json)
        try:
            apply_pending_plan(invoice, actor_id=current_user.id)
        except InstallmentError as e:
            raise LedgerError(str(e))
        db.session.commit()
    except LedgerError as e:
        db.session.rollback()
        return _err(str(e), 400)
    emailed = False
    if body.get("email_customer", True) is not False:
        try:
            if had_plan and invoice.customer and invoice.customer.email:
                from app.services.email import send_installment_email
                send_installment_email(invoice, kind="plan_created")
                emailed = True
            else:
                from app.services.email import send_invoice_notification
                emailed = bool(send_invoice_notification(invoice))
        except Exception:
            emailed = False
    return jsonify({"ok": True, "emailed": emailed,
                    "message": "تم إرسال الفاتورة.",
                    "invoice": _invoice_brief(invoice)})


@bp.route("/invoices/<int:invoice_id>/save-and-send",
          methods=["POST"])
def invoice_save_and_send(invoice_id):
    """MARSOUD-REALTIME-SPEED-01 — «حفظ وإرسال» in ONE round trip
    (was PUT edit then POST send, two sequential waits). Body is the
    union of both: the draft-edit fields + confirm:true (explicit
    confirmation guard unchanged) + optional email_customer. Reuses
    the exact edit and send views so ledger/recognition/email paths
    stay identical; if the edit fails nothing is sent."""
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل حفظ الفاتورة وإرسالها", 400,
                    code="confirmation_required",
                    summary="حفظ تعديلات الفاتورة وإرسالها للعميل الآن")
    edit_resp = invoice_edit_draft(invoice_id)
    status = edit_resp[1] if isinstance(edit_resp, tuple) \
        else edit_resp.status_code
    if status != 200:
        return edit_resp
    return invoice_send_draft(invoice_id)


@bp.route("/contracts/<int:contract_id>/acceptance/<int:item_id>/toggle",
          methods=["POST"])
def contract_acceptance_toggle(contract_id, item_id):
    """Item 19: the acceptance checkbox actually toggles + saves,
    same semantics as the web toggle (is_met/met_at/met_by)."""
    denied = _contracts_access_or_error(write=True)
    if denied:
        return denied
    from app.models import SprintAcceptanceItem
    contract = _contract_or_none(contract_id)
    if contract is None:
        return _err("contract not found", 404)
    item = (SprintAcceptanceItem.query
            .filter_by(id=item_id, company_id=g.active_company.id)
            .first())
    if item is None or item.sprint.contract_id != contract.id:
        return _err("acceptance item not found", 404)
    body = request.get_json(silent=True) or {}
    target = body.get("is_met")
    item.is_met = (not item.is_met) if target is None else bool(target)
    if item.is_met:
        item.met_at = datetime.utcnow()
        item.met_by_id = current_user.id
    else:
        item.met_at = None
        item.met_by_id = None
    db.session.commit()
    return jsonify({"ok": True, "item": {
        "id": item.id, "is_met": bool(item.is_met),
        "met_at": _iso(item.met_at)}})


# ─── Invoices & collection (mobile) ──────────────────────────────
# MARSOUD-MOBILE-INVOICES-01 (Abdelhamid 2026-12-17) — batch 1:
# invoices + collection on mobile. Read list/detail and record a
# payment, reusing the exact web payment path
# (services.invoicing.record_payment) so the first-payment
# recognition rule (MARSOUD-INVOICE-RECOGNITION-01, option A) and
# every journal stay identical to web — no new accounting logic
# here. Company isolation in every query; access via
# can_access("invoices.index") (role permission + plan module/
# sub-item + overrides, same decision as web), and recording a
# payment additionally requires invoices.create, exactly like the
# web pay route.
_INVOICE_STATUS_AR = {
    "DRAFT": "مسودة",
    "SENT": "مرسلة — بانتظار الدفع",
    "PARTIALLY_PAID": "مدفوعة جزئيًا",
    "PAID": "مدفوعة بالكامل",
    "OVERDUE": "متأخرة",
    "CANCELLED": "ملغاة",
    "REFUNDED": "مستردة",
    "PARTIALLY_REFUNDED": "مستردة جزئيًا",
    "VOIDED": "ملغاة",
    "WRITTEN_OFF": "مشطوبة",
}
# Statuses record_payment refuses outright (mirrors its guard);
# a never-sent DRAFT (no recognition basis captured) is refused
# there too. Mobile never overrides these — see payment route.
_INVOICE_TERMINAL = (
    InvoiceStatus.VOIDED, InvoiceStatus.CANCELLED,
    InvoiceStatus.REFUNDED, InvoiceStatus.WRITTEN_OFF,
)
_INVOICE_FILTERS = ("all", "pending_recognition", "partial",
                    "overdue", "paid", "draft")


def _invoices_access_or_error(write=False):
    from app.services.access import can_access
    allowed, reason = can_access("invoices.index", current_user,
                                 g.active_company)
    if not allowed:
        return _err("invoices access denied", 403, reason=reason)
    if write and not has_permission("invoices.create"):
        return _err("invoices.create permission required", 403,
                    reason="permission")
    return None


def _invoice_effective_remaining(inv):
    """Collectible remainder, net of pre-recognition credit notes
    (same math record_payment enforces, so the UI never promises
    an amount the ledger path would refuse)."""
    return round(
        inv.balance
        - (float(inv.pending_credit_amount or 0)
           if not inv.recognized_at else 0.0), 2)


def _invoice_can_record_payment(inv):
    if inv.status in _INVOICE_TERMINAL:
        return False
    if inv.status == InvoiceStatus.DRAFT \
            and not inv.recognition_basis:
        return False
    return _invoice_effective_remaining(inv) > 0.005


def _invoice_brief(inv):
    today = date.today()
    is_overdue = (
        inv.status == InvoiceStatus.OVERDUE
        or (inv.status in (InvoiceStatus.SENT,
                           InvoiceStatus.PARTIALLY_PAID)
            and inv.due_date and inv.due_date < today))
    pending = bool(inv.recognition_pending)
    status_ar = _INVOICE_STATUS_AR.get(
        inv.status.value if inv.status else "", "")
    if pending and inv.status == InvoiceStatus.SENT:
        # The headline state the owner asked to see first.
        status_ar = "لم تُرحّل بعد — بانتظار أول دفعة"
    return {
        "id": inv.id,
        "number": inv.number,
        "customer_id": inv.customer_id,
        "customer_name": inv.customer.name if inv.customer else None,
        "status": inv.status.value if inv.status else None,
        "status_label_ar": status_ar,
        "recognition_basis": inv.recognition_basis,
        "recognition_pending": pending,
        "recognition_label_ar": inv.recognition_label_ar,
        "recognized_at": _iso(inv.recognized_at),
        "issue_date": inv.issue_date.isoformat()
        if inv.issue_date else None,
        "due_date": inv.due_date.isoformat() if inv.due_date else None,
        "is_overdue": bool(is_overdue),
        "days_overdue": (today - inv.due_date).days
        if is_overdue and inv.due_date else 0,
        "currency": inv.currency,
        "subtotal": float(inv.subtotal or 0),
        "tax_amount": float(inv.tax_amount or 0),
        "total": float(inv.total or 0),
        "paid_amount": float(inv.paid_amount or 0),
        "remaining": _invoice_effective_remaining(inv),
        "source": inv.source,
        "can_record_payment": _invoice_can_record_payment(inv),
        "created_at": _iso(inv.created_at),
    }


def _invoice_filter_query(query, key, today):
    if key == "pending_recognition":
        return query.filter(
            Invoice.recognition_basis == "first_payment",
            Invoice.recognized_at.is_(None),
            Invoice.status.notin_([
                InvoiceStatus.DRAFT, InvoiceStatus.VOIDED,
                InvoiceStatus.CANCELLED, InvoiceStatus.REFUNDED]))
    if key == "partial":
        return query.filter(
            Invoice.paid_amount > 0,
            Invoice.status.in_([InvoiceStatus.PARTIALLY_PAID,
                                InvoiceStatus.OVERDUE]))
    if key == "overdue":
        return query.filter(or_(
            Invoice.status == InvoiceStatus.OVERDUE,
            db.and_(
                Invoice.status.in_([InvoiceStatus.SENT,
                                    InvoiceStatus.PARTIALLY_PAID]),
                Invoice.due_date < today)))
    if key == "paid":
        return query.filter(Invoice.status == InvoiceStatus.PAID)
    if key == "draft":
        return query.filter(Invoice.status == InvoiceStatus.DRAFT)
    return query


@bp.route("/invoices", methods=["GET"])
def invoices_list():
    denied = _invoices_access_or_error()
    if denied:
        return denied
    key = (request.args.get("filter") or "all").strip()
    if key not in _INVOICE_FILTERS:
        return _err("unknown filter", 400,
                    filters=list(_INVOICE_FILTERS))
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        offset = max(int(request.args.get("offset", 0)), 0)
        customer_id = request.args.get("customer_id", type=int)
    except (TypeError, ValueError):
        return _err("limit/offset must be integers", 400)
    # Same overdue sweep the web list runs, so mobile and web
    # never disagree about what is متأخرة.
    from app.services.invoicing import update_overdue_statuses
    update_overdue_statuses(g.active_company.id)
    today = date.today()
    base = Invoice.query.filter(
        Invoice.company_id == g.active_company.id)
    if customer_id:
        base = base.filter(Invoice.customer_id == customer_id)
    q = (request.args.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        base = base.outerjoin(
            Customer, Invoice.customer_id == Customer.id).filter(
            or_(Invoice.number.ilike(like),
                Customer.name.ilike(like)))
    # MARSOUD-REALTIME-SPEED-01 — all filter counts in ONE
    # conditional-aggregate query (was one COUNT per filter).
    def _cond(filter_key):
        q = _invoice_filter_query(
            Invoice.query.filter(
                Invoice.company_id == g.active_company.id),
            filter_key, today)
        return q.whereclause
    count_row = base.with_entities(*[
        func.coalesce(func.sum(case((_cond(k), 1), else_=0)), 0)
        if k != "all" else func.count(Invoice.id)
        for k in _INVOICE_FILTERS]).one()
    counts = {k: int(count_row[i] or 0)
              for i, k in enumerate(_INVOICE_FILTERS)}
    query = _invoice_filter_query(base, key, today)
    total = counts.get(key, 0)
    rows = (query.options(joinedload(Invoice.customer))
            .order_by(Invoice.due_date.asc(), Invoice.id.desc())
            .offset(offset).limit(limit).all())
    # Collection summary per currency (prototype card): still to
    # collect / collected / overdue. Drafts and dead invoices
    # (cancelled/voided/refunded/written-off) never inflate it.
    summary = {}
    agg = (db.session.query(
        Invoice.currency, Invoice.status,
        func.coalesce(func.sum(Invoice.total), 0),
        func.coalesce(func.sum(Invoice.paid_amount), 0),
        func.count(Invoice.id))
        .filter(Invoice.company_id == g.active_company.id)
        .group_by(Invoice.currency, Invoice.status).all())
    for currency, status, tot, paid, _n in agg:
        bucket = summary.setdefault(currency or "", {
            "currency": currency, "outstanding": 0.0,
            "collected": 0.0, "overdue": 0.0})
        balance = float(tot or 0) - float(paid or 0)
        if status in (InvoiceStatus.SENT,
                      InvoiceStatus.PARTIALLY_PAID,
                      InvoiceStatus.OVERDUE):
            bucket["outstanding"] = round(
                bucket["outstanding"] + balance, 2)
            bucket["collected"] = round(
                bucket["collected"] + float(paid or 0), 2)
        elif status == InvoiceStatus.PAID:
            bucket["collected"] = round(
                bucket["collected"] + float(paid or 0), 2)
        if status == InvoiceStatus.OVERDUE:
            bucket["overdue"] = round(
                bucket["overdue"] + balance, 2)
    return jsonify({
        "count": len(rows), "total": total,
        "limit": limit, "offset": offset,
        "filter": key, "filter_counts": counts,
        "base_currency": g.active_company.base_currency,
        "summary_by_currency": list(summary.values()),
        "invoices": [_invoice_brief(i) for i in rows],
    })


@bp.route("/invoices/<int:invoice_id>", methods=["GET"])
def invoice_detail(invoice_id):
    denied = _invoices_access_or_error()
    if denied:
        return denied
    inv = (Invoice.query.options(
        joinedload(Invoice.customer),
        selectinload(Invoice.items),
        selectinload(Invoice.payments))
        .filter_by(id=invoice_id,
                   company_id=g.active_company.id).first())
    if not inv:
        return _err("invoice not found", 404)
    data = _invoice_brief(inv)
    # Item 18 — full draft-edit prefill (same form as create):
    # internal notes, reminders, discounts, item product/unit/
    # serials/cost-center and any stored custom installment plan.
    _pending_plan = None
    if inv.pending_plan_json:
        try:
            _pending_plan = json.loads(inv.pending_plan_json)
        except (ValueError, TypeError):
            _pending_plan = None
    data.update({
        "notes": inv.notes,
        "internal_notes": inv.internal_notes,
        "send_reminders": bool(inv.send_reminders),
        "tax_rate": float(inv.tax_rate or 0),
        "invoice_discount_type": (
            inv.invoice_discount_type.value
            if inv.invoice_discount_type else "NONE"),
        "invoice_discount_value":
            float(inv.invoice_discount_value or 0),
        "invoice_discount_amount":
            float(inv.invoice_discount_amount or 0),
        "pending_plan": _pending_plan,
        "can_edit": inv.status == InvoiceStatus.DRAFT,
        "items": [{
            "id": it.id,
            "product_id": it.product_id,
            "unit_id": it.unit_id,
            "cost_center_id": it.cost_center_id,
            "description": it.description,
            "quantity": float(it.quantity or 0),
            "unit_price": float(it.unit_price or 0),
            "discount_type": (it.discount_type.value
                              if it.discount_type else "NONE"),
            "discount_value": float(it.discount_value or 0),
            "serial_numbers": it.serial_numbers_text,
            "line_total": float(it.line_total or 0),
        } for it in inv.items],
        "payments": [{
            "id": p.id,
            "amount": float(p.amount or 0),
            "payment_date": p.payment_date.isoformat()
            if p.payment_date else None,
            "method": (p.payment_method.name_ar
                       or p.payment_method.name)
            if p.payment_method else p.method,
            "fx_rate": float(p.fx_rate) if p.fx_rate else None,
            "created_at": _iso(p.created_at),
        } for p in sorted(inv.payments,
                          key=lambda p: (p.payment_date, p.id))],
        "payment_methods": [{
            "id": pm.id,
            "name": pm.name_ar or pm.name,
            "is_default": bool(pm.is_default),
        } for pm in PaymentMethod.query.filter_by(
            company_id=g.active_company.id, is_active=True)
            .order_by(PaymentMethod.is_default.desc(),
                      PaymentMethod.id.asc()).all()],
        "is_foreign_currency": (inv.currency or "").upper() != (
            g.active_company.base_currency or "").upper(),
        # MARSOUD-MOBILE-UX18-01 (item 11) — confirm summary FX.
        "base_currency": g.active_company.base_currency,
    })
    return jsonify({"invoice": data})


@bp.route("/invoices/<int:invoice_id>", methods=["PUT"])
def invoice_edit_draft(invoice_id):
    """MARSOUD-MOBILE-UX18-01 (item 18, 2026-12-18) — edit a
    DRAFT invoice from mobile with the same form/population
    path as web edit (invoices.create, DRAFT only, currency
    frozen exactly like web). A sent invoice is refused — the
    ledger path is never bypassed. Nothing is sent/emailed."""
    denied = _invoices_access_or_error(write=True)
    if denied:
        return denied
    inv = Invoice.query.filter_by(
        id=invoice_id, company_id=g.active_company.id).first()
    if not inv:
        return _err("invoice not found", 404)
    if inv.status != InvoiceStatus.DRAFT:
        return _err(
            "لا يمكن تعديل فاتورة بعد إرسالها — التعديل للمسودة فقط",
            422, code="not_draft",
            invoice_status=inv.status.value if inv.status else None)
    body = request.get_json(silent=True) or {}
    # MARSOUD-MOBILE-REALTIME-SCREENS-01 (Abdelhamid 2026-12-18,
    # plan أ5) — «حفظ وإرسال» in ONE request: send:true saves the
    # edits and sends through the same guarded draft-send path,
    # instead of PUT then POST serially. Confirm guard and the
    # invoices.send permission are identical to /send; without
    # confirm nothing is saved or sent.
    send = body.get("send") is True
    if send:
        if not has_permission("invoices.send"):
            return _err("ليست لديك صلاحية إرسال الفواتير", 403,
                        reason="permission")
        if body.get("confirm") is not True:
            return _err("يلزم تأكيد صريح قبل إرسال الفاتورة", 400,
                        code="confirmation_required",
                        summary=(f"حفظ تعديلات الفاتورة {inv.number} "
                                 "وإرسالها إلى العميل الآن"))
    try:
        customer_id = int(body.get("customer_id") or 0)
    except (TypeError, ValueError):
        customer_id = 0
    customer = Customer.query.filter_by(
        id=customer_id, company_id=g.active_company.id,
        is_active=True).first()
    if not customer:
        return _err("اختر عميلًا صحيحًا أولًا", 400)
    items = [it for it in (body.get("items") or [])
             if (it or {}).get("description")]
    if not items:
        return _err("أضف بندًا واحدًا على الأقل للفاتورة", 400)
    body["items"] = items
    from app.routes.invoices import (
        _populate_invoice_from_form, _persist_quote_plan)
    try:
        form = _JsonForm(body)
        _populate_invoice_from_form(inv, form)
        # Stored custom plan: replace when the form carries one,
        # clear when installments were switched off, keep the
        # old plan untouched only if the client sent no
        # installment fields at all AND the total still matches
        # is unknowable — safest is: explicit mode in body wins.
        if "installment_mode" in body:
            if (body.get("installment_mode") or "") == "custom" \
                    and body.get("use_installments", True):
                _persist_quote_plan(inv, form)
            elif not body.get("use_installments", True):
                inv.pending_plan_json = None
        emailed = False
        if send:
            # Same send path as POST /send (first-payment
            # recognition untouched: sent, not recognised, until
            # first money).
            from app.routes.invoices import (
                _validate_installment_form)
            from app.services.invoicing import post_invoice_to_ledger
            from app.services.installments import apply_pending_plan
            _validate_installment_form(
                form, float(inv.total or 0), inv.currency,
                g.active_company.base_currency or "EGP")
            had_plan = bool(inv.pending_plan_json)
            inv.status = InvoiceStatus.SENT
            post_invoice_to_ledger(inv, created_by=current_user.id)
            apply_pending_plan(inv, actor_id=current_user.id)
            db.session.commit()
            if body.get("email_customer") is True:
                try:
                    if had_plan and inv.customer and inv.customer.email:
                        from app.services.email import (
                            send_installment_email)
                        send_installment_email(
                            inv, kind="plan_created")
                        emailed = True
                    else:
                        from app.services.email import (
                            send_invoice_notification)
                        emailed = bool(
                            send_invoice_notification(inv))
                except Exception:
                    emailed = False
        else:
            db.session.commit()
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        return _err(str(e) or "تعذّر حفظ تعديلات المسودة", 400)
    return jsonify({"ok": True, "sent": send, "emailed": emailed,
                    "invoice": _invoice_brief(inv)})


@bp.route("/invoices/<int:invoice_id>/pdf", methods=["GET"])
def invoice_pdf(invoice_id):
    """Item 18 — invoice PDF for share/save from the app, same
    generator as web preview; company-scoped, read access."""
    denied = _invoices_access_or_error()
    if denied:
        return denied
    inv = Invoice.query.filter_by(
        id=invoice_id, company_id=g.active_company.id).first()
    if not inv:
        return _err("invoice not found", 404)
    # MARSOUD-REALTIME-SPEED-01 — version-keyed PDF cache: the key
    # covers every field that changes the document, so a payment or
    # edit naturally misses. ETag lets the app revalidate for free.
    import hashlib
    import io
    from app.services import perf_cache
    version = hashlib.sha256("|".join(str(x) for x in (
        inv.id, inv.created_at, inv.recognized_at, inv.status, inv.total,
        inv.paid_amount, inv.customer_id)).encode()).hexdigest()[:24]
    etag = f'"{version}"'
    if etag in [t.strip() for t in
                request.headers.get("If-None-Match", "").split(",")]:
        resp = current_app.make_response(("", 304))
        resp.headers["ETag"] = etag
        resp.headers["Cache-Control"] = (
            "private, max-age=600, must-revalidate")
        return resp
    cache_key = f"invoice_pdf:{g.active_company.id}:{version}"
    data = perf_cache.get(cache_key)
    if data is None:
        from app.services.export import export_invoice_pdf
        buf = export_invoice_pdf(inv)
        data = buf.getvalue() if hasattr(buf, "getvalue") else buf.read()
        if data and len(data) <= 2 * 1024 * 1024:
            perf_cache.set(cache_key, data, 600)
    resp = send_file(
        io.BytesIO(data), mimetype="application/pdf",
        download_name=f"invoice-{inv.number}.pdf",
        as_attachment=False)
    resp.headers["ETag"] = etag
    resp.headers["Cache-Control"] = (
        "private, max-age=600, must-revalidate")
    return resp


@bp.route("/invoices/<int:invoice_id>/payments", methods=["POST"])
def invoice_record_payment(invoice_id):
    """Record a collection from mobile, behind an explicit
    confirmation guard. The ledger work is record_payment's,
    unchanged: first money on a first_payment invoice recognises
    revenue/VAT/COGS in one compound entry, later payments settle
    AR. Overrides the ledger path forbids (paying a cancelled/
    voided/refunded/written-off/never-sent-draft invoice, or more
    than the collectible remainder) are refused safely — mobile
    has no bypass. An override attempt must carry a documented
    override_reason to even be recorded in the activity log, and
    is still refused; without one it is refused as undocumented.
    """
    denied = _invoices_access_or_error(write=True)
    if denied:
        return denied
    inv = Invoice.query.filter_by(
        id=invoice_id, company_id=g.active_company.id).first()
    if not inv:
        return _err("invoice not found", 404)
    body = request.get_json(silent=True) or {}
    try:
        amount = round(float(body.get("amount")), 2)
    except (TypeError, ValueError):
        return _err("amount is required and must be a number", 400)
    if amount <= 0:
        return _err("المبلغ يجب أن يكون أكبر من صفر", 400)
    method = (body.get("method") or "cash").strip()
    if method not in ("cash", "bank"):
        return _err("method must be cash or bank", 400)
    payment_method_id = body.get("payment_method_id")
    if payment_method_id is not None:
        try:
            payment_method_id = int(payment_method_id)
        except (TypeError, ValueError):
            return _err("payment_method_id must be an integer", 400)
    payment_date = None
    if body.get("payment_date"):
        try:
            payment_date = datetime.strptime(
                str(body["payment_date"]), "%Y-%m-%d").date()
        except ValueError:
            return _err("payment_date must be YYYY-MM-DD", 400)
    exchange_rate = body.get("exchange_rate")
    if exchange_rate is not None:
        try:
            exchange_rate = float(exchange_rate)
        except (TypeError, ValueError):
            return _err("exchange_rate must be a number", 400)

    remaining = _invoice_effective_remaining(inv)
    is_override = (
        not _invoice_can_record_payment(inv)
        or amount > remaining + 0.01)
    if is_override:
        reason = (body.get("override_reason") or "").strip()
        if not reason:
            return _err(
                "هذا تجاوز لا يسمح به النظام (فاتورة ملغاة/مسودة "
                "لم تُرسل/مدفوعة، أو مبلغ أكبر من المتبقي) ولا "
                "يُقبل دون سبب موثق", 422,
                code="override_reason_required",
                remaining=remaining,
                invoice_status=inv.status.value if inv.status else None)
        # Documented, but still refused: there is no safe ledger
        # path for it, and mobile must not invent one.
        try:
            from app.services.activity import log_action
            log_action(
                action_type="UPDATE", entity_type="invoice",
                entity_id=inv.id,
                entity_label=(
                    f"محاولة تجاوز دفع موبايل مرفوضة على فاتورة "
                    f"{inv.number} بمبلغ {amount:.2f}"),
                company_id=inv.company_id,
                extra_data={"invoice_id": inv.id, "amount": amount,
                            "override_reason": reason,
                            "source": "mobile"})
            db.session.commit()
        except Exception:
            db.session.rollback()
        return _err(
            "النظام لا يسمح بهذا التجاوز حتى مع السبب الموثق؛ "
            "سُجّل السبب ولم تُسجّل أي دفعة", 422,
            code="override_not_allowed",
            remaining=remaining,
            invoice_status=inv.status.value if inv.status else None)

    will_recognize = bool(inv.recognition_pending)
    if body.get("confirm") is not True:
        return _err(
            "يلزم تأكيد صريح قبل تسجيل الدفعة", 400,
            code="confirmation_required",
            summary={
                "invoice_number": inv.number,
                "amount": amount,
                "currency": inv.currency,
                "remaining_before": remaining,
                "remaining_after": round(remaining - amount, 2),
                "will_recognize_on_first_payment": will_recognize,
                "recognition_label_ar": inv.recognition_label_ar,
            })

    from app.services.invoicing import record_payment
    from app.services.ledger import LedgerError
    try:
        payment = record_payment(
            inv, amount,
            payment_date=payment_date,
            method=method,
            payment_method_id=payment_method_id,
            created_by=current_user.id,
            # No surprise customer email from mobile: notify only
            # when the user explicitly opts in on the confirm step.
            notify=body.get("notify_customer") is True,
            exchange_rate=exchange_rate,
        )
    except LedgerError as e:
        db.session.rollback()
        return _err(str(e), 422, code="payment_refused")
    db.session.refresh(inv)
    resp = jsonify({
        "payment": {
            "id": payment.id,
            "amount": float(payment.amount or 0),
            "payment_date": payment.payment_date.isoformat()
            if payment.payment_date else None,
            "method": payment.method,
        },
        "recognized_now": bool(will_recognize and inv.recognized_at),
        "invoice": _invoice_brief(inv),
    })
    resp.status_code = 201
    return resp


# ─── WhatsApp inbox (mobile) ────────────────────────────────────
# MARSOUD-MOBILE-WHATSAPP-01 (Abdelhamid 2026-12-17) — batch 2:
# WhatsApp on mobile. This is a thin JSON surface over the SAME
# web inbox services (services/whatsapp_inbox.py +
# services/whatsapp_ai.py): 24-hour window enforcement, approved
# templates with variables/buttons, send queue + opt-out/blocked/
# test-mode guards, assignment/SLA, internal notes and AI drafts
# that a human approves/edits/ignores — no parallel send logic
# here. Company isolation in every query; access via
# can_access("whatsapp_inbox.index") (role permission + plan
# module/sub-item + overrides, same decision as web), visibility
# via inbox.visible_conversations/can_view (sales_rep sees only
# conversations assigned to them, whatsapp.view_all sees all),
# and every external send additionally requires whatsapp.reply
# AND an explicit confirm:true from the confirmation dialog —
# without it the API returns a summary and sends nothing.
_WA_FILTERS = ("all", "unread", "mine", "unanswered",
               "window_expired")


def _whatsapp_access_or_error(write=False):
    from app.services.access import can_access
    allowed, reason = can_access("whatsapp_inbox.index",
                                 current_user, g.active_company)
    if not allowed:
        return _err("whatsapp access denied", 403, reason=reason)
    if write and not has_permission("whatsapp.reply"):
        return _err("whatsapp.reply permission required", 403,
                    reason="permission")
    return None


def _wa_view_all():
    return has_permission("whatsapp.view_all")


def _wa_integration_for(conv=None):
    from app.models import WhatsAppIntegration
    if conv is not None and conv.integration_id:
        row = WhatsAppIntegration.query.filter_by(
            id=conv.integration_id,
            company_id=g.active_company.id).first()
        if row:
            return row
    return WhatsAppIntegration.default_for_company(
        g.active_company.id)


def _wa_integration_state(integration):
    """Honest connection state for guided empty states: before a
    real number is linked the app explains the web setup steps
    instead of pretending messages can go out."""
    if integration is None:
        return {"connected": False, "ready": False,
                "display_phone_number": None, "label": None,
                "test_mode": False,
                "label_ar": "لم يُربط رقم واتساب أعمال بعد. "
                            "اربط رقم الشركة من إعدادات واتساب "
                            "على الويب أولًا، وبعدها تظهر "
                            "المحادثات هنا وتقدر ترد من التطبيق."}
    ready = bool(integration.is_ready)
    return {
        "connected": True, "ready": ready,
        "display_phone_number": integration.display_phone_number,
        "label": integration.display_label,
        "test_mode": bool(integration.test_mode),
        "label_ar": ("وضع التجربة مفعّل: الإرسال لرقم اختبار "
                     "الشركة فقط."
                     if integration.test_mode else
                     "رقم الشركة مربوط وجاهز."
                     if ready else
                     "الرقم مسجل لكن إعداده لم يكتمل بعد. "
                     "أكمل الربط من إعدادات واتساب على الويب."),
    }


def _wa_window(conv):
    from app.services.whatsapp_inbox import window_state
    state = window_state(conv)
    return {"open": bool(state["open"]),
            "expires_at": _iso(state["expires_at"]),
            "seconds_left": state["seconds_left"],
            "label_ar": state["label_ar"]}


def _wa_latest_messages(conv_ids):
    """Latest message per conversation, one query (list preview
    + needs_reply without N+1)."""
    from app.models import WhatsAppMessage
    if not conv_ids:
        return {}
    latest_ids = (db.session.query(
        func.max(WhatsAppMessage.id))
        .filter(WhatsAppMessage.company_id == g.active_company.id,
                WhatsAppMessage.conversation_id.in_(conv_ids))
        .group_by(WhatsAppMessage.conversation_id))
    rows = WhatsAppMessage.query.filter(
        WhatsAppMessage.id.in_(latest_ids)).all()
    return {m.conversation_id: m for m in rows}


def _wa_conv_brief(conv, latest=None, assignee=None):
    window = _wa_window(conv)
    return {
        "id": conv.id,
        "display_name": conv.display_name,
        "wa_id": conv.wa_id,
        "profile_name": conv.profile_name,
        "status": conv.status,
        "status_label_ar": conv.status_label_ar,
        "unread_count": conv.unread_count or 0,
        "assigned_to": (_user_brief(assignee)
                        if assignee is not None else None),
        "assigned_to_id": conv.assigned_to_id,
        "lead": ({"id": conv.lead.id,
                  "name": conv.lead.client_name}
                 if conv.lead is not None else None),
        "customer": ({"id": conv.customer.id,
                      "name": conv.customer.name}
                     if conv.customer is not None else None),
        "department": conv.department,
        "tags": conv.tags,
        "last_message": ({
            "body": latest.body, "direction": latest.direction,
            "msg_type": latest.msg_type,
            "status": latest.status,
            "status_label_ar": latest.status_label_ar,
            "created_at": _iso(latest.created_at),
        } if latest is not None else None),
        "needs_reply": bool(latest is not None
                            and latest.direction == "in"),
        "last_inbound_at": _iso(conv.last_inbound_at),
        "last_message_at": _iso(conv.last_message_at),
        "window": window,
        "opted_out": conv.opt_out_at is not None,
        "is_blocked": bool(conv.is_blocked),
        "sla_due_at": _iso(conv.sla_due_at),
        "ai_state": conv.ai_state,
        "ai_state_label_ar": conv.ai_state_label_ar,
    }


def _wa_apply_filter(query, key):
    from app.models import WhatsAppConversation, WhatsAppMessage
    if key == "unread":
        return query.filter(WhatsAppConversation.unread_count > 0)
    if key == "mine":
        return query.filter(
            WhatsAppConversation.assigned_to_id == current_user.id)
    if key == "unanswered":
        # Last word was the customer's: an inbound exists with no
        # outbound after it (same meaning as the prototype chip
        # «بلا رد»).
        from sqlalchemy import exists
        outbound_after = exists().where(
            WhatsAppMessage.company_id
            == WhatsAppConversation.company_id,
            WhatsAppMessage.conversation_id
            == WhatsAppConversation.id,
            WhatsAppMessage.direction == "out",
            WhatsAppMessage.created_at
            >= WhatsAppConversation.last_inbound_at)
        return query.filter(
            WhatsAppConversation.last_inbound_at.isnot(None),
            ~outbound_after)
    if key == "window_expired":
        cutoff = datetime.utcnow() - timedelta(hours=24)
        return query.filter(or_(
            WhatsAppConversation.last_inbound_at.is_(None),
            WhatsAppConversation.last_inbound_at <= cutoff))
    return query


@bp.route("/whatsapp/conversations", methods=["GET"])
def whatsapp_conversations_list():
    denied = _whatsapp_access_or_error()
    if denied:
        return denied
    from app.models import Customer, Lead, WhatsAppConversation, \
        WhatsAppMessage
    from app.services import whatsapp_inbox as inbox
    key = request.args.get("filter", "all")
    if key not in _WA_FILTERS:
        return _err("unknown filter", 400)
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        offset = max(int(request.args.get("offset", 0)), 0)
    except (TypeError, ValueError):
        return _err("limit/offset must be integers", 400)
    base = inbox.visible_conversations(
        g.active_company.id, current_user, _wa_view_all())
    # MARSOUD-REALTIME-SPEED-01 — every filter count in ONE
    # conditional-aggregate query over the visible scope.
    def _wa_cond(filter_key):
        q = _wa_apply_filter(
            inbox.visible_conversations(
                g.active_company.id, current_user, _wa_view_all()),
            filter_key)
        return q.whereclause
    count_row = base.with_entities(*[
        func.count(WhatsAppConversation.id) if k == "all"
        else func.coalesce(func.sum(case((_wa_cond(k), 1), else_=0)), 0)
        for k in _WA_FILTERS]).one()
    counts = {k: int(count_row[i] or 0)
              for i, k in enumerate(_WA_FILTERS)}
    query = _wa_apply_filter(base, key)
    q = (request.args.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        query = query.outerjoin(
            Lead, WhatsAppConversation.lead_id == Lead.id
        ).outerjoin(
            Customer,
            WhatsAppConversation.customer_id == Customer.id
        ).filter(or_(
            WhatsAppConversation.wa_id.ilike(like),
            WhatsAppConversation.profile_name.ilike(like),
            Lead.client_name.ilike(like),
            Customer.name.ilike(like),
            WhatsAppConversation.id.in_(
                db.session.query(WhatsAppMessage.conversation_id)
                .filter(
                    WhatsAppMessage.company_id
                    == g.active_company.id,
                    WhatsAppMessage.body.ilike(like)))))
    total = query.count()
    rows = (query.options(joinedload(WhatsAppConversation.lead),
                          joinedload(WhatsAppConversation.customer))
            .order_by(
                WhatsAppConversation.last_message_at.desc().nullslast(),
                WhatsAppConversation.id.desc())
            .offset(offset).limit(limit).all())
    latest = _wa_latest_messages([c.id for c in rows])
    assignees = {}
    ids = {c.assigned_to_id for c in rows if c.assigned_to_id}
    if ids:
        assignees = {u.id: u for u in User.query.filter(
            User.id.in_(ids)).all()}
    return jsonify({
        "count": len(rows), "total": total,
        "limit": limit, "offset": offset, "filter": key,
        "filter_counts": counts,
        "can_reply": has_permission("whatsapp.reply"),
        "view_all": _wa_view_all(),
        "integration": _wa_integration_state(_wa_integration_for()),
        "conversations": [
            _wa_conv_brief(c, latest.get(c.id),
                           assignees.get(c.assigned_to_id))
            for c in rows],
    })


def _wa_conv_or_none(conv_id):
    from app.models import WhatsAppConversation
    from app.services import whatsapp_inbox as inbox
    conv = WhatsAppConversation.query.filter_by(
        id=conv_id, company_id=g.active_company.id).first()
    if conv is None or not inbox.can_view(
            conv, current_user, _wa_view_all()):
        return None
    return conv


def _wa_template_brief(t):
    return {
        "id": t.id, "name": t.name,
        "title_ar": t.title_ar or t.name,
        "usage_ar": t.usage_ar,
        "language": t.language, "category": t.category,
        "category_label_ar": t.category_label_ar,
        "status": t.status, "status_label_ar": t.status_label_ar,
        "body_text": t.body_text(), "variables": t.variables(),
        "buttons": t.buttons(),
    }


def _wa_message_brief(m):
    return {
        "id": m.id, "direction": m.direction,
        "msg_type": m.msg_type, "body": m.body,
        "media_caption": m.media_caption,
        "media_filename": m.media_filename,
        "template_name": m.template_name,
        "button_title": m.button_title,
        "status": m.status, "status_label_ar": m.status_label_ar,
        "error_message": m.error_message, "source": m.source,
        "sent_by_id": m.sent_by_id,
        "created_at": _iso(m.created_at),
    }


def _wa_draft_brief(d):
    return {
        "id": d.id, "body": d.body, "status": d.status,
        "status_label_ar": d.status_label_ar,
        "intent": d.intent, "intent_label_ar": d.intent_label_ar,
        "sentiment_label_ar": d.sentiment_label_ar,
        "next_step": d.next_step,
        "handoff_reason": d.handoff_reason,
        "created_at": _iso(d.created_at),
    }


def _wa_members():
    from app.models.user import user_companies
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id
            == g.active_company.id)).fetchall()
    ids = [r.user_id for r in rows]
    if not ids:
        return []
    return (User.query.filter(User.id.in_(ids),
                              User.is_active.is_(True))
            .order_by(User.full_name).all())


@bp.route("/whatsapp/conversations/<int:conv_id>", methods=["GET"])
def whatsapp_conversation_detail(conv_id):
    denied = _whatsapp_access_or_error()
    if denied:
        return denied
    from app.models import (WhatsAppAiDraft, WhatsAppInternalNote,
                            WhatsAppMessage, WhatsAppTemplate)
    conv = _wa_conv_or_none(conv_id)
    if conv is None:
        return _err("conversation not found", 404)
    # Opening the thread marks it read — same as web detail.
    if conv.unread_count:
        conv.unread_count = 0
        db.session.commit()
    # MARSOUD-REALTIME-SPEED-01 — cursor paging for older messages
    # (?before_id=<oldest loaded id>); default page unchanged.
    try:
        msg_limit = min(max(int(request.args.get(
            "messages_limit", 200)), 1), 200)
        before_id = request.args.get("before_id", type=int)
    except (TypeError, ValueError):
        msg_limit, before_id = 200, None
    msg_q = WhatsAppMessage.query.filter_by(
        company_id=g.active_company.id, conversation_id=conv.id)
    if before_id:
        msg_q = msg_q.filter(WhatsAppMessage.id < before_id)
    messages = (msg_q.order_by(WhatsAppMessage.id.desc())
                .limit(msg_limit + 1).all())
    has_more_messages = len(messages) > msg_limit
    messages = messages[:msg_limit]
    messages.reverse()
    notes = (WhatsAppInternalNote.query.filter_by(
        company_id=g.active_company.id, conversation_id=conv.id)
        .order_by(WhatsAppInternalNote.id.desc()).limit(50).all())
    templates = (WhatsAppTemplate.query.filter_by(
        company_id=g.active_company.id, status="APPROVED")
        .order_by(WhatsAppTemplate.name).all())
    drafts = (WhatsAppAiDraft.query.filter_by(
        company_id=g.active_company.id, conversation_id=conv.id)
        .order_by(WhatsAppAiDraft.id.desc()).limit(10).all())
    authors = {}
    note_author_ids = {n.author_id for n in notes if n.author_id}
    if note_author_ids:
        authors = {u.id: u for u in User.query.filter(
            User.id.in_(note_author_ids)).all()}
    assignee = (db.session.get(User, conv.assigned_to_id)
                if conv.assigned_to_id else None)
    latest = messages[-1] if messages else None
    return jsonify({
        "conversation": _wa_conv_brief(conv, latest, assignee),
        "messages": [_wa_message_brief(m) for m in messages],
        "has_more_messages": has_more_messages,
        "oldest_message_id": messages[0].id if messages else None,
        "notes": [{
            "id": n.id, "body": n.body,
            "author": _user_brief(authors.get(n.author_id)),
            "created_at": _iso(n.created_at),
        } for n in notes],
        "templates": [_wa_template_brief(t) for t in templates],
        "ai_drafts": [_wa_draft_brief(d) for d in drafts],
        "members": [_user_brief(u) for u in _wa_members()],
        "can_reply": has_permission("whatsapp.reply"),
        "integration": _wa_integration_state(
            _wa_integration_for(conv)),
    })


@bp.route("/whatsapp/templates", methods=["GET"])
def whatsapp_templates():
    """MARSOUD-REALTIME-SPEED-01 — approved templates as their own
    ETag-cacheable surface (detail still embeds them for compat)."""
    denied = _whatsapp_access_or_error()
    if denied:
        return denied
    from app.models import WhatsAppTemplate
    from app.services import perf_cache
    from app.services.http_cache import etag_jsonify
    key = f"wa_templates:{g.active_company.id}"
    payload = perf_cache.get(key)
    if payload is None:
        templates = (WhatsAppTemplate.query.filter_by(
            company_id=g.active_company.id, status="APPROVED")
            .order_by(WhatsAppTemplate.name).all())
        payload = {"templates": [_wa_template_brief(t)
                                 for t in templates]}
        perf_cache.set(key, payload, 300)
    return etag_jsonify(payload, max_age=300)


@bp.route("/whatsapp/members", methods=["GET"])
def whatsapp_members():
    """MARSOUD-REALTIME-SPEED-01 — assignable members, ETag-cached."""
    denied = _whatsapp_access_or_error()
    if denied:
        return denied
    from app.services.http_cache import etag_jsonify
    return etag_jsonify(
        {"members": [_user_brief(u) for u in _wa_members()]},
        max_age=300)


def _wa_send_integration_or_error(conv):
    """A send needs a linked number row; without one refuse
    with the guided setup message instead of crashing inside
    the queue (web relies on the settings screen existing)."""
    integration = _wa_integration_for(conv)
    if integration is None:
        return None, _err(
            _wa_integration_state(None)["label_ar"], 422,
            code="not_connected", suggest_template=False)
    return integration, None

def _wa_confirm_or_error(body, summary):
    """Explicit-confirmation guard before ANY external send:
    without confirm:true nothing is sent; the summary is what
    the app shows in its confirmation dialog."""
    if body.get("confirm") is True:
        return None
    return _err("يلزم تأكيد صريح قبل الإرسال للعميل", 400,
                code="confirmation_required", summary=summary)


def _wa_sent_response(message, conv, extra=None):
    payload = {
        "message": _wa_message_brief(message),
        "conversation": _wa_conv_brief(conv, message),
    }
    if extra:
        payload.update(extra)
    resp = jsonify(payload)
    resp.status_code = 201
    return resp


@bp.route("/whatsapp/conversations/<int:conv_id>/reply",
          methods=["POST"])
def whatsapp_conversation_reply(conv_id):
    denied = _whatsapp_access_or_error(write=True)
    if denied:
        return denied
    from app.services import whatsapp_inbox as inbox
    from app.services.whatsapp_foundation import WhatsAppError
    conv = _wa_conv_or_none(conv_id)
    if conv is None:
        return _err("conversation not found", 404)
    body = request.get_json(silent=True) or {}
    text = (body.get("body") or "").strip()
    if not text:
        return _err("اكتب الرسالة أولًا.", 400)
    window = _wa_window(conv)
    if not window["open"]:
        # Clear refusal + template suggestion, exactly like web:
        # free text outside the 24h window never goes out.
        from app.models import WhatsAppTemplate
        templates = (WhatsAppTemplate.query.filter_by(
            company_id=g.active_company.id, status="APPROVED")
            .order_by(WhatsAppTemplate.name).all())
        return _err(window["label_ar"], 422,
                    code="window_closed", window=window,
                    suggest_template=True,
                    templates=[_wa_template_brief(t)
                               for t in templates])
    denied_confirm = _wa_confirm_or_error(body, {
        "to_name": conv.display_name, "wa_id": conv.wa_id,
        "body": text, "kind": "text", "window": window})
    if denied_confirm:
        return denied_confirm
    integration, denied_integration = \
        _wa_send_integration_or_error(conv)
    if denied_integration:
        return denied_integration
    try:
        message = inbox.send_text(
            conv, integration, text,
            actor_id=current_user.id,
            force=body.get("force") is True)
    except WhatsAppError as exc:
        db.session.rollback()
        return _err(str(exc), 422, code="send_refused",
                    window=_wa_window(conv),
                    suggest_template=not _wa_window(conv)["open"])
    inbox.release_typing(conv, current_user.id)
    return _wa_sent_response(message, conv)


@bp.route("/whatsapp/conversations/<int:conv_id>/send-template",
          methods=["POST"])
def whatsapp_conversation_send_template(conv_id):
    denied = _whatsapp_access_or_error(write=True)
    if denied:
        return denied
    from app.models import WhatsAppTemplate
    from app.services import whatsapp_inbox as inbox
    from app.services.whatsapp_foundation import WhatsAppError
    conv = _wa_conv_or_none(conv_id)
    if conv is None:
        return _err("conversation not found", 404)
    body = request.get_json(silent=True) or {}
    try:
        template_id = int(body.get("template_id"))
    except (TypeError, ValueError):
        return _err("اختر قالبًا معتمدًا أولًا.", 400)
    template = WhatsAppTemplate.query.filter_by(
        id=template_id, company_id=g.active_company.id).first()
    if template is None:
        return _err("القالب غير موجود في شركتك.", 404)
    params = body.get("params") or []
    if not isinstance(params, list):
        return _err("params must be a list", 400)
    params = [str(p).strip() for p in params]
    rendered = template.body_text()
    for i, value in enumerate(params, start=1):
        rendered = rendered.replace("{{%d}}" % i, value)
    denied_confirm = _wa_confirm_or_error(body, {
        "to_name": conv.display_name, "wa_id": conv.wa_id,
        "kind": "template", "template_id": template.id,
        "template_name": template.name,
        "template_title_ar": template.title_ar or template.name,
        "params": params, "body": rendered,
        "window": _wa_window(conv)})
    if denied_confirm:
        return denied_confirm
    try:
        # send_template itself refuses non-APPROVED templates,
        # missing variables, opt-out/blocked/test-mode — the
        # same guards as web, reused not copied.
        integration, denied_integration = \
            _wa_send_integration_or_error(conv)
        if denied_integration:
            return denied_integration
        message = inbox.send_template(
            conv, integration, template,
            params=params, actor_id=current_user.id,
            force=body.get("force") is True)
    except WhatsAppError as exc:
        db.session.rollback()
        return _err(str(exc), 422, code="send_refused")
    return _wa_sent_response(message, conv)


@bp.route("/whatsapp/conversations/<int:conv_id>/drafts/"
          "<int:draft_id>/approve", methods=["POST"])
def whatsapp_draft_approve(conv_id, draft_id):
    """Human approves (optionally edited) an AI draft. Nothing
    is sent before this call, and even here the explicit
    confirmation guard + the 24h window (inside approve_draft →
    send_text) apply."""
    denied = _whatsapp_access_or_error(write=True)
    if denied:
        return denied
    from app.models import WhatsAppAiDraft
    from app.services.whatsapp_ai import approve_draft
    from app.services.whatsapp_foundation import WhatsAppError
    conv = _wa_conv_or_none(conv_id)
    if conv is None:
        return _err("conversation not found", 404)
    draft = WhatsAppAiDraft.query.filter_by(
        id=draft_id, company_id=g.active_company.id,
        conversation_id=conv.id).first()
    if draft is None:
        return _err("draft not found", 404)
    body = request.get_json(silent=True) or {}
    text = (body.get("body") or draft.body or "").strip()
    denied_confirm = _wa_confirm_or_error(body, {
        "to_name": conv.display_name, "wa_id": conv.wa_id,
        "kind": "ai_draft", "draft_id": draft.id, "body": text,
        "edited": text != (draft.body or "").strip(),
        "window": _wa_window(conv)})
    if denied_confirm:
        return denied_confirm
    try:
        integration, denied_integration = \
            _wa_send_integration_or_error(conv)
        if denied_integration:
            return denied_integration
        approve_draft(draft, integration,
                      actor_id=current_user.id,
                      body=text or None)
    except WhatsAppError as exc:
        db.session.rollback()
        return _err(str(exc), 422, code="send_refused",
                    window=_wa_window(conv),
                    suggest_template=not _wa_window(conv)["open"])
    from app.models import WhatsAppMessage
    message = (db.session.get(WhatsAppMessage,
                              draft.sent_message_id)
               if draft.sent_message_id else None)
    return jsonify({
        "draft": _wa_draft_brief(draft),
        "message": (_wa_message_brief(message)
                    if message is not None else None),
        "conversation": _wa_conv_brief(conv, message),
    })


@bp.route("/whatsapp/conversations/<int:conv_id>/drafts/"
          "<int:draft_id>/reject", methods=["POST"])
def whatsapp_draft_reject(conv_id, draft_id):
    """Ignore a draft: human decision, no external send."""
    denied = _whatsapp_access_or_error(write=True)
    if denied:
        return denied
    from app.models import WhatsAppAiDraft
    from app.services.whatsapp_ai import reject_draft
    from app.services.whatsapp_foundation import WhatsAppError
    conv = _wa_conv_or_none(conv_id)
    if conv is None:
        return _err("conversation not found", 404)
    draft = WhatsAppAiDraft.query.filter_by(
        id=draft_id, company_id=g.active_company.id,
        conversation_id=conv.id).first()
    if draft is None:
        return _err("draft not found", 404)
    try:
        reject_draft(draft, actor_id=current_user.id)
    except WhatsAppError as exc:
        db.session.rollback()
        return _err(str(exc), 422, code="draft_refused")
    return jsonify({"draft": _wa_draft_brief(draft)})


@bp.route("/whatsapp/conversations/<int:conv_id>/assign",
          methods=["POST"])
def whatsapp_conversation_assign(conv_id):
    denied = _whatsapp_access_or_error(write=True)
    if denied:
        return denied
    from app.services import whatsapp_inbox as inbox
    from app.services.whatsapp_foundation import WhatsAppError
    conv = _wa_conv_or_none(conv_id)
    if conv is None:
        return _err("conversation not found", 404)
    body = request.get_json(silent=True) or {}
    raw = body.get("assigned_to_id")
    if raw is not None:
        try:
            raw = int(raw)
        except (TypeError, ValueError):
            return _err("assigned_to_id must be an integer "
                        "or null", 400)
    try:
        # assign_conversation validates company membership and
        # notifies the assignee — same path as web.
        inbox.assign_conversation(conv, raw,
                                  actor_id=current_user.id)
    except WhatsAppError as exc:
        db.session.rollback()
        return _err(str(exc), 422, code="assign_refused")
    assignee = (db.session.get(User, conv.assigned_to_id)
                if conv.assigned_to_id else None)
    return jsonify({"conversation": _wa_conv_brief(
        conv, None, assignee)})


@bp.route("/whatsapp/conversations/<int:conv_id>/notes",
          methods=["POST"])
def whatsapp_conversation_add_note(conv_id):
    """Internal note — staff only, never sent to the customer."""
    denied = _whatsapp_access_or_error(write=True)
    if denied:
        return denied
    from app.models import WhatsAppInternalNote
    conv = _wa_conv_or_none(conv_id)
    if conv is None:
        return _err("conversation not found", 404)
    body = request.get_json(silent=True) or {}
    text = (body.get("body") or "").strip()
    if not text:
        return _err("اكتب الملاحظة أولًا.", 400)
    note = WhatsAppInternalNote(
        company_id=g.active_company.id, conversation_id=conv.id,
        body=text[:4000], author_id=current_user.id)
    db.session.add(note)
    db.session.commit()
    return jsonify({"note": {
        "id": note.id, "body": note.body,
        "author": _user_brief(current_user),
        "created_at": _iso(note.created_at)}}), 201


# ─── Contracts (mobile) ─────────────────────────────────────────
# MARSOUD-MOBILE-CONTRACTS-01 (Abdelhamid 2026-12-17) — batch 3:
# contracts on mobile. Thin JSON surface over the SAME web
# contracts services (services/contracts.py): dashboard board,
# responsibility (waiting client review / in execution with us /
# waiting payment), delivery gate, client-reply recording,
# acceptance -> payment due at acceptance + draft invoice due
# within payment_terms (5 business days default) from issue,
# acceptance minutes — no parallel contract logic here. Company
# isolation in every query; access via can_access("contracts.index")
# (role permission + plan module/sub-item + overrides, same
# decision as web), writes additionally require contracts.manage
# exactly like the web routes, and every external/financial
# action needs an explicit confirm:true (manual-action guard,
# MARSOUD-CONTRACTS-GUARD-01) plus a documented guard_reason when
# overriding the natural flow (acceptance before delivery or with
# unmet acceptance items, delivery past the delivery gate).
_CONTRACT_FILTERS = ("all", "waiting_client", "waiting_us",
                     "waiting_payment", "overdue")


def _contracts_access_or_error(write=False):
    from app.services.access import can_access
    allowed, reason = can_access("contracts.index", current_user,
                                 g.active_company)
    if not allowed:
        return _err("contracts access denied", 403, reason=reason)
    if write and not has_permission("contracts.manage"):
        return _err("contracts.manage permission required", 403,
                    reason="permission")
    return None


def _contract_bucket(contract):
    """Board bucket from live sprint/payment state (same states
    services.contracts.responsibility reports, split so waiting
    review and waiting payment are separate mobile filters)."""
    from app.models import PaymentStatus, SprintStatus
    statuses = [s.status for s in contract.sprints]
    if SprintStatus.IN_REVIEW in statuses:
        return "waiting_client"
    if (SprintStatus.IN_PROGRESS in statuses
            or SprintStatus.REWORK in statuses):
        return "waiting_us"
    if any(p.status in (PaymentStatus.DUE, PaymentStatus.INVOICED,
                        PaymentStatus.PARTIALLY_PAID,
                        PaymentStatus.OVERDUE)
           for p in contract.payments):
        return "waiting_payment"
    return None


def _contract_payment_brief(contract, payment):
    from app.services import contracts as svc
    invoice = payment.invoice
    origin = svc.payment_origin(contract, payment)
    expected = svc.expected_payment_date(contract, payment)
    return {
        "id": payment.id,
        "title": payment.title,
        "amount": float(payment.amount or 0),
        "percent": (float(payment.percent)
                    if payment.percent is not None else None),
        "currency": contract.currency,
        "trigger": payment.trigger,
        "trigger_label_ar": svc.payment_auto_label(payment),
        "status": payment.status.value if payment.status else None,
        "status_label_ar": (payment.status.label_ar
                            if payment.status else None),
        "due_date": (payment.due_date.isoformat()
                     if payment.due_date else None),
        "expected_date": expected.isoformat() if expected else None,
        "sprint_ids": [s.id for s in svc.payment_sprints(payment)],
        "origin": origin["origin"],
        "origin_label_ar": origin["label"],
        "origin_reason": origin["reason"],
        "invoice": ({
            "id": invoice.id,
            "number": invoice.number,
            "status": (invoice.status.value
                       if invoice.status else None),
            "total": float(invoice.total or 0),
            "issue_date": (invoice.issue_date.isoformat()
                           if invoice.issue_date else None),
            "due_date": (invoice.due_date.isoformat()
                         if invoice.due_date else None),
        } if invoice is not None else None),
        "paid_at": _iso(payment.paid_at),
    }


def _contract_brief(contract, row=None):
    from app.services import contracts as svc
    if row is None:
        resp = svc.responsibility(contract)
        pct, done, total = svc.contract_progress(contract)
        overdue_items = []
        next_payment = svc.next_due_payment(contract)
        next_action = svc.next_action(contract)
    else:
        resp = row["responsibility"]
        pct, done, total = row["pct"], row["done"], row["total"]
        overdue_items = row["overdue_items"]
        next_payment = row["next_payment"]
        next_action = row["next_action"]
    return {
        "id": contract.id,
        "title": contract.title,
        "contract_number": contract.contract_number,
        "customer_id": contract.customer_id,
        "customer_name": (contract.customer.name
                          if contract.customer else None),
        "status": contract.status.value if contract.status else None,
        "status_label_ar": (contract.status.label_ar
                            if contract.status else None),
        "value": float(contract.value or 0),
        "currency": contract.currency,
        "start_date": (contract.start_date.isoformat()
                       if contract.start_date else None),
        "progress_pct": pct,
        "tasks_done": done,
        "tasks_total": total,
        "bucket": _contract_bucket(contract),
        "responsibility": {
            "holder": resp["holder"],
            "label_ar": resp["label"],
            "short_ar": resp["short"],
            "days_left": resp["days_left"],
            "sprint_id": resp["sprint"].id if resp["sprint"] else None,
        },
        "overdue_items": overdue_items,
        "next_action": {"label_ar": next_action["label"],
                        "kind": next_action["kind"]},
        "next_payment": (_contract_payment_brief(contract, next_payment)
                         if next_payment is not None else None),
        "created_at": _iso(contract.created_at),
    }


def _contract_or_none(contract_id):
    from app.models import Contract
    contract = Contract.query.filter_by(
        id=contract_id, company_id=g.active_company.id).first()
    if contract is None or contract.deleted_at is not None:
        return None
    return contract


def _contract_sprint_or_none(contract, sprint_id):
    from app.models import ContractSprint
    return ContractSprint.query.filter_by(
        id=sprint_id, contract_id=contract.id,
        company_id=g.active_company.id).first()


def _sprint_delivery_blockers(sprint):
    """Preview of the existing delivery gate (deliver_sprint
    enforces it server-side; this only explains it to the UI)."""
    from app.services import contracts as svc
    _pct, done, total = svc.sprint_progress(sprint)
    blockers = []
    if total and done < total:
        blockers.append(f"{total - done} مهمة داخلية غير منتهية")
    unmet = [i for i in sprint.acceptance_items if not i.is_met]
    if unmet:
        blockers.append(f"{len(unmet)} بند قبول غير متحقق")
    return blockers


def _contract_sprint_brief(contract, sprint):
    from app.models import DeliveryStatus, SprintStatus
    from app.services import contracts as svc
    pct, done, total = svc.sprint_progress(sprint)
    deliveries = sorted(sprint.deliveries,
                        key=lambda d: d.cycle_no or 0)
    open_delivery = svc._open_delivery(sprint)
    blockers = _sprint_delivery_blockers(sprint)
    return {
        "id": sprint.id,
        "seq": sprint.seq,
        "title": sprint.title,
        "name_ar": svc.sprint_name(sprint),
        "goal": sprint.goal,
        "status": sprint.status.value if sprint.status else None,
        "status_label_ar": (sprint.status.label_ar
                            if sprint.status else None),
        "duration_days": sprint.duration_days,
        "baseline_start": (sprint.baseline_start.isoformat()
                           if sprint.baseline_start else None),
        "baseline_end": (sprint.baseline_end.isoformat()
                         if sprint.baseline_end else None),
        "forecast_start": (sprint.forecast_start.isoformat()
                           if sprint.forecast_start else None),
        "forecast_end": (sprint.forecast_end.isoformat()
                         if sprint.forecast_end else None),
        "progress_pct": pct,
        "tasks_done": done,
        "tasks_total": total,
        "accepted_at": _iso(sprint.accepted_at),
        "accepted_by": sprint.accepted_by,
        "acceptance_items": [{
            "id": item.id, "seq": item.seq, "text": item.text,
            "is_met": bool(item.is_met),
            "met_at": _iso(item.met_at), "note": item.note,
        } for item in sorted(sprint.acceptance_items,
                             key=lambda i: (i.seq or 0, i.id))],
        "deliveries": [{
            "id": d.id, "cycle_no": d.cycle_no,
            "delivered_at": _iso(d.delivered_at),
            "review_deadline": (d.review_deadline.isoformat()
                                if d.review_deadline else None),
            "client_replied_at": _iso(d.client_replied_at),
            "reply_type": d.reply_type,
            "issues_text": d.issues_text,
            "classification": d.classification,
            "fix_days": d.fix_days,
            "fix_deadline": (d.fix_deadline.isoformat()
                             if d.fix_deadline else None),
            "status": d.status.value if d.status else None,
            "status_label_ar": (d.status.label_ar
                                if d.status else None),
        } for d in deliveries],
        "open_delivery_id": (open_delivery.id
                             if open_delivery is not None
                             and open_delivery.status
                             == DeliveryStatus.IN_REVIEW else None),
        "review_deadline": (
            open_delivery.review_deadline.isoformat()
            if open_delivery is not None
            and open_delivery.review_deadline else None),
        "delivery_blockers": blockers,
        "can_deliver": sprint.status in (
            SprintStatus.IN_PROGRESS, SprintStatus.REWORK),
        "can_reply": bool(
            open_delivery is not None
            and open_delivery.status == DeliveryStatus.IN_REVIEW),
    }


@bp.route("/contracts", methods=["GET"])
def contracts_list():
    denied = _contracts_access_or_error()
    if denied:
        return denied
    from app.models import Contract
    from app.services import contracts as svc
    q = (request.args.get("q") or "").strip()
    filter_key = (request.args.get("filter") or "all").strip()
    if filter_key not in _CONTRACT_FILTERS:
        return _err("unknown filter", 400)
    status = (request.args.get("status") or "").strip()
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        offset = max(int(request.args.get("offset", 0)), 0)
    except (TypeError, ValueError):
        return _err("limit/offset must be integers", 400)
    # MARSOUD-REALTIME-SPEED-01 — board+briefs cached 30s per
    # company (invalidated by the change-feed listener on any
    # contract write); eager-loaded relations kill the per-contract
    # lazy loads. Filters/search/page apply after the cache.
    from app.services import perf_cache
    cache_key = f"contracts_board:{g.active_company.id}"
    cached = perf_cache.get(cache_key)
    if cached is None:
        contracts = (Contract.query
                     .options(joinedload(Contract.customer),
                              selectinload(Contract.sprints),
                              selectinload(Contract.payments))
                     .filter_by(company_id=g.active_company.id)
                     .filter(Contract.deleted_at.is_(None))
                     .order_by(Contract.created_at.desc(),
                               Contract.id.desc()).all())
        # Same aggregated board as web (stats + upcoming payments).
        board = svc.contract_dashboard(contracts=contracts)
        rows = {r["contract"].id: r for r in board["rows"]}
        all_briefs = [_contract_brief(c, rows.get(c.id))
                      for c in contracts]
        all_counts = {"all": len(all_briefs)}
        for key in _CONTRACT_FILTERS[1:]:
            if key == "overdue":
                all_counts[key] = sum(
                    1 for b in all_briefs if b["overdue_items"])
            else:
                all_counts[key] = sum(
                    1 for b in all_briefs if b["bucket"] == key)
        upcoming = [{
            "contract_id": u["contract"].id,
            "contract_title": u["contract"].title,
            "customer_name": (u["contract"].customer.name
                              if u["contract"].customer else None),
            "payment": _contract_payment_brief(u["contract"],
                                               u["payment"]),
            "date": u["date"].isoformat() if u["date"] else None,
            "amount": float(u["amount"] or 0),
            "currency": u["currency"],
        } for u in board["upcoming"][:20]]
        cached = {"briefs": all_briefs, "counts": all_counts,
                  "stats": dict(board["stats"]),
                  "upcoming": upcoming}
        perf_cache.set(cache_key, cached, 30)
    briefs = list(cached["briefs"])
    counts = dict(cached["counts"])
    if q:
        needle = q.lower()
        briefs = [b for b in briefs if needle in " ".join(
            str(b.get(k) or "") for k in
            ("title", "contract_number", "customer_name")).lower()]
    if status:
        briefs = [b for b in briefs if b["status"] == status]
    if filter_key == "overdue":
        briefs = [b for b in briefs if b["overdue_items"]]
    elif filter_key != "all":
        briefs = [b for b in briefs if b["bucket"] == filter_key]
    total = len(briefs)
    stats = dict(cached["stats"])
    stats["waiting_client_review"] = counts["waiting_client"]
    stats["waiting_us"] = counts["waiting_us"]
    stats["waiting_payment"] = counts["waiting_payment"]
    return jsonify({
        "count": len(briefs[offset:offset + limit]),
        "total": total, "limit": limit, "offset": offset,
        "filter": filter_key, "filter_counts": counts,
        "stats": stats,
        "can_manage": has_permission("contracts.manage"),
        "upcoming_payments": cached["upcoming"],
        "contracts": briefs[offset:offset + limit],
    })


@bp.route("/contracts/<int:contract_id>", methods=["GET"])
def contract_detail(contract_id):
    denied = _contracts_access_or_error()
    if denied:
        return denied
    from app.models import AcceptanceMinute
    from app.services import contracts as svc
    contract = _contract_or_none(contract_id)
    if contract is None:
        return _err("contract not found", 404)
    minutes = (AcceptanceMinute.query
               .filter_by(contract_id=contract.id,
                          company_id=g.active_company.id)
               .order_by(AcceptanceMinute.id.desc()).all())
    from app.models import ContractEvent
    events = (ContractEvent.query.filter_by(
        contract_id=contract.id,
        company_id=g.active_company.id)
        .order_by(ContractEvent.id.desc()).limit(20).all())
    return jsonify({
        "contract": _contract_brief(contract),
        "can_manage": has_permission("contracts.manage"),
        "payment_terms_business_days": svc.payment_terms_days(contract),
        "review_days": contract.review_days,
        "rereview_days": contract.rereview_days,
        "notes": contract.notes,
        "sprints": [_contract_sprint_brief(contract, s)
                    for s in svc._ordered_sprints(contract)],
        "payments": [_contract_payment_brief(contract, p)
                     for p in sorted(contract.payments,
                                     key=lambda p: p.id)],
        "minutes": [{
            "id": m.id, "number": m.number, "kind": m.kind,
            "sprint_id": m.sprint_id, "payment_id": m.payment_id,
            "accepted_at": _iso(m.accepted_at),
        } for m in minutes],
        "change_requests": [{
            "id": cr.id, "sprint_id": cr.sprint_id,
            "title": cr.title, "description": cr.description,
            "days_impact": cr.days_impact,
            "value_impact": float(cr.value_impact or 0),
            "status": cr.status.value if cr.status else None,
            "status_label_ar": (cr.status.label_ar
                                if cr.status else None),
            "decided_at": _iso(cr.decided_at),
        } for cr in sorted(contract.change_requests,
                           key=lambda cr: cr.id, reverse=True)],
        "events": [{
            "id": e.id, "event_type": e.event_type,
            "label_ar": svc.event_label_ar(e.event_type),
            "actor": e.actor, "summary": e.summary,
            "sprint_id": e.sprint_id,
            "occurred_at": _iso(e.occurred_at),
        } for e in events],
    })


def _contract_confirm_or_error(body, summary):
    """Manual-action guard: without confirm:true nothing runs;
    the summary is what the app shows in its dialog."""
    if body.get("confirm") is True:
        return None
    return _err("يلزم تأكيد صريح قبل تنفيذ هذا الإجراء", 400,
                code="confirmation_required", summary=summary)


def _contract_action_response(contract, sprint, message):
    from app.models import AcceptanceMinute, PaymentStatus
    due = [p for p in contract.payments
           if p.status in (PaymentStatus.DUE,
                           PaymentStatus.INVOICED,
                           PaymentStatus.PARTIALLY_PAID,
                           PaymentStatus.OVERDUE)]
    minute = (AcceptanceMinute.query
              .filter_by(contract_id=contract.id,
                         company_id=g.active_company.id,
                         sprint_id=sprint.id)
              .order_by(AcceptanceMinute.id.desc()).first())
    return jsonify({
        "ok": True, "message": message,
        "contract": _contract_brief(contract),
        "sprint": _contract_sprint_brief(contract, sprint),
        "due_payments": [_contract_payment_brief(contract, p)
                         for p in sorted(due, key=lambda p: p.id)],
        "minute": ({"id": minute.id, "number": minute.number,
                    "kind": minute.kind}
                   if minute is not None else None),
    })


@bp.route("/contracts/<int:contract_id>/sprints/<int:sprint_id>/reply",
          methods=["POST"])
def contract_sprint_reply(contract_id, sprint_id):
    denied = _contracts_access_or_error(write=True)
    if denied:
        return denied
    from app.models import DeliveryStatus, SprintStatus
    from app.services import contracts as svc
    contract = _contract_or_none(contract_id)
    if contract is None:
        return _err("contract not found", 404)
    sprint = _contract_sprint_or_none(contract, sprint_id)
    if sprint is None:
        return _err("sprint not found", 404)
    body = request.get_json(silent=True) or {}
    reply_type = (body.get("reply_type") or "").strip()
    if reply_type not in ("accepted", "issues", "change_request"):
        return _err("reply_type must be accepted/issues/"
                    "change_request", 400)
    labels = {"accepted": "قبول العميل",
              "issues": "ملاحظات عيوب من العميل",
              "change_request": "طلب تغيير من العميل"}
    summary = (f"تسجيل {labels[reply_type]} على سبرنت "
               f"«{svc.sprint_name(sprint)}» في عقد "
               f"«{contract.title}»")
    if reply_type == "accepted":
        summary += (" — سيُقبل السبرنت وتستحق الدفعات المرتبطة "
                    "به وتتولد فواتيرها المسودة")
    denied = _contract_confirm_or_error(body, summary)
    if denied:
        return denied
    if sprint.status in (SprintStatus.ACCEPTED,
                         SprintStatus.CANCELLED):
        return _err("هذا السبرنت محسوم بالفعل "
                    f"({sprint.status.label_ar})", 422)
    reason = (body.get("guard_reason") or "").strip()
    issues_text = (body.get("issues_text") or "").strip() or None
    try:
        fix_days = int(body.get("fix_days") or 0)
    except (TypeError, ValueError):
        return _err("fix_days must be an integer", 400)
    open_delivery = svc._open_delivery(sprint)
    in_review = bool(open_delivery is not None
                     and open_delivery.status
                     == DeliveryStatus.IN_REVIEW)
    try:
        if reply_type in ("issues", "change_request"):
            if not in_review:
                return _err(
                    "لا توجد دورة مراجعة مفتوحة لهذا السبرنت — "
                    "سلّم السبرنت للعميل أولًا ثم سجّل رده", 422,
                    code="no_open_review")
            if not issues_text:
                return _err("اكتب نص ملاحظات العميل أولًا", 400)
            svc.record_client_reply(
                contract, sprint, "issues",
                issues_text=issues_text,
                classification=("change_request"
                                if reply_type == "change_request"
                                else "defect"),
                fix_days=fix_days)
            message = "تم تسجيل رد العميل وفتح إصلاح الملاحظات."
        else:
            unmet = [i for i in sprint.acceptance_items
                     if not i.is_met]
            overrides = []
            if not in_review:
                overrides.append("قبول قبل التسليم/دورة المراجعة")
            if unmet:
                overrides.append(
                    f"{len(unmet)} بند قبول غير متحقق")
            if overrides and not reason:
                return _err(
                    "هذا القبول تجاوز للمسار الطبيعي ("
                    + "، ".join(overrides)
                    + ") ويحتاج سببًا موثقًا", 422,
                    code="override_reason_required",
                    override_reasons=overrides)
            if in_review:
                svc.record_client_reply(contract, sprint, "accepted")
            else:
                # Documented override only (guard above): accept
                # through the same service so payment due +
                # draft invoice + minute stay identical to web.
                svc.accept_sprint(contract, sprint, notify=True)
            if overrides:
                svc.log_event(
                    contract, "acceptance_override",
                    f"قُبل «{sprint.title}» بتجاوز موثق من الموبايل "
                    f"({ '، '.join(overrides) }): {reason}",
                    sprint=sprint,
                    meta={"origin": "manual", "reason": reason,
                          "overrides": overrides})
            message = ("تم تسجيل قبول العميل — استحقت الدفعات "
                       "المرتبطة وتولدت فواتيرها المسودة.")
        db.session.commit()
    except svc.ContractError as e:
        db.session.rollback()
        return _err(str(e), 422)
    return _contract_action_response(contract, sprint, message)


@bp.route("/contracts/<int:contract_id>/sprints/<int:sprint_id>/deliver",
          methods=["POST"])
def contract_sprint_deliver(contract_id, sprint_id):
    denied = _contracts_access_or_error(write=True)
    if denied:
        return denied
    from app.models import SprintStatus
    from app.services import contracts as svc
    contract = _contract_or_none(contract_id)
    if contract is None:
        return _err("contract not found", 404)
    sprint = _contract_sprint_or_none(contract, sprint_id)
    if sprint is None:
        return _err("sprint not found", 404)
    body = request.get_json(silent=True) or {}
    summary = (f"تسليم سبرنت «{svc.sprint_name(sprint)}» للعميل "
               f"في عقد «{contract.title}» وبدء مهلة المراجعة")
    denied = _contract_confirm_or_error(body, summary)
    if denied:
        return denied
    if sprint.status not in (SprintStatus.IN_PROGRESS,
                             SprintStatus.REWORK):
        return _err(
            "لا يمكن تسليم هذا السبرنت من حالته الحالية "
            f"({sprint.status.label_ar if sprint.status else '—'})"
            " — التسليم للسبرنت قيد التنفيذ أو قيد إصلاح "
            "الملاحظات فقط", 422, code="not_deliverable")
    force = body.get("force") is True
    reason = (body.get("guard_reason") or "").strip()
    blockers = _sprint_delivery_blockers(sprint)
    if blockers and force and not reason:
        return _err("تجاوز بوابة التسليم يحتاج سببًا موثقًا", 422,
                    code="override_reason_required",
                    blockers=blockers)
    try:
        # Same delivery gate as web: deliver_sprint refuses when
        # tasks/acceptance items are unfinished unless forced.
        svc.deliver_sprint(contract, sprint,
                           force=bool(blockers and force))
        if blockers and force:
            svc.log_event(
                contract, "delivery_forced",
                f"سُلّم «{sprint.title}» بتجاوز بوابة التسليم "
                f"من الموبايل: {reason}",
                sprint=sprint,
                meta={"origin": "manual", "reason": reason,
                      "blockers": blockers})
        db.session.commit()
    except svc.ContractError as e:
        db.session.rollback()
        return _err(str(e), 422, code="delivery_gate",
                    blockers=blockers)
    return _contract_action_response(
        contract, sprint,
        "تم تسليم السبرنت وبدأت مهلة مراجعة العميل.")


# ─── Approvals inbox + basic reports (mobile) ───────────────────
# MARSOUD-MOBILE-APPROVALS-REPORTS-01 (Abdelhamid 2026-12-17) —
# batch 4: manager approvals + basic reports. Thin JSON surface
# over the SAME web services, no parallel logic:
#   approvals — leave + late-permission (services/leave.py,
#   services/violation.py, hr_required roles owner/admin/
#   hr_manager exactly like web), advance requests
#   (services/advances.py, advances.manage), cash + item custody
#   requests (services/cash_custody.py / item_custody.py,
#   custody.manage), purchase orders awaiting approval
#   (services/purchase_orders.py, purchase_orders.approve).
#   No expense/quotation approval exists on web today, so none is
#   invented here. The web system does not forbid self-approval,
#   so mobile mirrors web and only flags is_own_request.
#   Every decision needs confirm:true (manual-action guard) and
#   a documented reason is mandatory on rejection.
#   reports — read-only period indicators reusing
#   services/reports.py (income_statement, aging_report) and
#   services/cashflow_forecast.build_forecast, plus invoice/
#   payment, lead and task aggregates scoped exactly like their
#   web lists (lead own-scope, task visibility). Each section is
#   gated by can_access() on its own web endpoint, so role
#   permission + plan module/sub-item + overrides all apply.
_APPROVAL_TYPES = {
    "leave": {
        "label_ar": "طلب إجازة",
        "endpoint": "hr.leave_requests",
    },
    "permission": {
        "label_ar": "طلب استئذان",
        # hr.permission_requests is not in the feature registry;
        # gate on the sibling HR leave surface (same hr module +
        # sub-item) plus the hr_required role check below.
        "endpoint": "hr.leave_requests",
    },
    "advance": {
        "label_ar": "طلب سلفة",
        "endpoint": "advances.index",
    },
    "cash_custody": {
        "label_ar": "طلب عهدة نقدية",
        "endpoint": "custody.index",
    },
    "item_custody": {
        "label_ar": "طلب عهدة عينية",
        "endpoint": "item_custody.index",
    },
    "purchase_order": {
        "label_ar": "طلب شراء",
        "endpoint": "purchase_orders.index",
    },
}


def _approval_type_access(type_key):
    """(allowed, reason) — can this user DECIDE this type?
    Mirrors the web gate for each surface exactly."""
    from app.services.access import can_access
    meta = _APPROVAL_TYPES[type_key]
    allowed, reason = can_access(meta["endpoint"], current_user,
                                 g.active_company)
    if not allowed:
        return False, reason
    if type_key in ("leave", "permission"):
        # Web: @hr_required — owner/admin/hr_manager only.
        if not _role_in(("owner", "admin", "hr_manager")):
            return False, "permission"
    elif type_key == "advance":
        if not has_permission("advances.manage"):
            return False, "permission"
    elif type_key in ("cash_custody", "item_custody"):
        if not has_permission("custody.manage"):
            return False, "permission"
    elif type_key == "purchase_order":
        if not has_permission("purchase_orders.approve"):
            return False, "permission"
    return True, None


def _approvals_access_map():
    out = {}
    for key, meta in _APPROVAL_TYPES.items():
        allowed, reason = _approval_type_access(key)
        out[key] = {"label_ar": meta["label_ar"],
                    "allowed": bool(allowed), "reason": reason}
    return out


def _pending_approvals_query(type_key):
    """MARSOUD-MOBILE-UX18-01 (item 4) — pending query (not rows)
    so counts are SQL COUNT and the list can page with
    limit/offset instead of loading every pending row."""
    cid = g.active_company.id
    if type_key == "leave":
        from app.models import LeaveRequest, LeaveRequestStatus
        return (LeaveRequest.query.filter_by(
            company_id=cid, status=LeaveRequestStatus.PENDING)
            .order_by(LeaveRequest.created_at.asc()))
    if type_key == "permission":
        from app.models import LatePermissionRequest, PermissionStatus
        return (LatePermissionRequest.query.filter_by(
            company_id=cid, status=PermissionStatus.PENDING)
            .order_by(LatePermissionRequest.created_at.asc()))
    if type_key == "advance":
        from app.models import AdvanceRequest, AdvanceRequestStatus
        return (AdvanceRequest.query.filter_by(
            company_id=cid, status=AdvanceRequestStatus.PENDING)
            .order_by(AdvanceRequest.created_at.asc()))
    if type_key == "cash_custody":
        from app.models import CashCustodyRequest, CustodyRequestStatus
        return (CashCustodyRequest.query.filter_by(
            company_id=cid, status=CustodyRequestStatus.PENDING)
            .order_by(CashCustodyRequest.created_at.asc()))
    if type_key == "item_custody":
        from app.models import (ItemCustodyRequest,
                                ItemCustodyRequestStatus)
        return (ItemCustodyRequest.query.filter_by(
            company_id=cid, status=ItemCustodyRequestStatus.PENDING)
            .order_by(ItemCustodyRequest.created_at.asc()))
    from app.models import PurchaseOrder, PurchaseOrderStatus
    return (PurchaseOrder.query.filter_by(
        company_id=cid, status=PurchaseOrderStatus.REQUESTED)
        .filter(PurchaseOrder.deleted_at.is_(None))
        .order_by(PurchaseOrder.created_at.asc()))


def _pending_approvals(type_key):
    return _pending_approvals_query(type_key).all()


def _approval_row(type_key, req_id):
    cid = g.active_company.id
    if type_key == "leave":
        from app.models import LeaveRequest
        model = LeaveRequest
    elif type_key == "permission":
        from app.models import LatePermissionRequest
        model = LatePermissionRequest
    elif type_key == "advance":
        from app.models import AdvanceRequest
        model = AdvanceRequest
    elif type_key == "cash_custody":
        from app.models import CashCustodyRequest
        model = CashCustodyRequest
    elif type_key == "item_custody":
        from app.models import ItemCustodyRequest
        model = ItemCustodyRequest
    else:
        from app.models import PurchaseOrder
        model = PurchaseOrder
    row = model.query.filter_by(id=req_id, company_id=cid).first()
    if row is not None and type_key == "purchase_order" \
            and row.deleted_at is not None:
        return None
    return row


_APPROVAL_STATUS_AR = {
    "PENDING": "بانتظار قرارك",
    "REQUESTED": "بانتظار الاعتماد",
    "APPROVED": "معتمد",
    "REJECTED": "مرفوض",
    "CANCELLED": "ملغى",
}


def _approval_brief(type_key, row, detail=False):
    meta = _APPROVAL_TYPES[type_key]
    status = row.status.value if row.status else None
    brief = {
        "type": type_key,
        "type_label_ar": meta["label_ar"],
        "id": row.id,
        "status": status,
        "status_label_ar": _APPROVAL_STATUS_AR.get(status, status),
        "created_at": _iso(row.created_at),
        "currency": g.active_company.base_currency,
        "amount": None,
        "is_own_request": False,
        "can_decide": status in ("PENDING", "REQUESTED"),
        # Item 16 — age badge + «حسمتها» ordering.
        "reviewed_at": _iso(getattr(row, "reviewed_at", None)
                            or getattr(row, "approved_at", None)),
    }
    rows = []
    from app.services.currency import currency_name_ar

    def money_text(amount, currency=None):
        return (f"{float(amount or 0):,.2f} "
                f"{currency_name_ar(currency or brief['currency'])}")

    def add(label, value):
        if value is not None and str(value).strip() != "":
            rows.append({"label_ar": label, "value": str(value)})

    if type_key == "leave":
        brief["title"] = f"إجازة {row.employee.name}"
        brief["requester_name"] = row.employee.name
        brief["subtitle"] = (
            f"{row.leave_type.name} · "
            f"{row.start_date.isoformat()} إلى "
            f"{row.end_date.isoformat()} · "
            f"{float(row.days_count or 0):g} يوم")
        brief["is_own_request"] = row.created_by == current_user.id
        add("الموظف", row.employee.name)
        add("نوع الإجازة", row.leave_type.name)
        add("من", row.start_date.isoformat())
        add("إلى", row.end_date.isoformat())
        add("عدد الأيام", f"{float(row.days_count or 0):g}")
        add("مدفوعة", "نعم" if row.leave_type.is_paid else "لا")
        add("سبب الطلب", row.reason)
    elif type_key == "permission":
        brief["title"] = f"استئذان {row.employee.name}"
        brief["requester_name"] = row.employee.name
        brief["subtitle"] = (
            f"{row.request_date.isoformat()} · "
            f"{float(row.hours_count or 0):g} ساعة")
        brief["is_own_request"] = row.created_by == current_user.id
        add("الموظف", row.employee.name)
        add("التاريخ", row.request_date.isoformat())
        add("عدد الساعات", f"{float(row.hours_count or 0):g}")
        add("من الساعة",
            row.start_time.strftime("%H:%M") if row.start_time else None)
        add("إلى الساعة",
            row.end_time.strftime("%H:%M") if row.end_time else None)
        add("سبب الطلب", row.reason)
    elif type_key == "advance":
        brief["title"] = f"سلفة {row.employee.name}"
        brief["requester_name"] = row.employee.name
        brief["amount"] = float(row.amount or 0)
        brief["subtitle"] = f"المبلغ المطلوب {money_text(brief['amount'])}"
        brief["is_own_request"] = row.created_by == current_user.id
        add("الموظف", row.employee.name)
        add("المبلغ المطلوب", money_text(brief['amount']))
        add("سبب الطلب", row.reason)
    elif type_key == "cash_custody":
        brief["title"] = f"عهدة نقدية — {row.holder_name}"
        brief["requester_name"] = row.holder_name
        brief["amount"] = float(row.amount or 0)
        brief["subtitle"] = (
            f"المبلغ المطلوب {money_text(brief['amount'])} · {row.purpose}")
        brief["is_own_request"] = row.created_by == current_user.id
        add("المستلم", row.holder_name)
        add("المبلغ المطلوب", money_text(brief['amount']))
        add("الغرض", row.purpose)
        add("مطلوبة قبل",
            row.needed_by_date.isoformat()
            if row.needed_by_date else None)
    elif type_key == "item_custody":
        brief["title"] = f"عهدة عينية — {row.item.name}"
        brief["requester_name"] = row.holder_name
        brief["subtitle"] = f"المستلم {row.holder_name} · {row.purpose}"
        brief["is_own_request"] = row.created_by == current_user.id
        add("العنصر", row.item.name)
        add("الرقم التسلسلي", row.item.serial_number)
        add("المستلم", row.holder_name)
        add("الغرض", row.purpose)
    else:  # purchase_order
        brief["title"] = f"طلب شراء {row.number}"
        brief["requester_name"] = (
            row.requested_by.full_name if row.requested_by else None)
        brief["amount"] = float(row.total or 0)
        brief["currency"] = row.currency
        brief["subtitle"] = (
            f"{row.vendor.name if row.vendor else '—'} · "
            f"الإجمالي {money_text(brief['amount'], row.currency)}")
        brief["is_own_request"] = (
            row.requested_by_id == current_user.id)
        add("رقم الطلب", row.number)
        add("المورد", row.vendor.name if row.vendor else None)
        add("طلبها", brief["requester_name"])
        add("تاريخ الطلب",
            row.issue_date.isoformat() if row.issue_date else None)
        add("الاستلام المتوقع",
            row.expected_date.isoformat() if row.expected_date else None)
        add("قبل الضريبة", money_text(row.subtotal, row.currency))
        add("الضريبة", money_text(row.tax_amount, row.currency))
        add("الإجمالي", money_text(brief['amount'], row.currency))
        add("ملاحظات", row.notes)
        if detail:
            brief["items"] = [{
                "description": i.description,
                "quantity": float(i.quantity or 0),
                "unit_price": float(i.unit_price or 0),
                "line_total": float(i.line_total or 0),
            } for i in row.items]
    if detail:
        brief["detail_rows"] = rows
        # MARSOUD-MOBILE-UX18-01 (item 16, 2026-12-18) —
        # decision context + who decided, so the manager does
        # not decide blind or reopen the web for history.
        brief["context_ar"] = _approval_context_ar(
            type_key, row, money_text)
        reviewer = getattr(row, "reviewer", None) or getattr(
            row, "approved_by", None)
        brief["reviewed_by_name"] = (
            reviewer.full_name if reviewer else None)
        brief["reviewed_at"] = _iso(
            getattr(row, "reviewed_at", None)
            or getattr(row, "approved_at", None)
            or getattr(row, "updated_at", None)
            if status not in ("PENDING", "REQUESTED") else None)
        brief["review_note"] = getattr(row, "review_note", None) \
            or getattr(row, "rejected_reason", None)
        if type_key in ("advance", "cash_custody"):
            brief["payment_methods"] = [{
                "id": pm.id,
                "name": pm.name_ar or pm.name,
                "is_default": bool(pm.is_default),
            } for pm in PaymentMethod.query.filter_by(
                company_id=g.active_company.id, is_active=True)
                .order_by(PaymentMethod.is_default.desc(),
                          PaymentMethod.name).all()]
    return brief


def _approval_context_ar(type_key, row, money_text):
    """Item 16 — one plain-Arabic context line per type, from
    real company-scoped data (leave balance, prior advances,
    open custodies, vendor orders). Never invents a number."""
    cid = g.active_company.id
    try:
        if type_key == "leave":
            from app.models import LeaveBalance
            bal = LeaveBalance.query.filter_by(
                employee_id=row.employee_id,
                leave_type_id=row.leave_type_id,
                year=row.start_date.year).first()
            if bal is None:
                return ["لا يوجد رصيد مسجل لهذا النوع هذه السنة."]
            return [
                f"رصيد {row.leave_type.name} المتبقي: "
                f"{bal.remaining_days:g} يوم "
                f"(المستخدم {float(bal.used_days or 0):g} من "
                f"{float(bal.balance_days or 0):g}) — هذا الطلب "
                f"{float(row.days_count or 0):g} يوم."]
        if type_key == "permission":
            from app.models import LatePermissionRequest, \
                PermissionStatus
            n = LatePermissionRequest.query.filter(
                LatePermissionRequest.company_id == cid,
                LatePermissionRequest.employee_id
                == row.employee_id,
                LatePermissionRequest.status
                == PermissionStatus.APPROVED,
                func.extract("year",
                             LatePermissionRequest.request_date)
                == row.request_date.year,
                func.extract("month",
                             LatePermissionRequest.request_date)
                == row.request_date.month,
            ).count()
            return [f"استئذانات معتمدة له هذا الشهر: {n}."]
        if type_key == "advance":
            from app.models import AdvanceRequest, \
                AdvanceRequestStatus, EmployeeAdvance, AdvanceStatus
            prev = AdvanceRequest.query.filter(
                AdvanceRequest.company_id == cid,
                AdvanceRequest.employee_id == row.employee_id,
                AdvanceRequest.id != row.id,
                AdvanceRequest.status
                == AdvanceRequestStatus.APPROVED).count()
            active = EmployeeAdvance.query.filter_by(
                company_id=cid, employee_id=row.employee_id,
                status=AdvanceStatus.ACTIVE).first()
            lines = [f"سلف سابقة معتمدة: {prev}."]
            if active is not None:
                lines.append(
                    "عليه سلفة نشطة متبقٍّ منها "
                    f"{money_text(float(active.remaining or 0))} "
                    f"(قسط شهري "
                    f"{money_text(float(active.monthly_installment or 0))}).")
            else:
                lines.append("لا توجد سلفة نشطة عليه الآن.")
            return lines
        if type_key == "cash_custody":
            from app.models import CashCustody, CustodyStatus
            q = CashCustody.query.filter(
                CashCustody.company_id == cid,
                CashCustody.status.in_(
                    [CustodyStatus.ISSUED,
                     CustodyStatus.PARTIALLY_SETTLED]))
            if row.employee_id:
                q = q.filter(
                    CashCustody.employee_id == row.employee_id)
            elif row.department_id:
                q = q.filter(
                    CashCustody.department_id == row.department_id)
            open_rows = q.all()
            total = sum(float(c.amount_issued or 0)
                        for c in open_rows)
            return [
                f"عهد نقدية مفتوحة لدى {row.holder_name}: "
                f"{len(open_rows)}"
                + (f" بإجمالي مصروف {money_text(total)}."
                   if open_rows else ".")]
        if type_key == "item_custody":
            from app.models import ItemCustody, ItemCustodyStatus
            q = ItemCustody.query.filter(
                ItemCustody.company_id == cid,
                ItemCustody.status == ItemCustodyStatus.ACTIVE)
            if row.employee_id:
                q = q.filter(
                    ItemCustody.employee_id == row.employee_id)
            elif row.department_id:
                q = q.filter(
                    ItemCustody.department_id == row.department_id)
            return [
                f"عهد عينية نشطة لدى {row.holder_name}: "
                f"{q.count()}."]
        # purchase_order
        from app.models import PurchaseOrder, PurchaseOrderStatus
        open_pos = PurchaseOrder.query.filter(
            PurchaseOrder.company_id == cid,
            PurchaseOrder.vendor_id == row.vendor_id,
            PurchaseOrder.id != row.id,
            PurchaseOrder.deleted_at.is_(None),
            PurchaseOrder.status.in_(
                [PurchaseOrderStatus.APPROVED,
                 PurchaseOrderStatus.PARTIALLY_RECEIVED])).all()
        total = sum(float(p.total or 0) for p in open_pos)
        return [
            f"أوامر شراء مفتوحة مع هذا المورد: {len(open_pos)}"
            + (f" بإجمالي {money_text(total, row.currency)}."
               if open_pos else ".")]
    except Exception:
        db.session.rollback()
        return []


def _decided_approvals_query(type_key):
    """Item 16 — «حسمتها»: decisions THIS manager made, newest
    first. Company-scoped; PO decisions are approved_by_id."""
    cid = g.active_company.id
    if type_key == "purchase_order":
        from app.models import PurchaseOrder, PurchaseOrderStatus
        return (PurchaseOrder.query.filter(
            PurchaseOrder.company_id == cid,
            PurchaseOrder.approved_by_id == current_user.id,
            PurchaseOrder.deleted_at.is_(None),
            PurchaseOrder.status != PurchaseOrderStatus.REQUESTED)
            .order_by(PurchaseOrder.approved_at.desc()
                      .nullslast(),
                      PurchaseOrder.created_at.desc()))
    model_status = {
        "leave": ("LeaveRequest", "LeaveRequestStatus"),
        "permission": ("LatePermissionRequest",
                       "PermissionStatus"),
        "advance": ("AdvanceRequest", "AdvanceRequestStatus"),
        "cash_custody": ("CashCustodyRequest",
                         "CustodyRequestStatus"),
        "item_custody": ("ItemCustodyRequest",
                         "ItemCustodyRequestStatus"),
    }[type_key]
    import app.models as _models
    model = getattr(_models, model_status[0])
    status_enum = getattr(_models, model_status[1])
    return (model.query.filter(
        model.company_id == cid,
        model.reviewed_by == current_user.id,
        model.status != status_enum.PENDING)
        .order_by(model.reviewed_at.desc().nullslast(),
                  model.created_at.desc()))


def _next_pending_approval(exclude_type=None, exclude_id=None):
    """Item 16 — oldest other pending approval this manager may
    decide, for the «التالي» flow inside the detail screen."""
    access = _approvals_access_map()
    best = None
    for key in _APPROVAL_TYPES:
        if not access[key]["allowed"]:
            continue
        q = _pending_approvals_query(key)
        if key == exclude_type and exclude_id is not None:
            q = q.filter(q.column_descriptions[0]["entity"].id
                         != exclude_id)
        row = q.first()
        if row is None:
            continue
        cand = (row.created_at, key, row)
        if best is None or (cand[0] is not None and (
                best[0] is None or cand[0] < best[0])):
            best = cand
    if best is None:
        return None
    brief = _approval_brief(best[1], best[2])
    return {"type": best[1], "id": best[2].id,
            "title": brief["title"],
            "type_label_ar": brief["type_label_ar"]}


@bp.route("/approvals", methods=["GET"])
def approvals_list():
    access = _approvals_access_map()
    if not any(v["allowed"] for v in access.values()):
        return _err("approvals access denied", 403, reason="permission",
                    types=access)
    type_filter = (request.args.get("type") or "all").strip()
    if type_filter != "all" and type_filter not in _APPROVAL_TYPES:
        return _err("unknown type", 400)
    q = (request.args.get("q") or "").strip()
    # MARSOUD-MOBILE-UX18-01 (item 4) — SQL COUNT per type +
    # limit/offset/total. Briefs are built only for the page
    # (search still scans briefs of allowed types, then pages).
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        offset = max(int(request.args.get("offset", 0)), 0)
    except (TypeError, ValueError):
        return _err("limit/offset must be integers", 400)
    # Item 16 — state=decided is the «حسمتها» history tab;
    # default stays the pending inbox (oldest first).
    state = (request.args.get("state") or "pending").strip()
    if state not in ("pending", "decided"):
        return _err("unknown state", 400)
    counts = {}
    items = []
    for key in _APPROVAL_TYPES:
        if not access[key]["allowed"]:
            counts[key] = 0
            continue
        query = (_decided_approvals_query(key)
                 if state == "decided"
                 else _pending_approvals_query(key))
        counts[key] = query.count()
        if type_filter in ("all", key):
            # MARSOUD-REALTIME-SPEED-01 — merging types only needs
            # offset+limit rows per type (each query is already in
            # final sort order), not every pending row. Search still
            # scans, capped per type so one huge queue can't hang it.
            if q:
                rows = query.limit(500).all()
            elif type_filter == key:
                rows = query.offset(offset).limit(limit).all()
            else:
                rows = query.limit(offset + limit).all()
            items.extend(_approval_brief(key, r) for r in rows)
    if q:
        items = [i for i in items
                 if q in (i["title"] or "")
                 or q in (i["subtitle"] or "")
                 or q in (i["requester_name"] or "")]
    if state == "decided":
        items.sort(key=lambda i: i["reviewed_at"]
                   or i["created_at"] or "", reverse=True)
    else:
        items.sort(key=lambda i: i["created_at"] or "")
    if q:
        total = len(items)
        items = items[offset:offset + limit]
    elif type_filter == "all":
        total = sum(counts.values())
        items = items[offset:offset + limit]
    else:
        total = counts.get(type_filter, 0)
    for key in access:
        access[key]["count"] = counts[key]
    return jsonify({
        "count": len(items),
        "total": total,
        "limit": limit, "offset": offset,
        "counts": counts,
        "types": access,
        "currency": g.active_company.base_currency,
        "approvals": items,
    })


@bp.route("/approvals/<type_key>/<int:req_id>", methods=["GET"])
def approval_detail(type_key, req_id):
    if type_key not in _APPROVAL_TYPES:
        return _err("unknown type", 404)
    allowed, reason = _approval_type_access(type_key)
    if not allowed:
        return _err("approvals access denied", 403, reason=reason)
    row = _approval_row(type_key, req_id)
    if row is None:
        return _err("approval not found", 404)
    return jsonify({
        "approval": _approval_brief(type_key, row, detail=True),
        # Item 16 — «التالي» inside the detail screen.
        "next": _next_pending_approval(type_key, req_id),
    })


def _parse_iso_date(raw):
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


@bp.route("/approvals/<type_key>/<int:req_id>/decision",
          methods=["POST"])
def approval_decision(type_key, req_id):
    if type_key not in _APPROVAL_TYPES:
        return _err("unknown type", 404)
    allowed, reason = _approval_type_access(type_key)
    if not allowed:
        return _err("approvals access denied", 403, reason=reason)
    row = _approval_row(type_key, req_id)
    if row is None:
        return _err("approval not found", 404)
    body = request.get_json(silent=True) or {}
    decision = (body.get("decision") or "").strip()
    if decision not in ("approve", "reject"):
        return _err("decision must be approve/reject", 400)
    brief = _approval_brief(type_key, row)
    verb = "اعتماد" if decision == "approve" else "رفض"
    summary = f"{verb} {brief['type_label_ar']} — {brief['title']}"
    if decision == "approve" and type_key == "advance":
        summary += " وصرف السلفة وترحيل قيدها"
    if decision == "approve" and type_key == "cash_custody":
        summary += " وصرف العهدة وترحيل قيدها"
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل تنفيذ هذا القرار", 400,
                    code="confirmation_required", summary=summary)
    note = (body.get("reason") or "").strip()
    if decision == "reject" and not note:
        return _err("سبب الرفض مطلوب — اكتبه ليصل لصاحب الطلب", 400,
                    code="reason_required")
    if not brief["can_decide"]:
        return _err("هذا الطلب محسوم بالفعل "
                    f"({brief['status_label_ar']})", 422,
                    code="already_decided")
    result = {}
    try:
        if type_key == "leave":
            from app.services.leave import (
                approve_leave_request, reject_leave_request,
                LeaveError)
            try:
                if decision == "approve":
                    _req, n = approve_leave_request(
                        row, reviewer_id=current_user.id,
                        review_note=note or None)
                    result = {"attendance_exceptions": n}
                    message = (f"تم اعتماد الإجازة — أُنشئ {n} "
                               "استثناء حضور.")
                else:
                    reject_leave_request(
                        row, reviewer_id=current_user.id,
                        review_note=note)
                    message = "تم رفض طلب الإجازة."
            except LeaveError as e:
                db.session.rollback()
                return _err(str(e), 422)
        elif type_key == "permission":
            from app.services.violation import (
                approve_permission_request, reject_permission_request,
                ViolationError)
            try:
                if decision == "approve":
                    approve_permission_request(
                        row, reviewer_id=current_user.id,
                        review_note=note or None)
                    message = "تم اعتماد طلب الاستئذان."
                else:
                    reject_permission_request(
                        row, reviewer_id=current_user.id,
                        review_note=note)
                    message = "تم رفض طلب الاستئذان."
            except ViolationError as e:
                db.session.rollback()
                return _err(str(e), 422)
        elif type_key == "advance":
            from app.services.advances import (
                approve_advance_request, reject_advance_request,
                AdvanceError)
            try:
                if decision == "approve":
                    try:
                        months = int(body.get("months") or 1)
                    except (TypeError, ValueError):
                        return _err("months must be an integer", 400)
                    adv = approve_advance_request(
                        row, reviewer_id=current_user.id,
                        months=months,
                        disbursed_on=(
                            _parse_iso_date(body.get("disbursed_on"))
                            or date.today()),
                        payment_method_id=(
                            body.get("payment_method_id") or None),
                        review_note=note or None)
                    result = {
                        "advance_id": adv.id,
                        "monthly_installment":
                            float(adv.monthly_installment or 0),
                        "months": adv.months,
                    }
                    message = (
                        "تم اعتماد السلفة وصرفها — القسط الشهري "
                        f"{float(adv.monthly_installment):.2f}.")
                else:
                    reject_advance_request(
                        row, reviewer_id=current_user.id,
                        review_note=note)
                    message = "تم رفض طلب السلفة."
            except AdvanceError as e:
                db.session.rollback()
                return _err(str(e), 422)
        elif type_key == "cash_custody":
            from app.services.cash_custody import (
                approve_custody_request, reject_custody_request,
                CustodyError)
            try:
                if decision == "approve":
                    amount = body.get("amount")
                    custody = approve_custody_request(
                        row, reviewer_id=current_user.id,
                        issued_on=(
                            _parse_iso_date(body.get("issued_on"))
                            or date.today()),
                        settlement_due_date=_parse_iso_date(
                            body.get("settlement_due_date")),
                        payment_method_id=(
                            body.get("payment_method_id") or None),
                        review_note=note or None,
                        amount=(amount if amount not in (None, "")
                                else None))
                    result = {
                        "custody_id": custody.id,
                        "amount_issued":
                            float(custody.amount_issued or 0),
                    }
                    message = (
                        "تم اعتماد الطلب وصرف العهدة — "
                        f"{float(custody.amount_issued):.2f} "
                        f"لـ {custody.holder_name}.")
                else:
                    reject_custody_request(
                        row, reviewer_id=current_user.id,
                        review_note=note)
                    message = "تم رفض طلب العهدة النقدية."
            except CustodyError as e:
                db.session.rollback()
                return _err(str(e), 422)
        elif type_key == "item_custody":
            from app.services.item_custody import (
                approve_item_request, reject_item_request,
                ItemCustodyError)
            try:
                if decision == "approve":
                    custody = approve_item_request(
                        row, reviewer_id=current_user.id,
                        handed_over_on=(
                            _parse_iso_date(body.get("handed_over_on"))
                            or date.today()),
                        condition_at_handover=(
                            (body.get("condition_at_handover")
                             or "").strip() or None),
                        review_note=note or None)
                    result = {"custody_id": custody.id}
                    message = "تم اعتماد الطلب وتسليم العنصر."
                else:
                    reject_item_request(
                        row, reviewer_id=current_user.id,
                        review_note=note)
                    message = "تم رفض طلب العهدة العينية."
            except ItemCustodyError as e:
                db.session.rollback()
                return _err(str(e), 422)
        else:  # purchase_order
            from app.services.purchase_orders import (
                approve_po, reject_po, PurchaseOrderError)
            try:
                if decision == "approve":
                    approve_po(row, actor_id=current_user.id)
                    message = "تم اعتماد أمر الشراء."
                else:
                    reject_po(row, reason=note,
                              actor_id=current_user.id)
                    message = "تم رفض طلب الشراء."
            except PurchaseOrderError as e:
                db.session.rollback()
                return _err(str(e), 422)
    except Exception:
        db.session.rollback()
        raise
    db.session.refresh(row)
    return jsonify({
        "ok": True,
        "message": message,
        "result": result,
        "approval": _approval_brief(type_key, row, detail=True),
        # Item 16 — sequential approvals: hand the client the
        # next waiting request so it need not bounce to the list.
        "next": _next_pending_approval(type_key, req_id),
    })


# ─── Basic reports (read-only) ──────────────────────────────────
_REPORT_PERIODS = {
    "month": "هذا الشهر",
    "last30": "آخر 30 يومًا",
    "quarter": "هذا الربع",
    "year": "هذا العام",
    "custom": "فترة مخصصة",
}


def _report_period():
    """(key, start, end) or an error response tuple marker."""
    key = (request.args.get("period") or "month").strip()
    if key not in _REPORT_PERIODS:
        return None
    today = date.today()
    if key == "month":
        start = today.replace(day=1)
    elif key == "last30":
        start = today - timedelta(days=29)
    elif key == "quarter":
        start = today.replace(
            month=((today.month - 1) // 3) * 3 + 1, day=1)
    elif key == "year":
        start = today.replace(month=1, day=1)
    else:
        start = _parse_iso_date(request.args.get("from"))
        end = _parse_iso_date(request.args.get("to"))
        if not start or not end or end < start:
            return None
        return key, start, end
    return key, start, today


def _reports_access():
    from app.services.access import can_access
    out = {}
    for key, endpoint in (
            ("financial", "reports.index"),
            ("cashflow", "reports.cashflow_forecast"),
            ("leads", "leads.index"),
            ("tasks", "tasks.index")):
        allowed, reason = can_access(endpoint, current_user,
                                     g.active_company)
        out[key] = {"allowed": bool(allowed), "reason": reason}
    if out["cashflow"]["allowed"]:
        from app.services.cashflow_forecast import forecast_enabled
        if not forecast_enabled(g.active_company):
            out["cashflow"] = {"allowed": False, "reason": "disabled"}
    return out


def _period_invoices(start, end):
    return Invoice.query.filter(
        Invoice.company_id == g.active_company.id,
        Invoice.issue_date >= start,
        Invoice.issue_date <= end,
        Invoice.status.notin_((InvoiceStatus.DRAFT,
                               InvoiceStatus.CANCELLED,
                               InvoiceStatus.VOIDED)),
    ).order_by(Invoice.issue_date.desc(), Invoice.id.desc()).all()


def _period_payments(start, end):
    from app.models import Payment
    return Payment.query.filter(
        Payment.company_id == g.active_company.id,
        Payment.payment_date >= start,
        Payment.payment_date <= end,
    ).order_by(Payment.payment_date.desc(), Payment.id.desc()).all()


def _period_payments_page(start, end, offset, limit):
    from app.models import Payment
    return (Payment.query.options(
        joinedload(Payment.invoice).joinedload(Invoice.customer))
        .filter(Payment.company_id == g.active_company.id,
                Payment.payment_date >= start,
                Payment.payment_date <= end)
        .order_by(Payment.payment_date.desc(), Payment.id.desc())
        .offset(offset).limit(limit).all())


def _scoped_leads_query():
    """Same visibility as the web leads list: leads.view_all (or
    the legacy manager roles) sees all, everyone else own +
    created."""
    from app.models import Lead
    q = Lead.query.filter_by(
        company_id=g.active_company.id).filter(
            Lead.deleted_at.is_(None))
    full = has_permission("leads.view_all") or _role_in(
        ("owner", "admin", "sales_manager"))
    if not full:
        q = q.filter(or_(
            Lead.assigned_to_id == current_user.id,
            Lead.created_by_id == current_user.id))
    return q


def _scoped_tasks_query():
    return visible_tasks_query(
        g.active_company.id, current_user.id,
        _full_task_visibility(), _pm_project_ids())


@bp.route("/reports/summary", methods=["GET"])
def reports_summary():
    period = _report_period()
    if period is None:
        return _err("unknown or invalid period", 400)
    key, start, end = period
    access = _reports_access()
    if not any(v["allowed"] for v in access.values()):
        return _err("reports access denied", 403, reason="permission",
                    sections=access)
    cid = g.active_company.id
    out = {
        "period": {
            "key": key,
            "label_ar": _REPORT_PERIODS[key],
            "from": start.isoformat(),
            "to": end.isoformat(),
            "options": [{"key": k, "label_ar": v}
                        for k, v in _REPORT_PERIODS.items()],
        },
        "currency": g.active_company.base_currency,
        "sections": access,
    }
    if access["financial"]["allowed"]:
        from app.services.reports import income_statement, aging_report
        # MARSOUD-MOBILE-UX18-01 (item 4) — SQL aggregates, not
        # .all() + Python sums.
        from app.models import Payment as _Payment
        inv_agg = db.session.query(
            func.count(Invoice.id),
            func.coalesce(func.sum(Invoice.total), 0)).filter(
            Invoice.company_id == cid,
            Invoice.issue_date >= start, Invoice.issue_date <= end,
            Invoice.status.notin_((InvoiceStatus.DRAFT,
                                   InvoiceStatus.CANCELLED,
                                   InvoiceStatus.VOIDED))).one()
        pay_agg = db.session.query(
            func.count(_Payment.id),
            func.coalesce(func.sum(_Payment.amount), 0)).filter(
            _Payment.company_id == cid,
            _Payment.payment_date >= start,
            _Payment.payment_date <= end).one()
        # aging_report is the web receivables truth, drafts
        # included in "current" exactly as on web — mobile does
        # not fork the definition.
        from app.services import perf_cache as _pc
        aging = _pc.get_or_set(
            f"reports_agg:{cid}:aging", 60,
            lambda: aging_report(cid))
        totals = aging["totals"]
        overdue_count = Invoice.query.filter(
            Invoice.company_id == cid,
            Invoice.status.notin_((InvoiceStatus.PAID,
                                   InvoiceStatus.CANCELLED,
                                   InvoiceStatus.REFUNDED,
                                   InvoiceStatus.VOIDED,
                                   InvoiceStatus.WRITTEN_OFF,
                                   InvoiceStatus.DRAFT)),
            Invoice.total - Invoice.paid_amount > 0.01,
            Invoice.due_date.isnot(None),
            Invoice.due_date < date.today()).count()
        from app.services import perf_cache as _pc2
        stmt = _pc2.get_or_set(
            f"reports_agg:{cid}:income:{start}:{end}", 60,
            lambda: income_statement(cid, start_date=start,
                                     end_date=end))
        # MARSOUD-MOBILE-UX18-01 (item 11) — one line per
        # currency, not base-currency only silence.
        inv_by_cur = db.session.query(
            Invoice.currency, func.count(Invoice.id),
            func.coalesce(func.sum(Invoice.total), 0)).filter(
            Invoice.company_id == cid,
            Invoice.issue_date >= start, Invoice.issue_date <= end,
            Invoice.status.notin_((InvoiceStatus.DRAFT,
                                   InvoiceStatus.CANCELLED,
                                   InvoiceStatus.VOIDED))
        ).group_by(Invoice.currency).all()
        pay_by_cur = db.session.query(
            Invoice.currency, func.count(_Payment.id),
            func.coalesce(func.sum(_Payment.amount), 0)).join(
            Invoice, _Payment.invoice_id == Invoice.id).filter(
            _Payment.company_id == cid,
            _Payment.payment_date >= start,
            _Payment.payment_date <= end,
        ).group_by(Invoice.currency).all()
        _cur = {}
        for cur, cnt, total in inv_by_cur:
            _cur.setdefault(cur or "", {})["invoices_count"] = int(cnt)
            _cur[cur or ""]["invoices_total"] = round(float(total), 2)
        for cur, cnt, total in pay_by_cur:
            _cur.setdefault(cur or "", {})["collected_count"] = int(cnt)
            _cur[cur or ""]["collected_total"] = round(float(total), 2)
        out["sales_collection"] = {
            "by_currency": [
                {"currency": cur, **vals}
                for cur, vals in sorted(_cur.items())],
            "invoices_count": int(inv_agg[0] or 0),
            "invoices_total": round(float(inv_agg[1] or 0), 2),
            "collected_count": int(pay_agg[0] or 0),
            "collected_total": round(float(pay_agg[1] or 0), 2),
            "outstanding_total": round(totals["total"], 2),
            "overdue_total": round(
                totals["total"] - totals["current"], 2),
            "overdue_count": overdue_count,
        }
        out["income"] = {
            "revenue": round(stmt["total_revenue"], 2),
            "expenses": round(stmt["total_expense"], 2),
            "net": round(stmt["net_income"], 2),
        }
        out["receivables"] = {
            "total": round(totals["total"], 2),
            "current": round(totals["current"], 2),
            "overdue": round(totals["total"] - totals["current"], 2),
            "d30": round(totals["d30"], 2),
            "d60": round(totals["d60"], 2),
            "d90": round(totals["d90"], 2),
            "d90plus": round(totals["d90plus"], 2),
            "customers_count": len(aging["rows"]),
        }
    if access["cashflow"]["allowed"]:
        from app.services.cashflow_forecast import build_forecast
        from app.services import perf_cache as _pc3
        forecast = _pc3.get_or_set(
            f"reports_agg:{cid}:forecast", 300,
            lambda: build_forecast(g.active_company))
        base = forecast["currencies"][forecast["base_currency"]]
        out["cashflow"] = {
            "currency": forecast["base_currency"],
            "opening": base["opening"],
            "in_total": base["totals"]["in"],
            "out_total": base["totals"]["out"],
            "closing": base["totals"]["closing"],
            "first_negative_label_ar": (
                base["first_negative"]["label_ar"]
                if base["first_negative"] else None),
            "weeks": forecast["weeks"],
            "buckets": [{
                "label_ar": b["label_ar"],
                "start": (b["start"].isoformat()
                          if b["start"] else None),
                "end": b["end"].isoformat() if b["end"] else None,
                "is_overdue": b["is_overdue"],
                "in": b["in"], "out": b["out"],
                "net": b["net"], "closing": b["closing"],
                "events_count": len(b["events"]),
            } for b in base["buckets"][:5]],
        }
    if access["leads"]["allowed"]:
        from app.models import Lead, LeadStatus
        _created_q = _scoped_leads_query().filter(
            Lead.created_at >= datetime.combine(start, datetime.min.time()),
            Lead.created_at < datetime.combine(
                end + timedelta(days=1), datetime.min.time()))
        created_count = _created_q.count()
        converted = _scoped_leads_query().filter(
            Lead.converted_at.isnot(None),
            Lead.converted_at >= datetime.combine(
                start, datetime.min.time()),
            Lead.converted_at < datetime.combine(
                end + timedelta(days=1), datetime.min.time())).count()
        by_status = {
            st.value: n for st, n in db.session.query(
                Lead.status, func.count(Lead.id)).filter(
                Lead.id.in_(_created_q.with_entities(Lead.id))
            ).group_by(Lead.status).all() if st}
        _open_q = _scoped_leads_query().filter(Lead.status.notin_((
            LeadStatus.WON, LeadStatus.LOST,
            LeadStatus.NO_RESPONSE, LeadStatus.UNQUALIFIED)))
        open_agg = db.session.query(
            func.count(Lead.id),
            func.coalesce(func.sum(Lead.expected_value), 0)).filter(
            Lead.id.in_(_open_q.with_entities(Lead.id))).one()
        out["leads"] = {
            "created_count": created_count,
            "won_count": by_status.get(LeadStatus.WON.value, 0),
            "lost_count": by_status.get(LeadStatus.LOST.value, 0),
            "converted_count": converted,
            "conversion_rate_pct": (
                round(converted * 100.0 / created_count, 1)
                if created_count else 0.0),
            "open_count": int(open_agg[0] or 0),
            "open_expected_value": round(float(open_agg[1] or 0), 2),
            "by_status": [{
                "status": s.value, "label_ar": s.label_ar,
                "count": by_status.get(s.value, 0),
            } for s in LeadStatus],
        }
    if access["tasks"]["allowed"]:
        base_q = _scoped_tasks_query().filter(
            Task.archived_at.is_(None))
        created_count = base_q.filter(
            Task.created_at >= datetime.combine(
                start, datetime.min.time()),
            Task.created_at < datetime.combine(
                end + timedelta(days=1), datetime.min.time())).count()
        completed_count = base_q.filter(
            Task.completed_at.isnot(None),
            Task.completed_at >= datetime.combine(
                start, datetime.min.time()),
            Task.completed_at < datetime.combine(
                end + timedelta(days=1), datetime.min.time())).count()
        open_q = base_q.filter(Task.status != TaskStatus.DONE)
        out["tasks"] = {
            "created_count": created_count,
            "completed_count": completed_count,
            "completion_rate_pct": (
                round(completed_count * 100.0 / created_count, 1)
                if created_count else 0.0),
            "open_count": open_q.count(),
            "overdue_count": open_q.filter(
                Task.deadline.isnot(None),
                Task.deadline < date.today()).count(),
            "in_progress_count": base_q.filter(
                Task.status == TaskStatus.IN_PROGRESS).count(),
        }
    return jsonify(out)


_REPORT_ITEM_SECTIONS = {
    "invoices": "financial",
    "payments": "financial",
    "receivables": "financial",
    "income": "financial",
    "cashflow": "cashflow",
    "leads": "leads",
    "tasks": "tasks",
}


@bp.route("/reports/<section>/items", methods=["GET"])
def reports_items(section):
    if section not in _REPORT_ITEM_SECTIONS:
        return _err("unknown section", 404)
    period = _report_period()
    if period is None:
        return _err("unknown or invalid period", 400)
    _key, start, end = period
    access = _reports_access()
    gate = _REPORT_ITEM_SECTIONS[section]
    if not access[gate]["allowed"]:
        return _err("reports access denied", 403,
                    reason=access[gate]["reason"])
    cid = g.active_company.id
    kind = (request.args.get("kind") or "").strip()
    # MARSOUD-MOBILE-UX18-01 (item 4) — limit/offset/total; the
    # old silent [:100] is gone (total says what exists).
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        offset = max(int(request.args.get("offset", 0)), 0)
    except (TypeError, ValueError):
        return _err("limit/offset must be integers", 400)
    items = []
    total_override = None
    if section == "invoices":
        # MARSOUD-REALTIME-SPEED-01 — SQL filter/count/page instead
        # of loading every invoice and slicing in Python.
        if kind == "overdue":
            iq = Invoice.query.filter(
                Invoice.company_id == cid,
                Invoice.status.notin_((InvoiceStatus.PAID,
                                       InvoiceStatus.CANCELLED,
                                       InvoiceStatus.REFUNDED,
                                       InvoiceStatus.VOIDED,
                                       InvoiceStatus.WRITTEN_OFF,
                                       InvoiceStatus.DRAFT)),
                Invoice.total - Invoice.paid_amount > 0.01,
                Invoice.due_date.isnot(None),
                Invoice.due_date < date.today()
            ).order_by(Invoice.due_date.asc(), Invoice.id.asc())
        else:
            iq = Invoice.query.filter(
                Invoice.company_id == cid,
                Invoice.issue_date >= start,
                Invoice.issue_date <= end,
                Invoice.status.notin_((InvoiceStatus.DRAFT,
                                       InvoiceStatus.CANCELLED,
                                       InvoiceStatus.VOIDED)),
            ).order_by(Invoice.issue_date.desc(), Invoice.id.desc())
        total_override = iq.count()
        rows = (iq.options(joinedload(Invoice.customer))
                .offset(offset).limit(limit).all())
        items = [{
            "id": i.id,
            "title": f"فاتورة {i.number}",
            "subtitle": (
                f"{i.customer.name if i.customer else '—'} · "
                f"المتبقي {float(i.balance or 0):.2f} · "
                f"الاستحقاق {i.due_date.isoformat()}"),
            "amount": float(i.total or 0),
            "date": i.issue_date.isoformat() if i.issue_date else None,
            "route": f"/invoices/{i.id}",
        } for i in rows]
    elif section == "payments":
        from app.models import Payment as _Pay
        total_override = _Pay.query.filter(
            _Pay.company_id == cid,
            _Pay.payment_date >= start,
            _Pay.payment_date <= end).count()
        items = [{
            "id": p.id,
            "title": f"تحصيل {float(p.amount or 0):.2f}",
            "subtitle": (
                f"فاتورة {p.invoice.number if p.invoice else '—'}"
                + (f" · {p.invoice.customer.name}"
                   if p.invoice and p.invoice.customer else "")),
            "amount": float(p.amount or 0),
            "date": (p.payment_date.isoformat()
                     if p.payment_date else None),
            "route": (f"/invoices/{p.invoice_id}"
                      if p.invoice_id else None),
        } for p in _period_payments_page(start, end, offset, limit)]
    elif section == "receivables":
        from app.services.reports import aging_report
        from app.services import perf_cache as _pc
        aging = _pc.get_or_set(
            f"reports_agg:{cid}:aging", 60,
            lambda: aging_report(cid))
        items = [{
            "id": r["customer_id"],
            "title": r["customer"],
            "subtitle": (
                f"متأخر {r['total'] - r['current']:.2f} · "
                f"حالي {r['current']:.2f}"),
            "amount": round(r["total"], 2),
            "date": None,
            "route": f"/customers/{r['customer_id']}",
        } for r in sorted(aging["rows"],
                          key=lambda r: -r["total"])]
    elif section == "income":
        from app.services.reports import income_statement
        from app.services import perf_cache as _pc2
        stmt = _pc2.get_or_set(
            f"reports_agg:{cid}:income:{start}:{end}", 60,
            lambda: income_statement(cid, start_date=start,
                                     end_date=end))
        items = (
            [{"id": None, "title": r["name"],
              "subtitle": "إيراد في الفترة",
              "amount": round(r["balance"], 2),
              "date": None, "route": None}
             for r in stmt["revenue"]]
            + [{"id": None, "title": r["name"],
                "subtitle": "مصروف في الفترة",
                "amount": round(r["balance"], 2),
                "date": None, "route": None}
               for r in stmt["expenses"]])
    elif section == "cashflow":
        from app.services.cashflow_forecast import build_forecast
        from app.services import perf_cache as _pc4
        forecast = _pc4.get_or_set(
            f"reports_agg:{cid}:forecast", 300,
            lambda: build_forecast(g.active_company))
        items = [{
            "id": None,
            "title": e["label"],
            "subtitle": ("داخل" if e["direction"] == "in"
                         else "خارج")
                        + f" · {e['currency']}",
            "amount": e["amount"],
            "date": e["date"].isoformat() if e["date"] else None,
            "route": None,
        } for e in forecast["events"]]
    elif section == "leads":
        from app.models import Lead, LeadStatus
        q = _scoped_leads_query()
        if kind == "open":
            q = q.filter(Lead.status.notin_((
                LeadStatus.WON, LeadStatus.LOST,
                LeadStatus.NO_RESPONSE,
                LeadStatus.UNQUALIFIED)))
        elif kind in ("won", "lost", "converted"):
            if kind == "converted":
                q = q.filter(
                    Lead.converted_at.isnot(None),
                    Lead.converted_at >= datetime.combine(
                        start, datetime.min.time()),
                    Lead.converted_at < datetime.combine(
                        end + timedelta(days=1), datetime.min.time()))
            else:
                q = q.filter(
                    Lead.status == (LeadStatus.WON if kind == "won"
                                    else LeadStatus.LOST),
                    Lead.created_at >= datetime.combine(
                        start, datetime.min.time()),
                    Lead.created_at < datetime.combine(
                        end + timedelta(days=1), datetime.min.time()))
        else:
            q = q.filter(
                Lead.created_at >= datetime.combine(
                    start, datetime.min.time()),
                Lead.created_at < datetime.combine(
                    end + timedelta(days=1), datetime.min.time()))
        total_override = q.count()
        rows = (q.options(joinedload(Lead.assigned_to))
                .order_by(Lead.created_at.desc())
                .offset(offset).limit(limit).all())
        items = [{
            "id": l.id,
            "title": l.client_name,
            "subtitle": (
                f"{l.status.label_ar}"
                + (f" · {l.assigned_to.full_name}"
                   if l.assigned_to else "")),
            "amount": (float(l.expected_value)
                       if l.expected_value is not None else None),
            "date": (l.created_at.date().isoformat()
                     if l.created_at else None),
            "route": f"/leads/{l.id}",
        } for l in rows]
    else:  # tasks
        q = _scoped_tasks_query().filter(Task.archived_at.is_(None))
        if kind == "completed":
            q = q.filter(
                Task.completed_at.isnot(None),
                Task.completed_at >= datetime.combine(
                    start, datetime.min.time()),
                Task.completed_at < datetime.combine(
                    end + timedelta(days=1), datetime.min.time()))
        elif kind == "created":
            q = q.filter(
                Task.created_at >= datetime.combine(
                    start, datetime.min.time()),
                Task.created_at < datetime.combine(
                    end + timedelta(days=1), datetime.min.time()))
        elif kind == "overdue":
            q = q.filter(Task.status != TaskStatus.DONE,
                         Task.deadline.isnot(None),
                         Task.deadline < date.today())
        else:  # open
            q = q.filter(Task.status != TaskStatus.DONE)
        total_override = q.count()
        rows = (q.order_by(Task.deadline.asc().nullslast(),
                           Task.created_at.desc())
                .offset(offset).limit(limit).all())
        items = [{
            "id": t.id,
            "title": t.title,
            "subtitle": (
                f"{t.status.label_ar if t.status else '—'}"
                + (f" · الموعد {t.deadline.isoformat()}"
                   if t.deadline else "")),
            "amount": None,
            "date": (t.deadline.isoformat() if t.deadline else None),
            "route": f"/tasks/{t.id}",
        } for t in rows]
    if total_override is None:
        total = len(items)
        items = items[offset:offset + limit]
    else:
        total = total_override
    return jsonify({
        "section": section,
        "kind": kind or None,
        "count": len(items), "total": total,
        "limit": limit, "offset": offset,
        "currency": g.active_company.base_currency,
        "period": {"from": start.isoformat(), "to": end.isoformat()},
        "items": items,
    })


# ─── Global search + «يومي» (mobile UX 18, items 2+3) ──────────
# MARSOUD-MOBILE-UX18-01 (Abdelhamid 2026-12-18) — one grouped
# search (tasks/leads/customers/projects/invoices) and one
# my-day summary with REAL SQL counts, instead of the dashboard
# guessing from capped lists. Every group reuses the exact same
# company scope + visibility + can_access gate as its own list
# screen, so search/my-day can never surface a row the user
# could not open. Company-scoped for every tenant; no new
# permission (each surface's existing gate decides), so plan /
# feature-flag / override rules apply unchanged and there is
# nothing extra for superadmin to manage beyond those gates.

def _search_item(type_key, label_ar, row_id, title, subtitle, route):
    return {"type": type_key, "type_label_ar": label_ar,
            "id": row_id, "title": title,
            "subtitle": subtitle, "route": route}


@bp.route("/search", methods=["GET"])
def global_search():
    q = (request.args.get("q") or "").strip()
    try:
        per = min(max(int(request.args.get("limit_per", 8)), 1), 20)
    except (TypeError, ValueError):
        return _err("limit_per must be an integer", 400)
    groups = []
    if len(q) < 2:
        return jsonify({"q": q, "groups": groups, "total": 0})
    like = f"%{q}%"
    from app.services.access import can_access

    def allowed(endpoint):
        ok, _reason = can_access(endpoint, current_user,
                                 g.active_company)
        return bool(ok)

    # Tasks — same visibility as the tasks list.
    if allowed("tasks.index"):
        base = _scoped_tasks_query().filter(
            Task.archived_at.is_(None), Task.title.ilike(like))
        rows = (base.options(joinedload(Task.project))
                .order_by(Task.deadline.asc().nullslast(),
                          Task.created_at.desc()).limit(per).all())
        groups.append({
            "type": "tasks", "label_ar": "المهام",
            "total": base.count(),
            "items": [_search_item(
                "task", "مهمة", t.id, t.title,
                (t.project.name if t.project else None)
                or (t.status.label_ar if t.status else None),
                f"/tasks/{t.id}") for t in rows]})
    # Leads — same own/all scope as the leads list.
    if allowed("leads.index"):
        from app.models import Lead
        base = _scoped_leads_query().filter(or_(
            Lead.client_name.ilike(like), Lead.phone.ilike(like),
            Lead.email.ilike(like),
            Lead.whatsapp_username.ilike(
                "%" + q.lstrip("@") + "%")))
        rows = base.order_by(Lead.created_at.desc()).limit(per).all()
        groups.append({
            "type": "leads", "label_ar": "العملاء المحتملون",
            "total": base.count(),
            "items": [_search_item(
                "lead", "عميل محتمل", l.id, l.client_name,
                l.status.label_ar if l.status else None,
                f"/leads/{l.id}") for l in rows]})
    # Customers / invoices — same gate helpers as their lists.
    if _customers_access_or_error() is None:
        base = Customer.query.filter(
            Customer.company_id == g.active_company.id,
            Customer.is_active.is_(True), or_(
                Customer.name.ilike(like),
                Customer.contact_person.ilike(like),
                Customer.email.ilike(like),
                Customer.phone.ilike(like)))
        rows = base.order_by(Customer.name.asc()).limit(per).all()
        groups.append({
            "type": "customers", "label_ar": "العملاء",
            "total": base.count(),
            "items": [_search_item(
                "customer", "عميل", c.id, c.name,
                c.contact_person or c.phone,
                f"/customers/{c.id}") for c in rows]})
    if has_permission("projects.view"):
        base = Project.query.filter(
            Project.company_id == g.active_company.id,
            Project.name.ilike(like))
        rows = (base.options(joinedload(Project.customer))
                .order_by(Project.created_at.desc()).limit(per).all())
        groups.append({
            "type": "projects", "label_ar": "المشاريع",
            "total": base.count(),
            "items": [_search_item(
                "project", "مشروع", p.id, p.name,
                p.customer.name if p.customer else None,
                f"/projects/{p.id}") for p in rows]})
    if _invoices_access_or_error() is None:
        base = Invoice.query.filter(
            Invoice.company_id == g.active_company.id).outerjoin(
            Customer, Invoice.customer_id == Customer.id).filter(or_(
                Invoice.number.ilike(like),
                Customer.name.ilike(like)))
        rows = (base.options(joinedload(Invoice.customer))
                .order_by(Invoice.id.desc()).limit(per).all())
        groups.append({
            "type": "invoices", "label_ar": "الفواتير",
            "total": base.count(),
            "items": [_search_item(
                "invoice", "فاتورة", i.id,
                f"فاتورة {i.number}",
                i.customer.name if i.customer else None,
                f"/invoices/{i.id}") for i in rows]})
    groups = [gr for gr in groups if gr["total"] > 0]
    return jsonify({"q": q, "groups": groups,
                    "total": sum(gr["total"] for gr in groups)})


def _my_day_payload():
    """«يومي»: overdue tasks, due-today tasks, lead follow-ups
    (missed + today) and approvals waiting — real counts from
    one endpoint, each row opens its real place."""
    from app.services.time import today_in_company_tz
    today = today_in_company_tz(g.active_company)
    day_start = datetime.combine(today, datetime.min.time())
    day_end = day_start + timedelta(days=1)

    # My open tasks in the active company (primary or member).
    sub = db.session.query(task_assignees.c.task_id).filter(
        task_assignees.c.user_id == current_user.id)
    mine = Task.query.filter(
        Task.company_id == g.active_company.id,
        Task.archived_at.is_(None),
        Task.status != TaskStatus.DONE,
        or_(Task.assigned_to_id == current_user.id,
            Task.id.in_(sub)))
    overdue_q = mine.filter(Task.deadline.isnot(None),
                            Task.deadline < today)
    due_today_q = mine.filter(Task.deadline == today)

    def task_rows(query):
        return [{
            "id": t.id, "title": t.title,
            "subtitle": t.project.name if t.project else None,
            "deadline": t.deadline.isoformat() if t.deadline else None,
            "days_overdue": (today - t.deadline).days
            if t.deadline and t.deadline < today else 0,
            "route": f"/tasks/{t.id}",
        } for t in query.options(joinedload(Task.project)).order_by(
            Task.deadline.asc(), Task.id.asc()).limit(5).all()]

    # Lead follow-ups: next_meeting is the follow-up moment.
    from app.models import Lead, LeadStatus
    from app.services.access import can_access
    leads_ok, _r = can_access("leads.index", current_user,
                              g.active_company)
    follow_missed_q = follow_today_q = None
    if leads_ok:
        open_leads = _scoped_leads_query().filter(
            Lead.status.notin_((LeadStatus.WON, LeadStatus.LOST,
                                LeadStatus.NO_RESPONSE,
                                LeadStatus.UNQUALIFIED)),
            Lead.next_meeting.isnot(None))
        follow_missed_q = open_leads.filter(
            Lead.next_meeting < day_start)
        follow_today_q = open_leads.filter(
            Lead.next_meeting >= day_start,
            Lead.next_meeting < day_end)

    def lead_rows(query):
        if query is None:
            return []
        return [{
            "id": l.id, "title": l.client_name,
            "subtitle": l.status.label_ar if l.status else None,
            "next_meeting": _iso(l.next_meeting),
            "route": f"/leads/{l.id}",
        } for l in query.order_by(
            Lead.next_meeting.asc(), Lead.id.asc()).limit(5).all()]

    # Approvals waiting on me (only types I may decide).
    access = _approvals_access_map()
    appr_counts = {}
    appr_items = []
    for key in _APPROVAL_TYPES:
        if not access[key]["allowed"]:
            continue
        query = _pending_approvals_query(key)
        appr_counts[key] = query.count()
        for row in query.limit(3).all():
            brief = _approval_brief(key, row)
            appr_items.append({
                "type": key, "id": row.id,
                "title": brief.get("title"),
                "subtitle": brief.get("type_label_ar"),
                "created_at": brief.get("created_at"),
                "route": f"/approvals/{key}/{row.id}"})
    appr_items.sort(key=lambda i: i["created_at"] or "")

    # MARSOUD-REALTIME-SPEED-01 — one conditional-aggregate query per
    # pair instead of a COUNT per section.
    task_counts = mine.with_entities(
        func.coalesce(func.sum(case(
            (db.and_(Task.deadline.isnot(None),
                     Task.deadline < today), 1), else_=0)), 0),
        func.coalesce(func.sum(case(
            (Task.deadline == today, 1), else_=0)), 0),
    ).one()
    lead_counts = (0, 0)
    if follow_missed_q is not None:
        from app.models import Lead as _Lead
        lead_counts = open_leads.with_entities(
            func.coalesce(func.sum(case(
                (_Lead.next_meeting < day_start, 1), else_=0)), 0),
            func.coalesce(func.sum(case(
                (db.and_(_Lead.next_meeting >= day_start,
                         _Lead.next_meeting < day_end), 1),
                else_=0)), 0),
        ).one()
    sections = [
        {"key": "overdue_tasks", "label_ar": "مهام متأخرة",
         "count": int(task_counts[0] or 0), "route": "/tasks",
         "items": task_rows(overdue_q)},
        {"key": "due_today_tasks", "label_ar": "مهام مستحقة اليوم",
         "count": int(task_counts[1] or 0), "route": "/tasks",
         "items": task_rows(due_today_q)},
        {"key": "followups_missed", "label_ar": "متابعات فاتت",
         "count": int(lead_counts[0] or 0),
         "route": "/leads", "items": lead_rows(follow_missed_q)},
        {"key": "followups_today", "label_ar": "متابعات اليوم",
         "count": int(lead_counts[1] or 0),
         "route": "/leads", "items": lead_rows(follow_today_q)},
        {"key": "approvals_waiting", "label_ar": "موافقات تنتظرك",
         "count": sum(appr_counts.values()), "route": "/approvals",
         "items": appr_items[:5]},
    ]
    return {
        "date": today.isoformat(),
        "total_attention": sum(s["count"] for s in sections),
        "sections": sections,
    }


@bp.route("/me/my-day", methods=["GET"])
def my_day():
    return jsonify(_my_day_payload())


# ─── Mobile agents: the three distinct Marsoud agents ──────────
# MARSOUD-MOBILE-AGENTS-01 (Abdelhamid 2026-12-17) — batch 5.
# Three DISTINCT agents, never conflated, exactly as on web:
#   accountant = «فهيم أفندي» the accountant (agent.use; writes
#                only as pending proposals confirmed with
#                agent.write, daily write cap, 24h expiry);
#   insights   = «عبدالغفور البرعي» the analyst (insights.use;
#                read-only, no proposals at all);
#   guide      = «ابن الشركة» the guide who knows Marsoud screens
#                and company setup (agent.use via the registry
#                feature agent_guide_index; task writes only as
#                confirmed proposals; floating-button hide/restore
#                preference shared with web).
# Thin JSON surface over the SAME web machinery — routes/agent.py
# logic mirrored call-for-call (conversation resolution, history,
# company context, run_agent / run_agent_turn / run_guide_turn,
# tool_trace persistence, agent_safety execute/cancel) with no
# parallel agent logic. Every endpoint is company-isolated
# (conversations/messages/proposals scoped to user+company+type)
# and gated by can_access() on the agent's web endpoint, so role
# permission + plan module + overrides apply exactly as web.
# NOTE: web guide chat itself is login-only (the floating button
# shows to every member); mobile deliberately applies the stricter
# can_access(agent.guide_index) gate the ticket requires.
# Token quota is the shared monthly company quota (plus the
# per-employee cap) enforced inside run_agent_turn; mobile also
# pre-checks with the same check_quota() so an exhausted quota is
# a guided 429 before anything is persisted, never a bypass.
_MOBILE_AGENTS = {
    "accountant": {
        "name_ar": "فهيم أفندي",
        "role_ar": "محاسبك",
        "description_ar": "اسأله عن القيود والأرصدة والفواتير، "
                          "وأي عملية مالية يقترحها لا تُنفَّذ إلا "
                          "بعد تأكيدك الصريح.",
        "endpoint": "agent.index",
        "permission": "agent.use",
        "write_permission": "agent.write",
        "read_only": False,
        "suggestions": [
            "إيه رصيد الخزينة دلوقتي؟",
            "اعرض آخر القيود المسجلة",
            "مين العملاء اللي عليهم مبالغ متأخرة؟",
        ],
    },
    "insights": {
        "name_ar": "عبدالغفور البرعي",
        "role_ar": "محللك",
        "description_ar": "تقارير ورؤى عن أداء الشركة بالأرقام — "
                          "قراءة وتحليل فقط، لا ينفّذ أي عملية.",
        "endpoint": "agent.insights_index",
        "permission": "insights.use",
        "write_permission": None,
        "read_only": True,
        "suggestions": [
            "حلّل أداء المبيعات هذا الشهر",
            "قارن مصروفات الشهر ده بالشهر اللي فات",
            "إيه أكتر حاجة محتاجة انتباهي في الأرقام؟",
        ],
    },
    "guide": {
        "name_ar": "ابن الشركة",
        "role_ar": "دليلك",
        "description_ar": "يشرح شاشات مرصود ويساعدك في تأسيس "
                          "الشركة خطوة بخطوة، ويقترح روابط "
                          "الشاشات التي تفتح في التطبيق.",
        "endpoint": "agent.guide_index",
        "permission": "agent.use",
        "write_permission": "agent.write",
        "read_only": False,
        "suggestions": [
            "أبدأ منين في تأسيس شركتي على مرصود؟",
            "فين شاشة الفواتير وإزاي أعمل فاتورة؟",
            "إيه اللي ناقص في إعداد شركتي؟",
        ],
    },
}

# Web screen path prefix → real mobile route (only screens that
# actually exist in the app; anything else stays a web_path the
# UI shows as guidance, never a dead in-app link).
_AGENT_SCREEN_ROUTES = (
    ("/agent/insights", "/agents/insights"),
    ("/agent/guide", "/agents/guide"),
    ("/agent", "/agents/accountant"),
    ("/whatsapp", "/whatsapp"),
    ("/contracts", "/contracts"),
    ("/invoices", "/invoices"),
    ("/approvals", "/approvals"),
    ("/reports", "/reports"),
    ("/customers", "/customers"),
    ("/leads", "/leads"),
    ("/projects", "/projects"),
    ("/tasks", "/tasks"),
    ("/meetings", "/meetings"),
    ("/notifications", "/notifications"),
    ("/support", "/support"),
)


def _agent_meta_or_none(key):
    return _MOBILE_AGENTS.get(key)


def _agent_access(key):
    """(allowed, reason) via can_access on the web endpoint."""
    from app.services.access import can_access
    meta = _MOBILE_AGENTS[key]
    allowed, reason = can_access(meta["endpoint"], current_user,
                                 g.active_company)
    return bool(allowed), reason


def _agents_access_map():
    out = {}
    for key, meta in _MOBILE_AGENTS.items():
        allowed, reason = _agent_access(key)
        out[key] = {"name_ar": meta["name_ar"],
                    "allowed": allowed, "reason": reason}
    return out


def _agent_access_or_error(key):
    if key not in _MOBILE_AGENTS:
        return _err("agent not found", 404)
    allowed, reason = _agent_access(key)
    if not allowed:
        return _err("agent access denied", 403, reason=reason,
                    agent=key)
    return None


def _agent_quota_status():
    """Shared monthly AI-token quota state for list/chat headers.
    Read-only mirror of services/quotas (same rows run_agent_turn
    enforces); exhausted only when BLOCK enforcement would refuse
    the next call (company limit or this employee's cap)."""
    from app.models import EmployeeAiCap
    from app.services.quotas import (
        QUOTA_AI_TOKENS_MONTH, count_ai_tokens_this_month,
        count_current, get_quota, is_unlimited,
    )
    company = g.active_company
    quota = get_quota(company, QUOTA_AI_TOKENS_MONTH)
    used = count_current(company, QUOTA_AI_TOKENS_MONTH)
    unlimited = is_unlimited(quota)
    limit = None if unlimited else int(quota.included_amount or 0)
    exhausted = bool(
        not unlimited and quota.enforcement_mode == "BLOCK"
        and limit is not None and used + 1 > limit)
    cap_row = EmployeeAiCap.query.filter_by(
        company_id=company.id, user_id=current_user.id).first()
    employee_cap = (int(cap_row.monthly_cap)
                    if cap_row and cap_row.monthly_cap else None)
    employee_used = (count_ai_tokens_this_month(
        company, user_id=current_user.id)
        if employee_cap else None)
    if (employee_cap and not unlimited
            and employee_used + 1 > employee_cap):
        exhausted = True
    return {
        "used_tokens": used,
        "limit_tokens": limit,
        "unlimited": unlimited,
        "exhausted": exhausted,
        "employee_cap_tokens": employee_cap,
        "employee_used_tokens": employee_used,
    }


def _agent_daily_write_status():
    from app.models import AgentDailyWriteCount
    from app.services.agent_safety import daily_write_cap
    from app.services.time import today_in_company_tz
    cap = daily_write_cap()
    day = today_in_company_tz(g.active_company)
    row = AgentDailyWriteCount.query.filter_by(
        user_id=current_user.id, day=day).first()
    used = row.count if row else 0
    return {"used": used, "limit": cap,
            "unlimited": cap == 0,
            "exhausted": bool(cap and used >= cap)}


def _agent_pending_proposals():
    """This user's PENDING proposals in the active company,
    newest first — the confirm/cancel cards. Company+user scoped
    exactly like the web chat cards."""
    from app.models import AgentProposal, PROPOSAL_PENDING
    # MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 24) — proposals
    # expire after 24h but the flip to EXPIRED is lazy (only on an
    # execute attempt), so days-old PENDING rows rendered as live
    # confirm cards and only failed when tapped. Never offer an
    # expired proposal for confirmation again.
    cutoff = datetime.utcnow() - timedelta(hours=24)
    return (AgentProposal.query.filter_by(
        company_id=g.active_company.id, user_id=current_user.id,
        status=PROPOSAL_PENDING)
        .filter(AgentProposal.created_at >= cutoff)
        .order_by(AgentProposal.created_at.desc()).all())


def _proposal_brief(p):
    from app.services.url_ids import encode_id
    financial = p.tool_name in (
        "create_journal_entry", "create_invoice",
        "record_invoice_payment")
    tool_labels = {
        "create_task": "إنشاء مهمة",
        "create_tasks": "إنشاء مهام",
        "create_journal_entry": "إنشاء قيد محاسبي",
        "create_invoice": "إنشاء فاتورة",
        "record_invoice_payment": "تسجيل دفعة فاتورة",
        "create_customer": "إنشاء عميل",
        "create_lead": "إنشاء عميل محتمل",
        "submit_feature_request": "إرسال طلب ميزة",
    }
    # Item 24: structured detail lines so the mobile card renders
    # organised rows instead of one wall of summary text. Labels and
    # enum values are Arabic; internal ids resolve to names where
    # possible and are never shown raw.
    details = []
    try:
        args = json.loads(p.input_json or "{}")
    except (TypeError, ValueError):
        args = {}
    labels = {
        "title": "العنوان", "name": "الاسم", "amount": "المبلغ",
        "customer_id": "العميل", "customer_name": "العميل",
        "invoice_id": "الفاتورة", "invoice_number": "الفاتورة",
        "assignee_id": "المسؤول", "assigned_to_id": "المسؤول",
        "assignee_name": "المسؤول", "priority": "الأولوية",
        "deadline": "الاستحقاق", "due_date": "الاستحقاق",
        "date": "التاريخ", "description": "الوصف",
        "notes": "ملاحظات", "status": "الحالة",
        "quantity": "الكمية", "unit_price": "سعر الوحدة",
        "total": "الإجمالي", "currency": "العملة",
        "phone": "الهاتف", "email": "البريد الإلكتروني",
        "project_id": "المشروع", "project_name": "المشروع",
        "method": "طريقة الدفع", "payment_method": "طريقة الدفع",
        "tax_rate": "نسبة الضريبة", "discount": "الخصم",
    }
    values_ar = {
        "HIGH": "عالية", "URGENT": "عاجلة", "MEDIUM": "متوسطة",
        "LOW": "منخفضة", "TODO": "جديدة",
        "IN_PROGRESS": "قيد التنفيذ", "REVIEW": "مراجعة",
        "BLOCKED": "متوقفة", "DONE": "منجزة",
        "cash": "نقدي", "bank": "تحويل بنكي",
        "bank_transfer": "تحويل بنكي", "card": "بطاقة",
        "SAR": "ريال سعودي", "EGP": "جنيه مصري",
        "AED": "درهم إماراتي", "USD": "دولار أمريكي",
        "EUR": "يورو",
    }

    def display(key, value):
        if key in ("assignee_id", "assigned_to_id"):
            try:
                user = db.session.get(User, int(value))
            except (TypeError, ValueError):
                user = None
            return (getattr(user, "full_name", None)
                    or getattr(user, "name", None)
                    or "مسؤول محدد") if user else "مسؤول محدد"
        if key == "customer_id":
            try:
                customer = Customer.query.filter_by(
                    id=int(value), company_id=p.company_id).first()
            except (TypeError, ValueError):
                customer = None
            return customer.name if customer else "عميل محدد"
        if key == "invoice_id":
            try:
                invoice = Invoice.query.filter_by(
                    id=int(value), company_id=p.company_id).first()
            except (TypeError, ValueError):
                invoice = None
            return (f"فاتورة {invoice.number}"
                    if invoice else "فاتورة محددة")
        if key == "project_id":
            try:
                project = Project.query.filter_by(
                    id=int(value), company_id=p.company_id).first()
            except (TypeError, ValueError):
                project = None
            return project.name if project else "مشروع محدد"
        return values_ar.get(str(value), str(value))

    if isinstance(args, dict):
        for k, v in args.items():
            if v in (None, "", [], {}):
                continue
            if k in ("company_id", "confirm", "idempotency_key"):
                continue
            if isinstance(v, list):
                for i, item in enumerate(v, 1):
                    if isinstance(item, dict):
                        parts = [
                            f"{labels.get(kk, 'تفاصيل')}: "
                            f"{display(kk, vv)}"
                            for kk, vv in item.items()
                            if vv not in (None, "", [], {})
                            and kk not in (
                                "company_id", "confirm",
                                "idempotency_key")
                        ]
                        if parts:
                            details.append({
                                "label": f"بند {i}",
                                "value": " — ".join(parts),
                            })
                    else:
                        details.append({
                            "label": labels.get(k, "تفاصيل"),
                            "value": display(k, item),
                        })
            elif isinstance(v, dict):
                parts = [
                    f"{labels.get(kk, 'تفاصيل')}: {display(kk, vv)}"
                    for kk, vv in v.items()
                    if vv not in (None, "", [], {})
                ]
                if parts:
                    details.append({
                        "label": labels.get(k, "تفاصيل"),
                        "value": " — ".join(parts),
                    })
            else:
                details.append({
                    "label": labels.get(k, "تفاصيل"),
                    "value": display(k, v),
                })
    status_ar = {
        "PENDING": "بانتظار تأكيدك",
        "EXECUTED": "تم التنفيذ",
        "CANCELLED": "أُلغي",
        "EXPIRED": "انتهت صلاحيته",
    }.get(str(p.status or "").upper(), "حالة أخرى")
    # أ6 — realtime surfaces this proposal touches when executed,
    # so the app invalidates exactly those lists/badges instead
    # of leaving stale screens (plan surface keys).
    surfaces = {
        "create_task": ["tasks", "myDay", "badges"],
        "create_tasks": ["tasks", "myDay", "badges"],
        "create_journal_entry": ["invoices", "myDay", "badges"],
        "create_invoice": ["invoices", "customers", "myDay", "badges"],
        "record_invoice_payment": [
            "invoices", "customers", "myDay", "badges"],
        "create_customer": ["customers", "badges"],
        "create_lead": ["leads", "badges"],
        "submit_feature_request": ["support", "badges"],
    }.get(p.tool_name, ["tasks", "leads", "customers", "invoices",
                        "contracts", "myDay", "badges"])
    return {
        "id": encode_id(p.id),
        "tool": p.tool_name,
        "surfaces": surfaces,
        "tool_label_ar": tool_labels.get(
            p.tool_name, "عملية مقترحة"),
        "summary_ar": p.summary_ar or "",
        "details": details[:20],
        "amount_readable": p.amount_readable or "",
        "status": p.status,
        "status_label_ar": status_ar,
        "is_financial": financial,
        "is_external": p.tool_name == "submit_feature_request",
        "requires_confirmation": True,
        "created_at": _iso(p.created_at),
        "expires_at": _iso(p.created_at + timedelta(hours=24))
        if p.created_at else None,
    }


def _agent_brief(key, quota):
    from app.models import AgentConversation
    meta = _MOBILE_AGENTS[key]
    allowed, reason = _agent_access(key)
    convs = AgentConversation.query.filter_by(
        user_id=current_user.id, company_id=g.active_company.id,
        agent_type=key, is_archived=False)
    last = convs.order_by(
        AgentConversation.last_message_at.desc()).first()
    pending = (0 if meta["read_only"]
               else len(_agent_pending_proposals()))
    return {
        "key": key,
        "name_ar": meta["name_ar"],
        "role_ar": meta["role_ar"],
        "description_ar": meta["description_ar"],
        "read_only": meta["read_only"],
        "allowed": allowed,
        "reason": reason,
        "can_write": bool(meta["write_permission"]
                          and has_permission(
                              meta["write_permission"])),
        "suggestions": meta["suggestions"],
        "conversations_count": convs.count(),
        "last_message_at": _iso(last.last_message_at) if last
        else None,
        "pending_proposals": pending,
        "quota": quota,
        "daily_write": (None if meta["read_only"]
                        else _agent_daily_write_status()),
        "fab_hidden": (bool(getattr(current_user,
                                    "ai_guide_fab_hidden", False))
                       if key == "guide" else None),
    }


@bp.route("/agents", methods=["GET"])
def agents_list():
    quota = _agent_quota_status()
    return jsonify({
        "agents": [_agent_brief(key, quota)
                   for key in _MOBILE_AGENTS],
        "quota": quota,
    })


def _agent_conversation_brief(c):
    from app.services.url_ids import encode_id
    return {
        "id": encode_id(c.id),
        "title": c.title or "محادثة جديدة",
        "last_message_at": _iso(c.last_message_at),
        "created_at": _iso(c.created_at),
    }


def _own_agent_conversation(key, conv_ref):
    """Conversation only if user+company+agent_type all match —
    same isolation predicate as routes/agent.py."""
    from app.models import AgentConversation
    from app.services.url_ids import decode_any_id
    try:
        cid = decode_any_id(conv_ref)
    except Exception:
        return None
    c = db.session.get(AgentConversation, cid) if cid else None
    if (not c or c.user_id != current_user.id
            or c.company_id != g.active_company.id
            or c.agent_type != key or c.is_archived):
        return None
    return c


@bp.route("/agents/<key>/conversations", methods=["GET"])
def agent_conversations_list(key):
    denied = _agent_access_or_error(key)
    if denied:
        return denied
    from app.models import AgentMessage
    from app.services.agent_conversations import (
        list_conversations_for)
    convs = list(list_conversations_for(
        current_user.id, g.active_company.id, key))
    ids = [c.id for c in convs]
    has = set()
    if ids:
        has = {r[0] for r in db.session.query(
            AgentMessage.conversation_id).filter(
            AgentMessage.conversation_id.in_(ids)).distinct()}
    # ب3 — include the latest conversation's messages so the
    # chat opens in ONE request instead of list-then-detail.
    latest = None
    shown = [c for c in convs if c.id in has]
    if shown:
        from app.routes.agent import _load_conversation_history
        msgs = _load_conversation_history(shown[0].id, limit=200)
        latest = {
            "conversation": _agent_conversation_brief(shown[0]),
            "messages": [_agent_message_brief(m) for m in msgs],
        }
    return jsonify({
        "agent": _agent_brief(key, _agent_quota_status()),
        "latest": latest,
        "conversations": [_agent_conversation_brief(c)
                          for c in convs if c.id in has],
        "pending_proposals": (
            [] if _MOBILE_AGENTS[key]["read_only"] else
            [_proposal_brief(p)
             for p in _agent_pending_proposals()]),
    })


@bp.route("/agents/<key>/conversations", methods=["POST"])
def agent_conversation_new(key):
    denied = _agent_access_or_error(key)
    if denied:
        return denied
    from app.services.agent_conversations import create_conversation
    conv = create_conversation(
        current_user.id, g.active_company.id, key)
    return jsonify({"conversation":
                    _agent_conversation_brief(conv)}), 201


def _agent_screen_links(reply, tool_trace):
    """Screen links the guide (or any agent) suggested: markdown
    links in the reply + structured links in tool results, each
    mapped to a real mobile route when one exists."""
    import re as _re
    found = []
    seen = set()

    def add(label, path):
        if not path or not path.startswith("/"):
            return
        path = path.split("?")[0].rstrip("/") or "/"
        if path in seen:
            return
        seen.add(path)
        mobile = None
        for prefix, route in _AGENT_SCREEN_ROUTES:
            if path == prefix or path.startswith(prefix + "/"):
                mobile = route
                break
        found.append({"label_ar": (label or path).strip(),
                      "web_path": path, "mobile_route": mobile})

    for label, path in _re.findall(
            r"\[([^\]]+)\]\((/[^)\s]+)\)", reply or ""):
        add(label, path)
    for entry in tool_trace or []:
        if not isinstance(entry, dict):
            continue
        result = entry.get("result")
        if isinstance(result, dict):
            for link in result.get("links") or []:
                if isinstance(link, dict):
                    add(link.get("title"), link.get("url"))
    return found


def _agent_message_brief(m):
    trace = None
    if m.tool_trace:
        try:
            trace = json.loads(m.tool_trace)
        except Exception:
            trace = None
    return {
        "id": m.id,
        "role": m.role,
        "content": m.content,
        "created_at": _iso(m.created_at),
        "screen_links": (_agent_screen_links(m.content, trace)
                         if m.role == "assistant" else []),
    }


@bp.route("/agents/<key>/conversations/<conv_ref>", methods=["GET"])
def agent_conversation_detail(key, conv_ref):
    denied = _agent_access_or_error(key)
    if denied:
        return denied
    conv = _own_agent_conversation(key, conv_ref)
    if conv is None:
        return _err("conversation not found", 404)
    from app.routes.agent import _load_conversation_history
    msgs = _load_conversation_history(conv.id, limit=200)
    return jsonify({
        "agent": _agent_brief(key, _agent_quota_status()),
        "conversation": _agent_conversation_brief(conv),
        "messages": [_agent_message_brief(m) for m in msgs],
        "pending_proposals": (
            [] if _MOBILE_AGENTS[key]["read_only"] else
            [_proposal_brief(p)
             for p in _agent_pending_proposals()]),
    })


@bp.route("/agents/<key>/chat", methods=["POST"])
def agent_chat(key):
    denied = _agent_access_or_error(key)
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    user_msg = (body.get("message") or "").strip()
    if not user_msg:
        return _err("رسالة فارغة", 400)
    # Quota pre-check with the SAME check_quota run_agent_turn
    # enforces per iteration — exhausted quota is a guided 429
    # and nothing is persisted or sent to any provider.
    from app.services.quotas import (
        QUOTA_AI_TOKENS_MONTH, QuotaBlockedError, check_quota)
    try:
        check_quota(g.active_company, QUOTA_AI_TOKENS_MONTH,
                    incoming=1, user_id=current_user.id)
    except QuotaBlockedError as e:
        return _err(str(e), 429, code="quota_exhausted",
                    quota=_agent_quota_status())

    from app.models import AgentMessage
    from app.services.agent_conversations import (
        create_conversation, touch_conversation)
    conv = None
    if body.get("conversation_id"):
        conv = _own_agent_conversation(
            key, body.get("conversation_id"))
        if conv is None:
            return _err("المحادثة غير موجودة", 404)
    if conv is None:
        conv = create_conversation(
            current_user.id, g.active_company.id, key)
    db.session.add(AgentMessage(
        company_id=g.active_company.id, user_id=current_user.id,
        role="user", content=user_msg, agent_type=key,
        conversation_id=conv.id))
    db.session.commit()
    touch_conversation(conv, first_user_text=user_msg)

    from app.routes.agent import _load_conversation_history
    history = _load_conversation_history(
        conv.id, limit=30 if key == "guide" else 40)
    messages = [{"role": m.role, "content": m.content}
                for m in history
                if m.role in ("user", "assistant")]
    # Task proposals collect on g during the turn (work_tools).
    g._t024_props = []
    try:
        if key == "accountant":
            from app.agent.accountant import run_agent
            from app.agent.company_context import (
                build_company_context)
            reply, _, tool_trace = run_agent(
                messages, g.active_company.id, current_user.id,
                company_context=build_company_context(
                    g.active_company))
        elif key == "insights":
            from app.agent.base import (
                insights_persona, run_agent_turn)
            from app.agent.insights_tools import (
                INSIGHTS_TOOL_SCHEMAS, execute_insights_tool)
            from app.services.ai_providers import DeepseekProvider
            company_context = (
                f"اسم الشركة: {g.active_company.name}\n"
                f"العملة الأساسية: "
                f"{g.active_company.base_currency}\n"
                f"معرّف الشركة (للفلترة الداخلية فقط): "
                f"{g.active_company.id}\n")
            reply, _, tool_trace = run_agent_turn(
                messages=messages,
                company_id=g.active_company.id,
                user_id=current_user.id,
                persona=insights_persona(),
                provider=DeepseekProvider(),
                tools=INSIGHTS_TOOL_SCHEMAS,
                execute_tool_fn=execute_insights_tool,
                company_context=company_context,
                max_iters=8)
        else:  # guide — ابن الشركة
            from app.agent.guide import run_guide_turn
            from app.agent.guide_context import build_guide_context
            current_path = (body.get("current_path")
                            or "").strip()[:200]
            ctx = build_guide_context(
                g.active_company, current_path=current_path)
            reply, _, tool_trace = run_guide_turn(
                messages=messages,
                company_id=g.active_company.id,
                user_id=current_user.id,
                company_context=ctx)
    except QuotaBlockedError as e:
        return _err(str(e), 429, code="quota_exhausted",
                    quota=_agent_quota_status(),
                    conversation_id=_agent_conversation_brief(
                        conv)["id"])
    except Exception as e:  # provider/kill-switch failure
        try:
            current_app.logger.exception(
                "mobile agent turn failed agent=%s co=%s user=%s",
                key, g.active_company.id, current_user.id)
        except Exception:
            pass
        return _err(
            "تعذّر الوصول لمزوّد الذكاء الاصطناعي حاليًا — "
            f"حاول تاني بعد شوية. ({str(e)[:180]})",
            502, code="provider_error",
            conversation_id=_agent_conversation_brief(conv)["id"])

    assistant = AgentMessage(
        company_id=g.active_company.id, user_id=current_user.id,
        role="assistant", content=reply, agent_type=key,
        conversation_id=conv.id,
        tool_trace=json.dumps(tool_trace or [],
                              ensure_ascii=False, default=str))
    db.session.add(assistant)
    db.session.commit()
    touch_conversation(conv)
    return jsonify({
        "agent": key,
        "conversation": _agent_conversation_brief(conv),
        "message": _agent_message_brief(assistant),
        "reply": reply,
        "screen_links": _agent_screen_links(reply, tool_trace),
        # Proposed actions are NEVER executed by the chat itself:
        # financial/external writes wait here for the user's
        # explicit confirmation (agent.write + confirm:true).
        "pending_proposals": (
            [] if _MOBILE_AGENTS[key]["read_only"] else
            [_proposal_brief(p)
             for p in _agent_pending_proposals()]),
        "quota": _agent_quota_status(),
    })


@bp.route("/agents/<key>/proposals/<pid>/execute",
          methods=["POST"])
def agent_proposal_execute(key, pid):
    denied = _agent_access_or_error(key)
    if denied:
        return denied
    meta = _MOBILE_AGENTS[key]
    if meta["read_only"]:
        return _err("عبدالغفور البرعي للقراءة والتحليل فقط — "
                    "لا ينفّذ عمليات", 422, code="read_only_agent")
    # Same write gate as web POST /agent/proposal/<id>/execute.
    if not has_permission(meta["write_permission"]):
        return _err("agent.write permission required", 403)
    from app.models import AgentProposal
    from app.services.url_ids import decode_any_id
    try:
        proposal_id = decode_any_id(pid)
    except Exception:
        proposal_id = None
    p = (db.session.get(AgentProposal, proposal_id)
         if proposal_id else None)
    if p is None or p.company_id != g.active_company.id:
        return _err("الاقتراح غير موجود", 404)
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        # Explicit-confirmation guard: nothing executes without
        # it, financial or external — same contract as batches
        # 1–4 and stricter than a bare web button POST.
        return _err("confirmation required", 400,
                    code="confirmation_required",
                    summary_ar=p.summary_ar or "",
                    proposal=_proposal_brief(p))
    from app.services.agent_safety import execute_proposal
    result, status = execute_proposal(
        p.id, actor_user_id=current_user.id,
        active_company_id=g.active_company.id)
    payload = {"agent": key, "proposal": _proposal_brief(p)}
    payload.update(result if isinstance(result, dict) else {})
    resp = jsonify(payload)
    resp.status_code = status
    return resp


@bp.route("/agents/<key>/proposals/<pid>/cancel",
          methods=["POST"])
def agent_proposal_cancel(key, pid):
    denied = _agent_access_or_error(key)
    if denied:
        return denied
    if _MOBILE_AGENTS[key]["read_only"]:
        return _err("عبدالغفور البرعي للقراءة والتحليل فقط",
                    422, code="read_only_agent")
    from app.services.agent_safety import cancel_proposal
    from app.services.url_ids import decode_any_id
    try:
        proposal_id = decode_any_id(pid)
    except Exception:
        proposal_id = None
    if not proposal_id:
        return _err("الاقتراح غير موجود", 404)
    result, status = cancel_proposal(
        proposal_id, actor_user_id=current_user.id,
        active_company_id=g.active_company.id)
    resp = jsonify({"agent": key, **(result or {})})
    resp.status_code = status
    return resp


@bp.route("/agents/guide/fab-preference", methods=["POST"])
def agent_guide_fab_preference():
    """Hide/restore the floating «ابن الشركة» button — the same
    per-user server preference the web × writes
    (users.ai_guide_fab_hidden), so hiding in the app hides it on
    web too and restoring from the guide screen brings it back."""
    denied = _agent_access_or_error("guide")
    if denied:
        return denied
    body = request.get_json(silent=True) or {}
    raw = body.get("hidden")
    hidden = raw is True or str(raw).lower() in (
        "1", "true", "yes")
    current_user.ai_guide_fab_hidden = hidden
    db.session.commit()
    return jsonify({"ok": True, "hidden": hidden})


@bp.route("/projects", methods=["GET"])
def projects_list():
    # MARSOUD-AGENT-API-01 — was missing a permission check.
    if not has_permission("projects.view"):
        return _err("projects.view permission required", 403)
    q = (request.args.get("q") or "").strip()
    status_arg = (request.args.get("status") or "").strip()
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        offset = max(int(request.args.get("offset", 0)), 0)
    except (TypeError, ValueError):
        return _err("limit/offset must be integers", 400)
    query = Project.query.filter(Project.company_id == g.active_company.id)
    if q:
        query = query.filter(Project.name.ilike(f"%{q}%"))
    if status_arg:
        try:
            query = query.filter(Project.status == ProjectStatus[status_arg])
        except KeyError:
            return _err(f"unknown status: {status_arg}", 400)
    total = query.count()
    projects = (query.options(joinedload(Project.manager),
                              joinedload(Project.customer))
                .order_by(Project.created_at.desc(), Project.id.desc())
                .offset(offset).limit(limit).all())
    # MARSOUD-REALTIME-SPEED-01 — task counts for the whole page in
    # one GROUP BY instead of one query per project.
    counts_by_project = {}
    if projects:
        for pid, status, n in db.session.query(
                Task.project_id, Task.status, func.count(Task.id)
        ).filter(Task.project_id.in_([p.id for p in projects])
                 ).group_by(Task.project_id, Task.status).all():
            bucket = counts_by_project.setdefault(
                pid, {st.value.lower(): 0 for st in TaskStatus})
            if status is not None:
                bucket[status.value.lower()] = n
    return jsonify({
        "count": len(projects), "total": total,
        "limit": limit, "offset": offset,
        "projects": [_project_full(
            p, task_counts=counts_by_project.get(p.id))
            for p in projects],
    })


@bp.route("/projects/<int:project_id>", methods=["GET"])
def project_detail(project_id):
    p = db.session.get(Project, project_id)
    if not p or p.company_id != g.active_company.id:
        return _err("project not found", 404)
    return jsonify({"project": _project_full(p)})


@bp.route("/projects/<int:project_id>/tasks", methods=["GET"])
def project_tasks(project_id):
    p = db.session.get(Project, project_id)
    if not p or p.company_id != g.active_company.id:
        return _err("project not found", 404)

    assigned_to_me = (
        (request.args.get("assigned_to_me") or "true").lower() == "true"
    )
    status_arg = (request.args.get("status") or "").strip()
    limit = min(int(request.args.get("limit", 50) or 50), 200)

    if assigned_to_me:
        # Always scope to current user, regardless of view_all.
        q = visible_tasks_query(
            g.active_company.id, current_user.id, full_visibility=False,
            pm_project_ids=None,
        )
    else:
        # Only allow listing all when the user actually has view_all.
        if not has_permission("tasks.view_all"):
            return _err("assigned_to_me=false requires tasks.view_all", 403)
        q = Task.query.filter(Task.company_id == g.active_company.id)

    q = q.filter(Task.project_id == project_id)
    if status_arg:
        try:
            q = q.filter(Task.status == TaskStatus[status_arg])
        except KeyError:
            return _err(f"unknown status: {status_arg}", 400)
    tasks = (q.options(joinedload(Task.project))
             .order_by(Task.deadline.asc().nullslast(),
                       Task.created_at.desc()).limit(limit).all())
    # One GROUP BY for assignee counts instead of a query per task.
    assignee_counts = {}
    if tasks:
        assignee_counts = dict(db.session.query(
            task_assignees.c.task_id, func.count())
            .filter(task_assignees.c.task_id.in_(
                [t.id for t in tasks]))
            .group_by(task_assignees.c.task_id).all())
    return jsonify({
        "project": _project_brief(p),
        "count": len(tasks),
        "tasks": [_task_brief(
            t, assignee_count=int(assignee_counts.get(t.id, 0)))
            for t in tasks],
    })


@bp.route("/tasks/<int:task_id>", methods=["GET"])
def task_detail(task_id):
    t = db.session.get(Task, task_id)
    if not t or t.company_id != g.active_company.id:
        return _err("task not found", 404)
    full = has_permission("tasks.view_all")
    pm_pids = _pm_project_ids() if _role_in(("project_manager",)) else None
    if not is_visible_to(t, current_user.id, full, pm_pids):
        return _err("task not found", 404)
    return jsonify({"task": _task_full(t)})


# MARSOUD-MOBILE-TASK-CREATE-01 (2026-09-17) — the mobile "Tasks"
# screen shipped in 1.0.6+15 shows the list + filter but had no way
# to CREATE a task; the web /tasks/new page was doing all the
# validation and there was no JSON mirror.  Abdelhamid's Batch 2
# feedback (Image 46): "عاوز اقدر أضيف مهمة زي ما بنضيفها ع الجهاز
# يكون فيها كل حاجة".
#
# This endpoint mirrors app/routes/tasks.py::new() — same validation
# surface, same helpers (set_assignees), same visibility rules — but
# swaps the HTML form parsing for a plain JSON body.  Schedule modes
# (ONCE / DAILY) are OUT of scope here; the mobile only creates
# regular tasks.  Milestone + parent-task are supported but optional.
@bp.route("/tasks", methods=["POST"])
def task_create():
    from app.models import Milestone
    from app.services.tasks_extras import set_assignees
    if not has_permission("tasks.manage"):
        return _err("tasks.manage permission required", 403)

    body = request.get_json(silent=True) or {}
    cid = g.active_company.id

    title = (body.get("title") or "").strip()
    if not title:
        return _err("title is required", 400)

    assignee_ids_raw = body.get("assignee_ids") or []
    if not isinstance(assignee_ids_raw, list) or not assignee_ids_raw:
        return _err("assignee_ids must be a non-empty list", 400)
    try:
        assignee_ids = [int(x) for x in assignee_ids_raw]
    except (TypeError, ValueError):
        return _err("assignee_ids contain invalid entries", 400)

    # Validate every assignee belongs to this tenant.  Same
    # cross-tenant guard tasks.new() uses.
    cid_users = db.session.execute(
        task_assignees.select().where(  # any table with company scope
            False)  # placeholder; use a direct query instead
    )
    from app.models.user import user_companies
    valid_uids = {
        r.user_id for r in db.session.execute(
            user_companies.select().where(
                user_companies.c.company_id == cid)
        ).fetchall()
    }
    if any(uid not in valid_uids for uid in assignee_ids):
        return _err("one or more assignees not in this company", 400)

    project = None
    pid_raw = body.get("project_id")
    if pid_raw is not None:
        try:
            pid = int(pid_raw)
        except (TypeError, ValueError):
            return _err("project_id must be an integer", 400)
        project = db.session.get(Project, pid)
        if not project or project.company_id != cid:
            return _err("project not found", 404)

    milestone_id = None
    m_raw = body.get("milestone_id")
    if m_raw is not None:
        if project is None:
            return _err(
                "milestone_id requires a project_id", 400)
        try:
            milestone_id = int(m_raw)
        except (TypeError, ValueError):
            return _err("milestone_id must be an integer", 400)
        m = db.session.get(Milestone, milestone_id)
        if not m or m.project_id != project.id:
            return _err("milestone does not belong to that project", 400)

    priority_str = (body.get("priority") or "MEDIUM").upper()
    try:
        priority = TaskPriority[priority_str]
    except KeyError:
        return _err(f"unknown priority: {priority_str}", 400)

    # Item 11: web schedule modes. ONCE/DAILY create a TaskSchedule
    # (materialised by cron / immediately if due), not a Task now.
    schedule_mode = (body.get("schedule_mode") or "NONE").upper()
    if schedule_mode in ("ONCE", "DAILY"):
        def _pdate(raw):
            try:
                return date.fromisoformat(str(raw)[:10]) if raw else None
            except (TypeError, ValueError):
                return None
        start_d = _pdate(body.get("schedule_start_date"))
        end_d = (_pdate(body.get("schedule_end_date"))
                 if schedule_mode == "DAILY" else None)
        if not start_d:
            return _err("تاريخ البدء مطلوب للجدولة", 400)
        if schedule_mode == "DAILY" and not end_d:
            return _err("تاريخ الانتهاء مطلوب للتكرار اليومي", 400)
        exclude_weekdays = []
        for x in body.get("schedule_exclude_weekdays") or []:
            try:
                xi = int(x)
            except (TypeError, ValueError):
                continue
            if 0 <= xi <= 6 and xi not in exclude_weekdays:
                exclude_weekdays.append(xi)
        exclude_dates = []
        for x in body.get("schedule_exclude_dates") or []:
            d = _pdate(x)
            if d and d not in exclude_dates:
                exclude_dates.append(d)
        from app.services.task_schedules import (
            create_schedule, ScheduleError)
        from app.services.rich_text import sanitize_html
        try:
            sched = create_schedule(
                company_id=cid,
                created_by_id=current_user.id,
                title=title,
                description=sanitize_html(
                    (body.get("description") or "").strip()) or None,
                priority=priority_str,
                project_id=project.id if project else None,
                milestone_id=milestone_id,
                notes=(body.get("notes") or "").strip() or None,
                assignee_ids=assignee_ids,
                recurrence=schedule_mode,
                start_date=start_d,
                end_date=end_d,
                run_time=(body.get("schedule_time") or "").strip()
                or None,
                exclude_weekdays=(exclude_weekdays
                                  if schedule_mode == "DAILY" else None),
                exclude_dates=(exclude_dates
                               if schedule_mode == "DAILY" else None),
            )
        except ScheduleError as e:
            db.session.rollback()
            return _err(str(e), 400)
        return jsonify({
            "ok": True, "scheduled": True, "schedule_id": sched.id,
            "message": ("تمت جدولة المهمة لتاريخ "
                        f"{start_d.isoformat()}"
                        if schedule_mode == "ONCE" else
                        "تم إنشاء التكرار اليومي للمهمة من "
                        f"{start_d.isoformat()} إلى {end_d.isoformat()}"),
        }), 201

    # Deadline is optional; iso date string.
    deadline = None
    d_raw = (body.get("deadline") or "").strip() if isinstance(
        body.get("deadline"), str) else body.get("deadline")
    if d_raw:
        try:
            deadline = date.fromisoformat(d_raw)
        except ValueError:
            return _err(
                "deadline must be an ISO date (YYYY-MM-DD)", 400)

    # Build the task the same way tasks.new() does.
    t = Task(
        company_id=cid,
        title=title,
        description=__import__("app.services.rich_text", fromlist=["sanitize_html"]).sanitize_html(
            (body.get("description") or "").strip()) or None,
        project_id=project.id if project else None,
        milestone_id=milestone_id,
        assigned_to_id=assignee_ids[0],
        created_by_id=current_user.id,
        priority=priority,
        status=TaskStatus.TODO,
        deadline=deadline,
        notes=(body.get("notes") or "").strip() or None,
    )
    db.session.add(t)
    db.session.flush()

    # Optional parent task.  Reuse the validate_parent helper the
    # web form uses so the cross-tenant + self + cycle guards fire
    # identically.
    parent_raw = body.get("parent_task_id")
    if parent_raw is not None:
        from app.services.task_hierarchy import (
            validate_parent, TaskHierarchyError,
        )
        try:
            parent = validate_parent(t, parent_raw)
        except TaskHierarchyError as e:
            db.session.rollback()
            return _err(str(e), 400)
        t.parent_task_id = parent.id if parent else None

    # Set the assignees via the shared helper so the notification /
    # activity-log side-effects match the web flow.
    try:
        set_assignees(t, assignee_ids, actor_id=current_user.id)
    except TaskError as e:
        db.session.rollback()
        return _err(str(e), 400)

    db.session.commit()
    return jsonify({
        "ok": True,
        "task_id": t.id,
        "task": _task_full(t),
    }), 201


# MARSOUD-MOBILE-TASK-CREATE-01 — companion endpoint that lists
# every user in the active tenant, so the mobile create-task form
# can populate its assignee picker without inventing a new users
# route.  Ships name + email + role for compact display.
@bp.route("/company/users", methods=["GET"])
def company_users_list():
    # MARSOUD-AGENT-API-01 — was missing a permission check; member
    # list is for assignment pickers, gated on tasks.view membership.
    if not has_permission("tasks.view"):
        return _err("tasks.view permission required", 403)
    from app.models.user import user_companies
    cid = g.active_company.id
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == cid)
    ).fetchall()
    users = {u.id: u for u in User.query.filter(
        User.id.in_([r.user_id for r in rows]),
        User.is_active.is_(True)).all()} if rows else {}
    result = []
    for r in rows:
        u = users.get(r.user_id)
        if not u:
            continue
        result.append({
            "id": u.id,
            "name": u.full_name or u.email,
            "email": u.email,
            "role": r.role or "",
            "is_me": u.id == current_user.id,
        })
    # Put me first, then sort the rest by name so the picker is
    # predictable.
    result.sort(key=lambda x: (not x["is_me"], x["name"]))
    from app.services.http_cache import etag_jsonify
    return etag_jsonify({"count": len(result), "users": result},
                        max_age=120)


@bp.route("/tasks/search", methods=["GET"])
def tasks_search():
    q = (request.args.get("q") or "").strip()
    project_id = request.args.get("project_id", type=int)
    limit = min(int(request.args.get("limit", 20) or 20), 100)
    if not q:
        return _err("q is required", 400)
    full = has_permission("tasks.view_all")
    pm_pids = _pm_project_ids() if _role_in(("project_manager",)) else None
    base = visible_tasks_query(
        g.active_company.id, current_user.id, full, pm_pids,
    )
    base = base.filter(Task.title.ilike(f"%{q}%"))
    if project_id:
        base = base.filter(Task.project_id == project_id)
    tasks = base.order_by(Task.created_at.desc()).limit(limit).all()
    return jsonify({
        "count": len(tasks),
        "tasks": [_task_brief(t) for t in tasks],
    })


@bp.route("/tasks/<int:task_id>/status", methods=["POST"])
def task_status(task_id):
    t = db.session.get(Task, task_id)
    if not t or t.company_id != g.active_company.id:
        return _err("task not found", 404)
    full = has_permission("tasks.view_all")
    pm_pids = _pm_project_ids() if _role_in(("project_manager",)) else None
    if not is_visible_to(t, current_user.id, full, pm_pids):
        return _err("task not found", 404)
    if not has_permission("tasks.manage") and current_user.id not in assignee_ids_for(t):
        return _err("not permitted to change this task's status", 403)
    body = request.get_json(silent=True) or {}
    new_status = (body.get("status") or "").strip()
    if not new_status:
        return _err("status is required", 400)
    if new_status not in {s.value for s in TaskStatus}:
        return _err(f"unknown status: {new_status}", 400)
    try:
        set_task_status(t, new_status, by_user_id=current_user.id)
    except CRMError as e:
        return _err(str(e), 400)
    return jsonify({"task": _task_full(t)})


@bp.route("/tasks/<int:task_id>/comments", methods=["POST"])
def task_comment(task_id):
    t = db.session.get(Task, task_id)
    if not t or t.company_id != g.active_company.id:
        return _err("task not found", 404)
    full = has_permission("tasks.view_all")
    pm_pids = _pm_project_ids() if _role_in(("project_manager",)) else None
    if not is_visible_to(t, current_user.id, full, pm_pids):
        return _err("task not found", 404)
    body = request.get_json(silent=True) or {}
    content = (body.get("content") or "").strip()
    if not content:
        return _err("content is required", 400)
    try:
        c = add_comment(t, content, user_id=current_user.id)
    except TaskError as e:
        return _err(str(e), 400)
    # MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 8) — @mentions
    # from mobile notify exactly like the web comment route.
    try:
        from app.services.mentions import parse_mention_ids, notify_mentions
        _mids = parse_mention_ids(content)
        if _mids:
            notify_mentions(
                actor_user_id=current_user.id,
                mentioned_user_ids=_mids,
                company_id=t.company_id,
                entity_kind="task",
                entity_label=f"مهمة: {t.title}",
                link_url=f"/tasks/{t.id}",
                snippet=content[:200],
            )
    except Exception:
        db.session.rollback()
    return jsonify({
        "comment": {
            "id": c.id,
            "user": _user_brief(c.user),
            "content": c.content,
            "created_at": _iso(c.created_at),
        },
    })



@bp.route("/tasks/create-options", methods=["GET"])
def task_create_options():
    """Item 11: web task-form extras for mobile — milestones per
    project, parent-task candidates, saved templates."""
    from app.models import Milestone
    cid = g.active_company.id
    milestones = {}
    rows = (Milestone.query.join(Project, Milestone.project_id == Project.id)
            .filter(Project.company_id == cid)
            .order_by(Milestone.order, Milestone.id).all())
    for m in rows:
        milestones.setdefault(str(m.project_id), []).append(
            {"id": m.id, "name": m.name})
    parents = (Task.query.filter(
        Task.company_id == cid, Task.archived_at.is_(None),
        Task.parent_task_id.is_(None))
        .order_by(Task.created_at.desc()).limit(100).all())
    templates = []
    try:
        from sqlalchemy import text as _text
        trows = db.session.execute(_text(
            "SELECT id, name, payload_json FROM task_templates "
            "WHERE company_id = :c ORDER BY name"), {"c": cid}).fetchall()
        for r in trows:
            try:
                payload = json.loads(r[2] or "{}")
            except (TypeError, ValueError):
                payload = {}
            templates.append({"id": r[0], "name": r[1],
                              "payload": payload})
    except Exception:
        db.session.rollback()
        templates = []
    customers = (Customer.query.filter_by(
        company_id=cid, is_active=True)
        .order_by(Customer.name).limit(200).all())
    managers = []
    try:
        from app.routes.projects import _project_managers
        managers = [{"id": u.id,
                     "name": getattr(u, "full_name", None)
                     or getattr(u, "name", None) or u.email}
                    for u in _project_managers()]
    except Exception:
        managers = []
    if not managers:
        managers = [{"id": current_user.id,
                     "name": getattr(current_user, "full_name", None)
                     or current_user.email}]
    project_types = [r[0] for r in db.session.query(Project.type)
                     .filter(Project.company_id == cid,
                             Project.type.isnot(None))
                     .distinct().limit(20).all() if r[0]]
    from app.services.http_cache import etag_jsonify
    return etag_jsonify({
        "milestones_by_project": milestones,
        "parent_tasks": [{"id": t.id, "title": t.title,
                          "project_id": t.project_id} for t in parents],
        "templates": templates,
        "customers": [{"id": c.id, "name": c.name} for c in customers],
        "managers": managers,
        "project_types": project_types,
        "can_create_project": has_permission("projects.create"),
        "can_manage_projects": has_permission("projects.manage"),
    }, max_age=120)



@bp.route("/tasks/<int:task_id>/save-template", methods=["POST"])
def task_save_template(task_id):
    """Item 11: save an existing task as a reusable template,
    exactly like web POST /tasks/<hid>/save-template."""
    if not has_permission("tasks.manage"):
        return _err("ليست لديك صلاحية إدارة المهام", 403)
    t = db.session.get(Task, task_id)
    if not t or t.company_id != g.active_company.id:
        return _err("المهمة غير موجودة", 404)
    full = has_permission("tasks.view_all")
    pm_pids = _pm_project_ids() if _role_in(("project_manager",)) else None
    if not is_visible_to(t, current_user.id, full, pm_pids):
        return _err("المهمة غير موجودة", 404)
    body = request.get_json(silent=True) or {}
    name = ((body.get("name") or "").strip()
            or (t.title or "قالب"))[:120]
    from app.services.tasks_extras import assignee_ids_for
    payload = {
        "title": t.title or "",
        "description": t.description or "",
        "priority": t.priority.name if t.priority else "MEDIUM",
        "notes": t.notes or "",
        "project_id": t.project_id,
        "milestone_id": t.milestone_id,
        "parent_task_id": t.parent_task_id,
        "assignee_ids": list(assignee_ids_for(t)),
    }
    from sqlalchemy import text as _text
    try:
        count = db.session.execute(_text(
            "SELECT COUNT(*) FROM task_templates "
            "WHERE company_id = :c"),
            {"c": g.active_company.id}).scalar() or 0
        if count >= 200:
            return _err(
                "وصلت للحد الأقصى من القوالب (200). "
                "احذف قالبًا قديمًا أولًا.", 400)
        result = db.session.execute(_text(
            "INSERT INTO task_templates "
            "(company_id, name, payload_json, created_by_id, created_at) "
            "VALUES (:c, :n, :p, :u, :t) RETURNING id"),
            {"c": g.active_company.id, "n": name,
             "p": json.dumps(payload, ensure_ascii=False),
             "u": current_user.id,
             "t": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")})
        template_id = result.scalar()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return jsonify({"ok": True, "template": {
        "id": template_id, "name": name, "payload": payload}}), 201


@bp.route("/tasks/templates/<int:template_id>", methods=["DELETE"])
def task_delete_template(template_id):
    """Item 11: delete a saved template (web parity), confirm-guarded."""
    if not has_permission("tasks.manage"):
        return _err("ليست لديك صلاحية إدارة المهام", 403)
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل حذف القالب", 400,
                    code="confirmation_required")
    from sqlalchemy import text as _text
    result = db.session.execute(_text(
        "DELETE FROM task_templates "
        "WHERE id = :i AND company_id = :c"),
        {"i": template_id, "c": g.active_company.id})
    if not result.rowcount:
        db.session.rollback()
        return _err("القالب غير موجود", 404)
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/tasks/quick-project", methods=["POST"])
def task_quick_project():
    """Item 11: quick-create a project from the task form (web
    parity), company-scoped with projects.create permission."""
    if not has_permission("projects.create"):
        return _err("ليست لديك صلاحية إنشاء مشروع", 403,
                    reason="permission")
    body = request.get_json(silent=True) or {}
    cid = g.active_company.id
    name = (body.get("name") or "").strip()
    ptype = (body.get("type") or "").strip()
    if not name or not ptype:
        return _err("اسم المشروع والنوع مطلوبان", 400)
    try:
        customer_id = int(body.get("customer_id") or 0)
        manager_id = int(body.get("manager_id") or 0)
    except (TypeError, ValueError):
        return _err("بيانات المشروع غير صحيحة", 400)
    customer = Customer.query.filter_by(
        id=customer_id, company_id=cid).first()
    if not customer:
        return _err("العميل غير موجود في هذه الشركة", 400)
    try:
        from app.routes.projects import _project_managers
        manager_ids = [u.id for u in _project_managers()]
    except Exception:
        manager_ids = [current_user.id]
    if manager_id not in manager_ids:
        return _err("مدير المشروع غير صالح", 400)
    def _pd(raw):
        try:
            return date.fromisoformat(str(raw)[:10]) if raw else None
        except (TypeError, ValueError):
            return None
    start_d, end_d = _pd(body.get("start_date")), _pd(body.get("end_date"))
    if not start_d or not end_d:
        return _err("تواريخ البداية والنهاية مطلوبة", 400)
    if end_d <= start_d:
        return _err("تاريخ النهاية يجب أن يكون بعد البداية", 400)
    from app.models import ProjectStatus, ProjectStatusEvent
    from app.services.numbering import next_number
    project = Project(
        company_id=cid, number=next_number(cid, "PROJECT"),
        name=name, customer_id=customer_id, type=ptype,
        manager_id=manager_id, start_date=start_d, end_date=end_d,
        status=ProjectStatus.PLANNING)
    db.session.add(project)
    db.session.flush()
    db.session.add(ProjectStatusEvent(
        project_id=project.id, from_status=None,
        to_status=ProjectStatus.PLANNING,
        changed_by_id=current_user.id, note="إنشاء المشروع"))
    db.session.commit()
    return jsonify({"ok": True,
                    "project": {"id": project.id,
                                "name": project.name}}), 201


@bp.route("/tasks/quick-milestone", methods=["POST"])
def task_quick_milestone():
    """Item 11: quick-create a milestone from the task form."""
    if not has_permission("projects.manage"):
        return _err("ليست لديك صلاحية إدارة المشاريع", 403,
                    reason="permission")
    body = request.get_json(silent=True) or {}
    try:
        pid = int(body.get("project_id") or 0)
    except (TypeError, ValueError):
        pid = 0
    project = Project.query.filter_by(
        id=pid, company_id=g.active_company.id).first()
    if not project:
        return _err("project not found", 404)
    name = (body.get("name") or "").strip()
    if not name:
        return _err("اسم المرحلة مطلوب", 400)
    from app.models import Milestone
    next_order = (db.session.query(
        func.coalesce(func.max(Milestone.order), 0))
        .filter_by(project_id=project.id).scalar() or 0) + 1
    target = None
    if body.get("target_date"):
        try:
            target = date.fromisoformat(str(body["target_date"])[:10])
        except (TypeError, ValueError):
            target = None
    milestone = Milestone(project_id=project.id, name=name,
                          target_date=target, order=next_order)
    db.session.add(milestone)
    db.session.commit()
    return jsonify({"ok": True, "milestone": {
        "id": milestone.id, "name": milestone.name,
        "project_id": project.id}}), 201


@bp.route("/tasks/<int:task_id>/attachments", methods=["POST"])
def task_attachment_upload(task_id):
    """Item 11: attach files to a task from mobile — same
    save_document path/validation as web creation uploads."""
    t = db.session.get(Task, task_id)
    if not t or t.company_id != g.active_company.id:
        return _err("task not found", 404)
    full = has_permission("tasks.view_all")
    pm_pids = _pm_project_ids() if _role_in(("project_manager",)) else None
    if not is_visible_to(t, current_user.id, full, pm_pids):
        return _err("task not found", 404)
    fs = request.files.get("file") or request.files.get("attachment")
    if not fs or not fs.filename:
        return _err("اختر ملفًا أولًا", 400)
    from app.services.opsflow_extras import save_document, DocumentError
    from app.models import DocumentSourceType, DocumentVisibility
    try:
        doc = save_document(
            company_id=t.company_id,
            source_type=DocumentSourceType.TASK,
            source_id=t.id,
            file_storage=fs,
            visibility=DocumentVisibility.INTERNAL,
            uploaded_by_id=current_user.id)
    except DocumentError as e:
        return _err(str(e), 400)
    return jsonify({"ok": True,
                    "document": {"id": doc.id, "name": doc.name}}), 201


# ─── Offline action queue (mobile) ──────────────────────────────
# MARSOUD-MOBILE-OFFLINE-01 (Abdelhamid 2026-12-17) — batch 6
# (final): basic offline for the mobile app. The phone caches the
# last real read data locally (company+user isolated, cleared on
# logout/company switch, 24h expiry — client-side) and may queue
# ONLY low-risk, retry-safe actions while offline:
#   task_status    — change a task's status
#   task_comment   — internal comment on a task
#   whatsapp_note  — internal note on a WhatsApp conversation
# Each queued action carries a client idempotency key; the first
# delivery executes through the SAME services and permission
# checks as the online endpoints and records the result in
# mobile_offline_actions. A retry with the same key returns the
# recorded result with duplicate:true and never re-executes.
# Everything else — payments, WhatsApp sends/templates/draft
# approval, contract acceptance/delivery, manager approvals,
# agent proposal execution — is refused here with a clear 422:
# those require a live connection and their confirm:true guards,
# and are never queued.
_OFFLINE_FORBIDDEN_AR = (
    "هذا الإجراء لا يُنفَّذ دون اتصال ولا يُحفظ في الطابور. "
    "اتصل بالإنترنت أولًا ثم نفّذه من شاشته مع تأكيده.")


def _offline_existing(key):
    from app.models import MobileOfflineAction
    return MobileOfflineAction.query.filter_by(
        company_id=g.active_company.id,
        user_id=current_user.id,
        idempotency_key=key).first()


def _offline_duplicate_response(row):
    try:
        result = json.loads(row.result_json or "{}")
    except (ValueError, TypeError):
        result = {}
    return jsonify({"ok": True, "duplicate": True,
                    "action_type": row.action_type,
                    "result": result})


@bp.route("/offline/actions", methods=["POST"])
def offline_action():
    """Execute one queued low-risk offline action, idempotently."""
    from sqlalchemy.exc import IntegrityError
    from app.models import MobileOfflineAction, OFFLINE_ACTION_TYPES

    body = request.get_json(silent=True) or {}
    action_type = (body.get("type") or "").strip()
    key = (body.get("idempotency_key") or "").strip()
    if action_type not in OFFLINE_ACTION_TYPES:
        # Payments / WhatsApp sends / contract acceptance /
        # approvals / anything unlisted: never queueable.
        return _err(_OFFLINE_FORBIDDEN_AR, 422,
                    code="offline_action_forbidden")
    if not key or len(key) > 80:
        return _err("idempotency_key is required", 400)

    existing = _offline_existing(key)
    if existing is not None:
        return _offline_duplicate_response(existing)

    # ── Validate + authorize exactly like the online endpoints,
    #    before any write, so a refused action leaves no ledger
    #    row and can be corrected/retried by the user online.
    task = None
    conv = None
    if action_type in ("task_status", "task_comment"):
        try:
            task_id = int(body.get("task_id"))
        except (TypeError, ValueError):
            return _err("task_id is required", 400)
        task = db.session.get(Task, task_id)
        if not task or task.company_id != g.active_company.id:
            return _err("task not found", 404)
        full = has_permission("tasks.view_all")
        pm_pids = (_pm_project_ids()
                   if _role_in(("project_manager",)) else None)
        if not is_visible_to(task, current_user.id, full, pm_pids):
            return _err("task not found", 404)
        if action_type == "task_status":
            if (not has_permission("tasks.manage")
                    and current_user.id
                    not in assignee_ids_for(task)):
                return _err(
                    "not permitted to change this task's status",
                    403)
            new_status = (body.get("status") or "").strip()
            if new_status not in {s.value for s in TaskStatus}:
                return _err(f"unknown status: {new_status}", 400)
        else:
            if not (body.get("content") or "").strip():
                return _err("content is required", 400)
        target_type, target_id = "task", task.id
    else:  # whatsapp_note
        denied = _whatsapp_access_or_error(write=True)
        if denied:
            return denied
        try:
            conv_id = int(body.get("conversation_id"))
        except (TypeError, ValueError):
            return _err("conversation_id is required", 400)
        conv = _wa_conv_or_none(conv_id)
        if conv is None:
            return _err("conversation not found", 404)
        if not (body.get("body") or "").strip():
            return _err("اكتب الملاحظة أولًا.", 400)
        target_type, target_id = "whatsapp_conversation", conv.id

    # ── Ledger row first (flush): the unique constraint is the
    #    race guard. The execution services commit the session,
    #    which commits this row with the action itself; a failed
    #    execution rolls both back so a later retry may succeed.
    row = MobileOfflineAction(
        company_id=g.active_company.id, user_id=current_user.id,
        idempotency_key=key, action_type=action_type,
        target_type=target_type, target_id=target_id)
    db.session.add(row)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        existing = _offline_existing(key)
        if existing is not None:
            return _offline_duplicate_response(existing)
        return _err("offline action conflict", 409)

    try:
        if action_type == "task_status":
            set_task_status(task, (body.get("status") or "").strip(),
                            by_user_id=current_user.id)
            result = {"task": _task_full(task)}
        elif action_type == "task_comment":
            c = add_comment(
                task, (body.get("content") or "").strip(),
                user_id=current_user.id)
            result = {"comment": {
                "id": c.id, "user": _user_brief(c.user),
                "content": c.content,
                "created_at": _iso(c.created_at)}}
        else:
            from app.models import WhatsAppInternalNote
            note = WhatsAppInternalNote(
                company_id=g.active_company.id,
                conversation_id=conv.id,
                body=(body.get("body") or "").strip()[:4000],
                author_id=current_user.id)
            db.session.add(note)
            db.session.commit()
            result = {"note": {
                "id": note.id, "body": note.body,
                "author": _user_brief(current_user),
                "created_at": _iso(note.created_at)}}
    except (CRMError, TaskError) as exc:
        db.session.rollback()
        return _err(str(exc), 400)

    row.result_json = json.dumps(result, ensure_ascii=False)
    db.session.commit()
    return jsonify({"ok": True, "duplicate": False,
                    "action_type": action_type,
                    "result": result}), 201


@bp.route("/documents/<int:doc_id>/download", methods=["GET"])
def document_download(doc_id):
    doc = db.session.get(Document, doc_id)
    # 404 on any mismatch — never leak existence.
    if not doc or doc.company_id != g.active_company.id:
        return _err("document not found", 404)
    # Confirm parent visibility.
    if doc.source_type == "TASK":
        t = db.session.get(Task, doc.source_id)
        if not t or t.company_id != g.active_company.id:
            return _err("document not found", 404)
        full = has_permission("tasks.view_all")
        pm_pids = _pm_project_ids() if _role_in(("project_manager",)) else None
        if not is_visible_to(t, current_user.id, full, pm_pids):
            return _err("document not found", 404)
    elif doc.source_type == "PROJECT":
        p = db.session.get(Project, doc.source_id)
        if not p or p.company_id != g.active_company.id:
            return _err("document not found", 404)
        if not has_permission("projects.view"):
            return _err("document not found", 404)
    elif doc.source_type == "LEAD":
        from app.models import Lead
        L = db.session.get(Lead, doc.source_id)
        if not L or L.company_id != g.active_company.id:
            return _err("document not found", 404)
        if not has_permission("leads.view"):
            return _err("document not found", 404)
    else:
        return _err("document not found", 404)

    # `file_path` is stored like "/static/docs/<cid>/task/<file>". Resolve
    # to a real disk path under app.root_path. Reject any path-traversal
    # attempt that escapes the static dir.
    rel = (doc.file_path or "").lstrip("/")
    if not rel.startswith("static/"):
        return _err("document not found", 404)
    disk = (Path(current_app.root_path) / rel).resolve()
    static_root = (Path(current_app.root_path) / "static").resolve()
    try:
        disk.relative_to(static_root)
    except ValueError:
        return _err("document not found", 404)
    if not disk.exists():
        return _err("document not found", 404)
    return send_file(
        str(disk), mimetype=doc.mimetype or "application/octet-stream",
        as_attachment=True, download_name=doc.name or disk.name,
    )
