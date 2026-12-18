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



def _iso_utc(dt):
    from app.services.time import iso_utc
    return iso_utc(dt)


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
    if not cid_arg and request.method in ("POST", "PATCH", "PUT"):
        body = request.get_json(silent=True) or {}
        try:
            cid_arg = int(body.get("company_id") or 0) or None
        except (TypeError, ValueError):
            cid_arg = None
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
            except (svc.ContractError, ValueError, KeyError) as e:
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
            "accepted_at": _iso_utc(s.accepted_at),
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
        "upcoming_totals": {k: str(v) for k, v in
                            board["upcoming_totals"].items()},
        "contracts": [{"id": r["contract"].id,
                       "title": r["contract"].title,
                       "responsibility": r["responsibility"]["label"],
                       "overdue_items": r["overdue_items"],
                       "progress_pct": r["pct"],
                       "tasks_done": r["done"], "tasks_total": r["total"],
                       "next_action": r["next_action"]["label"],
                       "next_payment": (
                           {"id": r["next_payment"].id,
                            "title": r["next_payment"].title,
                            "amount": str(r["next_payment"].amount or 0),
                            "status": r["next_payment"].status.value}
                           if r["next_payment"] else None),
                       "delay": r["delay"]} for r in board["rows"]]})


@bp.route("/contracts/<int:contract_id>")
@scoped("contracts:read", "contracts.get")
def contract_get(contract_id):
    c = _own_contract(contract_id)
    if c is None:
        return _err("contract not found", 404)
    return jsonify({"contract": _contract_json(c)})


def _task_visibility():
    from app.services.permissions import get_user_role, has_permission
    tok = g.agent_token
    role = get_user_role(tok.user_id, tok.company_id)
    full = role in ("owner", "admin") or has_permission(
        "tasks.view_all", user=tok.user, company=tok.company)
    pm_ids = [p.id for p in Project.query.filter_by(
        company_id=tok.company_id, manager_id=tok.user_id).all()]
    return full, pm_ids

@bp.route("/tasks")
@scoped("tasks:read", "tasks.list")
def tasks_list():
    from app.services.tasks_extras import visible_tasks_query
    full, pm_ids = _task_visibility()
    q = visible_tasks_query(g.agent_token.company_id,
                            g.agent_token.user_id, full, pm_ids).filter(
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



# ─── MARSOUD-AGENT-API-02: expanded actions ─────────────────────────
def _own_sprint(c, sprint_id):
    if c is None:
        return None
    return ContractSprint.query.filter_by(
        id=sprint_id, contract_id=c.id,
        company_id=g.agent_token.company_id).first()


def _delay_json(c):
    d = svc.delay_analysis(c)
    return {"contract_id": c.id, "title": c.title,
            "totals": d["totals"], "causes_ar": d["causes_ar"],
            "sprints": [{"seq": r["sprint"].seq,
                         "title": svc.sprint_name(r["sprint"]),
                         "us": r["us"], "client": r["client"],
                         "change_request": r["change_request"],
                         "rework": r["rework"], "total": r["total"]}
                        for r in d["rows"]]}


@bp.route("/contracts/<int:contract_id>/delay-analysis")
@scoped("contracts:read", "contracts.delay_analysis")
def contract_delay(contract_id):
    c = _own_contract(contract_id)
    if c is None:
        return _err("contract not found", 404)
    return jsonify(_delay_json(c))


@bp.route("/contracts/delay-analysis")
@scoped("contracts:read", "contracts.delay_analysis_all")
def contracts_delay_all():
    rows = Contract.query.filter_by(
        company_id=g.agent_token.company_id).filter(
        Contract.deleted_at.is_(None)).limit(100).all()
    return jsonify({"contracts": [_delay_json(c) for c in rows]})


@bp.route("/contracts/templates")
@scoped("contracts:read", "contracts.templates")
def contract_templates_list():
    from app.models import ContractTemplate
    rows = ContractTemplate.query.filter_by(
        company_id=g.agent_token.company_id, is_active=True).filter(
        ContractTemplate.deleted_at.is_(None)).limit(100).all()
    return jsonify({"count": len(rows), "templates": [{
        "id": t.id, "name": t.name, "description": t.description,
        "sprints": len((t.payload or {}).get("sprints", [])),
        "payments": len((t.payload or {}).get("payments", [])),
    } for t in rows]})


@bp.route("/contracts/templates/<int:template_id>/create-contract",
          methods=["POST"])
@scoped("contracts:create", "contracts.create_from_template")
def contract_create_from_template(template_id):
    body = _confirm_body()
    from app.models import ContractTemplate
    from app.services.currency import currency_choices
    tpl = ContractTemplate.query.filter_by(
        id=template_id, company_id=g.agent_token.company_id).filter(
        ContractTemplate.deleted_at.is_(None)).first()
    if tpl is None:
        return _err("template not found", 404)
    customer = Customer.query.filter_by(
        id=body.get("customer_id"),
        company_id=g.agent_token.company_id).first()
    if customer is None:
        raise svc.ContractError("العميل غير موجود في شركة المفتاح")
    title = (body.get("title") or "").strip()
    if not title:
        raise svc.ContractError("عنوان العقد مطلوب")
    from decimal import Decimal, InvalidOperation
    try:
        value = Decimal(str(body.get("value") or 0))
    except InvalidOperation:
        raise svc.ContractError("قيمة العقد غير صحيحة")
    if value < 0:
        raise svc.ContractError("قيمة العقد لا تكون سالبة")
    valid = {code for code, _name in currency_choices()}
    currency = (body.get("currency") or "").strip().upper()
    if currency not in valid:
        raise svc.ContractError("عملة غير مدعومة")
    from datetime import date as _date
    try:
        start = _date.fromisoformat(str(body.get("start_date") or ""))
    except ValueError:
        raise svc.ContractError("تاريخ البدء مطلوب بصيغة YYYY-MM-DD")
    c = svc.create_contract_from_template(
        tpl, customer=customer, title=title, value=value,
        currency=currency, start_date=start,
        actor_id=g.agent_token.user_id)
    db.session.commit()
    resp = jsonify({"ok": True, "contract": _contract_json(c)})
    resp.status_code = 201
    return resp


@bp.route("/contracts/<int:contract_id>/sprints/<int:sprint_id>/reply",
          methods=["POST"])
@scoped("contracts:write", "contracts.client_reply")
def sprint_client_reply(contract_id, sprint_id):
    body = _confirm_body()
    c = _own_contract(contract_id)
    s = _own_sprint(c, sprint_id)
    if c is None or s is None:
        return _err("not found", 404)
    reply_type = (body.get("reply_type") or "").strip()
    if reply_type not in ("accepted", "issues"):
        raise svc.ContractError(
            "reply_type يجب أن يكون accepted أو issues")
    classification = body.get("classification")
    if classification is not None and classification not in (
            "defect", "change_request", "mixed"):
        raise svc.ContractError("classification غير معروف")
    try:
        fix_days = int(body.get("fix_days") or 0)
    except (TypeError, ValueError):
        raise svc.ContractError("fix_days رقم صحيح")
    if fix_days < 0:
        raise svc.ContractError("fix_days لا يكون سالبًا")
    issues_text = (body.get("issues_text") or "").strip() or None
    if reply_type == "issues" and not issues_text:
        raise svc.ContractError("نص ملاحظات العميل مطلوب عند issues")
    replied_on = None
    if body.get("replied_on"):
        from datetime import date as _date
        try:
            replied_on = _date.fromisoformat(str(body["replied_on"]))
        except ValueError:
            raise svc.ContractError("replied_on بصيغة YYYY-MM-DD")
    svc.record_client_reply(
        c, s, reply_type, replied_on=replied_on,
        issues_text=issues_text, classification=classification,
        fix_days=fix_days)
    db.session.commit()
    return jsonify({"ok": True, "contract": _contract_json(c)})


@bp.route("/contracts/<int:contract_id>/weekly-digest", methods=["POST"])
@scoped("contracts:write", "contracts.weekly_digest")
def contract_weekly_digest(contract_id):
    _confirm_body()
    c = _own_contract(contract_id)
    if c is None:
        return _err("contract not found", 404)
    logs = svc.weekly_progress_digest(c)
    db.session.commit()
    return jsonify({
        "ok": True,
        "email_logs": [{"recipient": l.recipient, "status": l.status,
                        "event_type": l.event_type} for l in logs],
        "warning": (None if logs else
                    "لم يُرسل شيء: إشعارات العميل موقفة أو لا مستقبِلين")})




def _own_task(task_id):
    from app.services.tasks_extras import is_visible_to
    t = Task.query.filter_by(
        id=task_id, company_id=g.agent_token.company_id).filter(
        Task.archived_at.is_(None)).first()
    if t is None:
        return None
    full, pm_ids = _task_visibility()
    if not is_visible_to(t, g.agent_token.user_id, full, pm_ids):
        return None
    return t


def _task_json(t):
    return {"id": t.id, "title": t.title,
            "description": t.description,
            "status": t.status.value if t.status else None,
            "priority": t.priority.value if getattr(
                t, "priority", None) else None,
            "project_id": t.project_id,
            "milestone_id": t.milestone_id,
            "assigned_to_id": t.assigned_to_id,
            "created_by_id": t.created_by_id,
            "start_date": str(t.start_date or ""),
            "deadline": str(t.deadline or ""),
            "task_type": getattr(t, "task_type", None)}


def _parse_date_field(body, name):
    raw = body.get(name)
    if raw in (None, ""):
        return None
    from datetime import date as _date
    try:
        return _date.fromisoformat(str(raw))
    except ValueError:
        raise svc.ContractError(f"{name} بصيغة YYYY-MM-DD")


@bp.route("/tasks/<int:task_id>")
@scoped("tasks:read", "tasks.get")
def task_get(task_id):
    t = _own_task(task_id)
    if t is None:
        return _err("task not found", 404)
    return jsonify({"task": _task_json(t)})


@bp.route("/tasks", methods=["POST"])
@scoped("tasks:write", "tasks.create")
def task_create():
    body = _confirm_body()
    from app.models import Milestone, TaskPriority, TASK_TYPES
    from app.services.tasks_extras import set_assignees, log_activity
    from app.services.rich_text import sanitize_html
    tok = g.agent_token
    title = (body.get("title") or "").strip()
    if not title:
        raise svc.ContractError("عنوان المهمة مطلوب")
    project = None
    if body.get("project_id"):
        project = Project.query.filter_by(
            id=body["project_id"], company_id=tok.company_id).filter(
            Project.deleted_at.is_(None)).first()
        if project is None:
            raise svc.ContractError("المشروع غير موجود في شركة المفتاح")
    milestone = None
    if body.get("milestone_id"):
        if project is None:
            raise svc.ContractError("المرحلة تحتاج مشروعًا")
        milestone = Milestone.query.filter_by(
            id=body["milestone_id"], project_id=project.id).first()
        if milestone is None:
            raise svc.ContractError("المرحلة ليست من هذا المشروع")
    task_type = body.get("task_type") or "task"
    if task_type not in TASK_TYPES:
        raise svc.ContractError("task_type غير معروف")
    try:
        priority = TaskPriority[(body.get("priority") or "MEDIUM").upper()]
    except KeyError:
        raise svc.ContractError("priority غير معروف")
    assignees = body.get("assignee_ids") or [tok.user_id]
    if not isinstance(assignees, list) or not assignees:
        raise svc.ContractError("assignee_ids قائمة غير فارغة")
    t = Task(company_id=tok.company_id, title=title[:200],
             description=sanitize_html(body.get("description") or "")
             or None,
             project_id=project.id if project else None,
             milestone_id=milestone.id if milestone else None,
             assigned_to_id=int(assignees[0]),
             created_by_id=tok.user_id, priority=priority,
             start_date=_parse_date_field(body, "start_date"),
             deadline=_parse_date_field(body, "deadline"),
             task_type=task_type)
    db.session.add(t)
    db.session.flush()
    set_assignees(t, [int(x) for x in assignees], actor_id=tok.user_id)
    log_activity(t, "CREATED", after={"title": t.title, "via": "agent"},
                 user_id=tok.user_id)
    if project:
        project.recompute_progress()
    db.session.commit()
    resp = jsonify({"ok": True, "task": _task_json(t)})
    resp.status_code = 201
    return resp


@bp.route("/tasks/<int:task_id>", methods=["PATCH"])
@scoped("tasks:write", "tasks.update")
def task_update(task_id):
    body = _confirm_body()
    from app.services.tasks_extras import (
        apply_inline_edit, set_assignees, log_activity)
    from app.services.rich_text import sanitize_html
    tok = g.agent_token
    t = _own_task(task_id)
    if t is None:
        return _err("task not found", 404)
    if "description" in body and t.created_by_id != tok.user_id:
        raise svc.ContractError(
            "وصف المهمة يحرره منشئها فقط")
    apply_inline_edit(
        t, title=body.get("title"),
        description=(sanitize_html(body.get("description") or "")
                     if "description" in body else None),
        priority=body.get("priority"),
        deadline=body.get("deadline"), user_id=tok.user_id)
    if "start_date" in body:
        t.start_date = _parse_date_field(body, "start_date")
    if body.get("task_type"):
        from app.models import TASK_TYPES
        if body["task_type"] not in TASK_TYPES:
            raise svc.ContractError("task_type غير معروف")
        t.task_type = body["task_type"]
    if body.get("assignee_ids"):
        set_assignees(t, [int(x) for x in body["assignee_ids"]],
                      actor_id=tok.user_id)
    log_activity(t, "UPDATED", after={"via": "agent"},
                 user_id=tok.user_id)
    db.session.commit()
    return jsonify({"ok": True, "task": _task_json(t)})


@bp.route("/tasks/<int:task_id>/status", methods=["POST"])
@scoped("tasks:write", "tasks.status")
def task_status(task_id):
    body = _confirm_body()
    from app.services.tasks_extras import log_activity
    from app.services.crm import set_task_status
    t = _own_task(task_id)
    if t is None:
        return _err("task not found", 404)
    status = (body.get("status") or "").strip().upper()
    if status not in ("TODO", "IN_PROGRESS", "REVIEW", "DONE",
                      "BLOCKED"):
        raise svc.ContractError("status غير معروف")
    log_activity(t, "STATUS_CHANGED",
                 before={"status": t.status.value if t.status else None},
                 after={"status": status, "via": "agent"},
                 user_id=g.agent_token.user_id)
    set_task_status(t, status, by_user_id=g.agent_token.user_id)
    db.session.commit()
    return jsonify({"ok": True, "task": _task_json(t)})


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
        "/api/v1/agent/contracts/{id}/delay-analysis": {
            "get": {"summary": "تحليل تأخير عقد",
                    "x-scope": "contracts:read"}},
        "/api/v1/agent/contracts/delay-analysis": {
            "get": {"summary": "تحليل تأخير كل العقود",
                    "x-scope": "contracts:read"}},
        "/api/v1/agent/contracts/templates": {
            "get": {"summary": "قوالب العقود", "x-scope": "contracts:read"}},
        "/api/v1/agent/contracts/templates/{tid}/create-contract": {
            "post": {"summary": "إنشاء عقد مسودة من قالب (confirm:true)",
                     "x-scope": "contracts:create"}},
        "/api/v1/agent/contracts/{id}/sprints/{sid}/reply": {
            "post": {"summary": "تسجيل رد عميل قبول/ملاحظات (confirm:true)",
                     "x-scope": "contracts:write"}},
        "/api/v1/agent/contracts/{id}/weekly-digest": {
            "post": {"summary": "إرسال ملخص تقدم للعميل (confirm:true)",
                     "x-scope": "contracts:write"}},
        "/api/v1/agent/tasks/{id}": {
            "get": {"summary": "مهمة واحدة", "x-scope": "tasks:read"},
            "patch": {"summary": "تحديث مهمة (confirm:true)",
                      "x-scope": "tasks:write"}},
        "/api/v1/agent/tasks": {
            "get": {"summary": "مهام الشركة", "x-scope": "tasks:read"},
            "post": {"summary": "إنشاء مهمة (confirm:true)",
                     "x-scope": "tasks:write"}},
        "/api/v1/agent/tasks/{id}/status": {
            "post": {"summary": "تغيير حالة مهمة (confirm:true)",
                     "x-scope": "tasks:write"}},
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
