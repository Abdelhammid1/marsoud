"""MARSOUD-AGENT-API-01 (Abdelhamid 2026-12-17) — company AI-agent API.

Improves the existing API instead of a parallel system: same bearer
tokens table, but agent keys are company-pinned with limited scopes,
role-permission checked, rate-limited, audit-logged, and external /
financial actions require explicit confirmation (same guard as the
manual UI). Company always comes from the key — a company_id in the
request is ignored/refused, so tenant isolation cannot be talked past.
"""
from functools import wraps

from flask import (Blueprint, jsonify, request, g, render_template,
                   redirect, url_for, flash, session)
from flask_login import login_required, current_user

from app import db
from app.models import (
    ApiToken, AgentApiAuditLog, Contract, ContractSprint,
    ContractPayment, Task, Project, Customer, Invoice,
)
from app.services import contracts as svc
from app.services.agent_api import (
    SCOPES, AgentApiError, create_agent_key, rotate_agent_key,
    verify_agent_token, require_scope, audit,
)
from app.services.permissions import require_permission

bp = Blueprint("agent_api", __name__)
keys_bp = Blueprint("agent_keys", __name__)


def _err(message, status=400):
    r = jsonify({"error": message})
    r.status_code = status
    return r


@bp.before_request
def _auth():
    auth = request.headers.get("Authorization", "")
    raw = auth[7:].strip() if auth.startswith("Bearer ") else None
    try:
        tok = verify_agent_token(raw)
    except AgentApiError as e:
        return _err(str(e), e.status)
    # Tenant pinning: refuse a mismatched company_id outright.
    cid_arg = request.args.get("company_id", type=int)
    if cid_arg and cid_arg != tok.company_id:
        audit(tok, request.method, request.path, "tenant_mismatch",
              None, 403, ip=request.remote_addr,
              detail=f"requested company {cid_arg}")
        return _err("المفتاح مربوط بشركة واحدة فقط", 403)
    g.agent_token = tok
    g.active_company = tok.company
    g._login_user = tok.user
    return None


def scoped(scope, action):
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            tok = g.agent_token
            try:
                require_scope(tok, scope)
            except AgentApiError as e:
                audit(tok, request.method, request.path, action, scope,
                      e.status, ip=request.remote_addr, detail=str(e))
                return _err(str(e), e.status)
            try:
                resp = fn(*args, **kwargs)
            except svc.ContractError as e:
                db.session.rollback()
                audit(tok, request.method, request.path, action, scope,
                      422, ip=request.remote_addr, detail=str(e))
                return _err(str(e), 422)
            status = resp.status_code if hasattr(resp, "status_code") else 200
            audit(tok, request.method, request.path, action, scope,
                  status, ip=request.remote_addr)
            return resp
        return wrapper
    return deco


def _contract_json(c):
    resp = svc.responsibility(c)
    pct, done, total = svc.contract_progress(c)
    return {
        "id": c.id, "title": c.title,
        "contract_number": c.contract_number,
        "customer": c.customer.name if c.customer else None,
        "status": c.status.value, "status_ar": c.status.label_ar,
        "value": str(c.adjusted_value or 0), "currency": c.currency,
        "start_date": str(c.start_date),
        "progress_pct": pct, "tasks_done": done, "tasks_total": total,
        "responsibility": resp["label"],
        "delay": svc.delay_analysis(c)["totals"],
        "sprints": [{
            "id": s.id, "seq": s.seq, "title": svc.sprint_name(s),
            "status": s.status.value, "status_ar": s.status.label_ar,
            "baseline_start": str(s.baseline_start or ""),
            "baseline_end": str(s.baseline_end or ""),
            "forecast_start": str(s.forecast_start or ""),
            "forecast_end": str(s.forecast_end or ""),
            "accepted_at": (s.accepted_at.isoformat()
                            if s.accepted_at else None),
        } for s in c.sprints],
        "payments": [{
            "id": p.id, "title": p.title, "amount": str(p.amount or 0),
            "trigger": p.trigger, "status": p.status.value,
            "status_ar": p.status.label_ar,
            "expected_date": str(svc.expected_payment_date(c, p) or ""),
            "invoice": p.invoice.number if p.invoice else None,
            "sprint_seqs": [x.seq for x in svc.payment_sprints(p)],
        } for p in c.payments],
    }


def _own_contract(contract_id):
    return Contract.query.filter_by(
        id=contract_id, company_id=g.agent_token.company_id).filter(
        Contract.deleted_at.is_(None)).first()


@bp.route("/me")
@scoped("contracts:read", "me")
def me():
    tok = g.agent_token
    return jsonify({"company_id": tok.company_id,
                    "company": tok.company.name,
                    "user": tok.user.email,
                    "scopes": sorted(tok.scope_set)})


@bp.route("/contracts")
@scoped("contracts:read", "contracts.list")
def contracts_list():
    rows = Contract.query.filter_by(
        company_id=g.agent_token.company_id).filter(
        Contract.deleted_at.is_(None)).order_by(
        Contract.created_at.desc()).limit(100).all()
    return jsonify({"count": len(rows),
                    "contracts": [_contract_json(c) for c in rows]})


@bp.route("/contracts/dashboard")
@scoped("contracts:read", "contracts.dashboard")
def contracts_dashboard():
    board = svc.contract_dashboard(
        company_id=g.agent_token.company_id)
    return jsonify({
        "stats": board["stats"],
        "upcoming": [{"contract_id": u["contract"].id,
                      "payment_id": u["payment"].id,
                      "title": u["payment"].title,
                      "date": str(u["date"]),
                      "amount": str(u["amount"]),
                      "currency": u["currency"]}
                     for u in board["upcoming"]],
        "contracts": [{"id": r["contract"].id,
                       "title": r["contract"].title,
                       "responsibility": r["responsibility"]["label"],
                       "overdue_items": r["overdue_items"],
                       "delay": r["delay"]} for r in board["rows"]]})


@bp.route("/contracts/<int:contract_id>")
@scoped("contracts:read", "contracts.get")
def contract_get(contract_id):
    c = _own_contract(contract_id)
    if c is None:
        return _err("contract not found", 404)
    return jsonify({"contract": _contract_json(c)})


@bp.route("/tasks")
@scoped("tasks:read", "tasks.list")
def tasks_list():
    q = Task.query.filter_by(company_id=g.agent_token.company_id).filter(
        Task.archived_at.is_(None))
    status = (request.args.get("status") or "").strip()
    if status:
        q = q.filter(Task.status == status)
    rows = q.order_by(Task.deadline.asc().nullslast()).limit(200).all()
    return jsonify({"count": len(rows), "tasks": [{
        "id": t.id, "title": t.title,
        "status": t.status.value if t.status else None,
        "project_id": t.project_id, "assigned_to_id": t.assigned_to_id,
        "start_date": str(t.start_date or ""),
        "deadline": str(t.deadline or ""),
        "task_type": getattr(t, "task_type", None)} for t in rows]})


@bp.route("/projects")
@scoped("projects:read", "projects.list")
def projects_list():
    rows = Project.query.filter_by(
        company_id=g.agent_token.company_id).filter(
        Project.deleted_at.is_(None)).limit(100).all()
    return jsonify({"count": len(rows), "projects": [{
        "id": p.id, "name": p.name,
        "status": p.status.value if p.status else None,
        "customer_id": p.customer_id,
        "progress_pct": getattr(p, "progress_pct", None)}
        for p in rows]})


@bp.route("/customers")
@scoped("customers:read", "customers.list")
def customers_list():
    rows = Customer.query.filter_by(
        company_id=g.agent_token.company_id).limit(200).all()
    return jsonify({"count": len(rows), "customers": [{
        "id": cu.id, "name": cu.name, "email": cu.email,
        "phone": getattr(cu, "phone", None)} for cu in rows]})


@bp.route("/invoices")
@scoped("invoices:read", "invoices.list")
def invoices_list():
    rows = Invoice.query.filter_by(
        company_id=g.agent_token.company_id).order_by(
        Invoice.issue_date.desc()).limit(100).all()
    return jsonify({"count": len(rows), "invoices": [{
        "id": i.id, "number": i.number,
        "status": i.status.value if i.status else None,
        "total": str(i.total or 0), "currency": i.currency,
        "issue_date": str(i.issue_date or ""),
        "due_date": str(i.due_date or ""),
        "customer_id": i.customer_id} for i in rows]})


def _confirm_body():
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        raise svc.ContractError(
            "إجراء خارجي/مالي عبر الوكيل يحتاج تأكيدًا صريحًا "
            "{\"confirm\": true} بعد عرض أثره على المستخدم")
    return body


@bp.route("/contracts/<int:contract_id>/sprints/<int:sprint_id>/start",
          methods=["POST"])
@scoped("contracts:write", "contracts.sprint_start")
def sprint_start(contract_id, sprint_id):
    _confirm_body()
    c = _own_contract(contract_id)
    s = ContractSprint.query.filter_by(
        id=sprint_id, contract_id=contract_id,
        company_id=g.agent_token.company_id).first() if c else None
    if c is None or s is None:
        return _err("not found", 404)
    svc.start_sprint(c, s)
    db.session.commit()
    return jsonify({"ok": True, "contract": _contract_json(c)})


@bp.route("/contracts/<int:contract_id>/sprints/<int:sprint_id>/deliver",
          methods=["POST"])
@scoped("contracts:write", "contracts.sprint_deliver")
def sprint_deliver(contract_id, sprint_id):
    body = _confirm_body()
    c = _own_contract(contract_id)
    s = ContractSprint.query.filter_by(
        id=sprint_id, contract_id=contract_id,
        company_id=g.agent_token.company_id).first() if c else None
    if c is None or s is None:
        return _err("not found", 404)
    force = bool(body.get("force"))
    if force and not (body.get("reason") or "").strip():
        raise svc.ContractError(
            "تجاوز بوابة التسليم يحتاج سببًا موثقًا")
    svc.deliver_sprint(c, s, force=force)
    if force:
        svc.log_event(c, "delivery_forced",
                      f"سُلّم «{s.title}» عبر الوكيل بتجاوز موثق: "
                      f"{body['reason']}", sprint=s)
    db.session.commit()
    return jsonify({"ok": True, "contract": _contract_json(c)})


@bp.route("/contracts/<int:contract_id>/payments/<int:payment_id>/due",
          methods=["POST"])
@scoped("contracts:write", "contracts.payment_due")
def payment_due(contract_id, payment_id):
    body = _confirm_body()
    c = _own_contract(contract_id)
    p = ContractPayment.query.filter_by(
        id=payment_id, contract_id=contract_id,
        company_id=g.agent_token.company_id).first() if c else None
    if c is None or p is None:
        return _err("not found", 404)
    # Same manual guard as the UI: confirm + reason before trigger.
    svc.manual_payment_status(
        c, p, svc.PaymentStatus.DUE, confirm=True,
        reason=(body.get("reason") or "").strip())
    db.session.commit()
    return jsonify({"ok": True, "contract": _contract_json(c)})


@bp.route("/openapi.json")
@scoped("contracts:read", "openapi")
def openapi():
    paths = {}
    for rule in sorted(bp.url_map.iter_rules() if hasattr(bp, "url_map")
                       else []):
        pass
    spec_paths = {
        "/api/v1/agent/me": {"get": {"summary": "هوية المفتاح والشركة",
                                     "x-scope": "contracts:read"}},
        "/api/v1/agent/contracts": {
            "get": {"summary": "عقود الشركة", "x-scope": "contracts:read"}},
        "/api/v1/agent/contracts/dashboard": {
            "get": {"summary": "لوحة العقود", "x-scope": "contracts:read"}},
        "/api/v1/agent/contracts/{id}": {
            "get": {"summary": "عقد واحد", "x-scope": "contracts:read"}},
        "/api/v1/agent/tasks": {
            "get": {"summary": "مهام الشركة", "x-scope": "tasks:read"}},
        "/api/v1/agent/projects": {
            "get": {"summary": "مشاريع الشركة",
                    "x-scope": "projects:read"}},
        "/api/v1/agent/customers": {
            "get": {"summary": "عملاء الشركة",
                    "x-scope": "customers:read"}},
        "/api/v1/agent/invoices": {
            "get": {"summary": "فواتير الشركة",
                    "x-scope": "invoices:read"}},
        "/api/v1/agent/contracts/{id}/sprints/{sid}/start": {
            "post": {"summary": "بدء سبرنت (confirm:true)",
                     "x-scope": "contracts:write"}},
        "/api/v1/agent/contracts/{id}/sprints/{sid}/deliver": {
            "post": {"summary": "تسليم سبرنت (confirm:true)",
                     "x-scope": "contracts:write"}},
        "/api/v1/agent/contracts/{id}/payments/{pid}/due": {
            "post": {"summary": "استحقاق دفعة يدويًا بحارس "
                                "(confirm:true + reason عند التجاوز)",
                     "x-scope": "contracts:write"}},
    }
    return jsonify({
        "openapi": "3.0.0",
        "info": {"title": "Marsoud Company Agent API", "version": "1.0",
                 "description": "مفتاح مربوط بشركة واحدة ونطاقات محدودة؛ "
                                "الشركة من المفتاح لا من الطلب؛ "
                                "الإجراءات الخارجية/المالية تحتاج "
                                "confirm:true وسببًا عند تجاوز المحفز."},
        "servers": [{"url": "/"}],
        "components": {"securitySchemes": {"bearer": {
            "type": "http", "scheme": "bearer"}}},
        "security": [{"bearer": []}],
        "paths": spec_paths,
        "x-scopes": {k: v[0] for k, v in SCOPES.items()}})


# ─── Keys management page (company) ───────────────────────────────────
@keys_bp.route("/")
@login_required
@require_permission("agent_api.manage")
def keys_page():
    company = g.active_company
    tokens = ApiToken.query.filter_by(company_id=company.id).order_by(
        ApiToken.revoked_at.is_(None).desc(),
        ApiToken.created_at.desc()).all()
    logs = AgentApiAuditLog.query.filter_by(
        company_id=company.id).order_by(
        AgentApiAuditLog.created_at.desc()).limit(50).all()
    raw = session.pop("agent_raw_token", None)
    raw_name = session.pop("agent_raw_token_name", None)
    return render_template(
        "contracts/agent_keys.html", tokens=tokens, logs=logs,
        scopes=SCOPES, raw_token=raw, raw_token_name=raw_name,
        agent_enabled=bool(getattr(company, "agent_api_enabled", True)))


@keys_bp.route("/new", methods=["POST"])
@login_required
@require_permission("agent_api.manage")
def keys_create():
    try:
        raw, tok = create_agent_key(
            current_user, g.active_company,
            request.form.get("name") or "",
            request.form.getlist("scopes"),
            expires_days=request.form.get("expires_days", type=int),
            rate_limit_per_minute=request.form.get(
                "rate_limit", type=int) or 60)
    except AgentApiError as e:
        flash(str(e), "danger")
        return redirect(url_for("agent_keys.keys_page"))
    session["agent_raw_token"] = raw
    session["agent_raw_token_name"] = tok.name
    flash("أُنشئ مفتاح الوكيل — انسخه الآن، لن يُعرض مرة أخرى.",
          "success")
    return redirect(url_for("agent_keys.keys_page"))


def _own_token(token_id):
    return ApiToken.query.filter_by(
        id=token_id, company_id=g.active_company.id).first()


@keys_bp.route("/<hid:token_id>/revoke", methods=["POST"])
@login_required
@require_permission("agent_api.manage")
def keys_revoke(token_id):
    tok = _own_token(token_id)
    if tok is None:
        flash("المفتاح غير موجود", "danger")
        return redirect(url_for("agent_keys.keys_page"))
    if request.form.get("confirm_guard") != "1":
        flash("إلغاء مفتاح وكيل يحتاج تأكيدًا صريحًا.", "danger")
        return redirect(url_for("agent_keys.keys_page"))
    from datetime import datetime
    tok.revoked_at = datetime.utcnow()
    db.session.commit()
    flash(f"أُلغي مفتاح «{tok.name}» فورًا.", "success")
    return redirect(url_for("agent_keys.keys_page"))


@keys_bp.route("/<hid:token_id>/rotate", methods=["POST"])
@login_required
@require_permission("agent_api.manage")
def keys_rotate(token_id):
    tok = _own_token(token_id)
    if tok is None or tok.revoked_at is not None:
        flash("المفتاح غير موجود أو ملغي", "danger")
        return redirect(url_for("agent_keys.keys_page"))
    if request.form.get("confirm_guard") != "1":
        flash("تدوير مفتاح وكيل يحتاج تأكيدًا صريحًا.", "danger")
        return redirect(url_for("agent_keys.keys_page"))
    raw, new_tok = rotate_agent_key(tok)
    session["agent_raw_token"] = raw
    session["agent_raw_token_name"] = new_tok.name
    flash("دُوّر المفتاح: القديم أُلغي والجديد يُعرض مرة واحدة.",
          "success")
    return redirect(url_for("agent_keys.keys_page"))
