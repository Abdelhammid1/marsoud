"""MARSOUD-CONTRACTS-01 (Abdelhamid 2026-12-17) — contracts blueprint.
Company-scoped; every query filters by the active company."""
from datetime import datetime, date
from decimal import Decimal, InvalidOperation

from flask import (Blueprint, render_template, redirect, url_for, flash,
                   request, g, abort, jsonify, Response)
from flask_login import login_required, current_user

from app import db
from app.models import (
    Contract, ContractSprint, SprintAcceptanceItem, ContractPayment,
    ContractChangeRequest, ContractPortalToken, ContractStatus,
    SprintStatus, PaymentStatus,
    ChangeRequestStatus, Customer, Project, Task, TaskStatus,
    ContractTemplate, AcceptanceMinute,
    TaskPriority, TASK_TYPES, TASK_TYPE_LABELS_AR, User,
)
from app.models.user import user_companies
from app.services.permissions import require_permission, has_permission
from app.services import contracts as svc

bp = Blueprint("contracts", __name__)


def _cid():
    return g.active_company.id


def _contract_or_404(contract_id):
    c = Contract.query.filter_by(id=contract_id, company_id=_cid()).first()
    if c is None or c.deleted_at is not None:
        abort(404)
    return c


def _sprint_or_404(contract, sprint_id):
    s = ContractSprint.query.filter_by(
        id=sprint_id, contract_id=contract.id, company_id=_cid()).first()
    if s is None:
        abort(404)
    return s


def _parse_date(raw):
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _dec(raw, default="0"):
    try:
        return Decimal(str(raw or default))
    except InvalidOperation:
        return Decimal(default)


def _valid_currency(raw):
    from app.services.currency import CURRENCY_ORDER
    code = (raw or "").strip().upper()
    if code in CURRENCY_ORDER:
        return code
    company = g.active_company
    return (company.base_currency if company and
            company.base_currency in CURRENCY_ORDER else "SAR")


def _company_users():
    # MARSOUD-PERF-WEB-NPLUS1-01 — one join instead of get() per member.
    return (User.query.join(
                user_companies, user_companies.c.user_id == User.id)
            .filter(user_companies.c.company_id == _cid())
            .order_by(User.id).all())


@bp.route("/")
@login_required
@require_permission("contracts.view")
def index():
    """MARSOUD-CONTRACTS-SUITE-01 — aggregated contracts board."""
    q = (request.args.get("q") or "").strip()
    status = (request.args.get("status") or "").strip()
    holder = (request.args.get("holder") or "").strip()
    query = Contract.query.filter_by(company_id=_cid()).filter(
        Contract.deleted_at.is_(None))
    if q:
        query = query.filter(Contract.title.ilike(f"%{q}%"))
    contracts = query.order_by(Contract.created_at.desc()).all()
    board = svc.contract_dashboard(contracts=contracts)
    rows = board["rows"]
    if status:
        rows = [r for r in rows
                if r["contract"].status.value == status]
    if holder == "overdue":
        rows = [r for r in rows if r["overdue_items"]]
    elif holder in ("client", "us"):
        rows = [r for r in rows
                if r["responsibility"]["holder"] == holder]
    return render_template(
        "contracts/index.html", rows=rows, board=board, q=q,
        status=status, holder=holder, money_ar=svc.money_ar,
        date_ar=svc.date_ar,
        templates_count=ContractTemplate.query.filter_by(
            company_id=_cid(), is_active=True)
        .filter(ContractTemplate.deleted_at.is_(None)).count(),
        digest_company=g.active_company,
        digest_roles=svc.digest_roles(g.active_company))


@bp.route("/new", methods=["GET", "POST"])
@login_required
@require_permission("contracts.create")
def new():
    customers = Customer.query.filter_by(company_id=_cid()).order_by(
        Customer.name).all()
    projects = Project.query.filter_by(company_id=_cid()).filter(
        Project.deleted_at.is_(None)).order_by(Project.name).all()
    if request.method == "POST":
        customer = Customer.query.filter_by(
            id=request.form.get("customer_id", type=int),
            company_id=_cid()).first()
        start = _parse_date(request.form.get("start_date"))
        title = (request.form.get("title") or "").strip()
        if not customer or not title or not start:
            flash("العميل والعنوان وتاريخ البدء مطلوبة.", "danger")
            return render_template("contracts/form.html",
                                   customers=customers, projects=projects)
        project_id = request.form.get("project_id", type=int) or None
        if project_id and not Project.query.filter_by(
                id=project_id, company_id=_cid()).first():
            abort(404)
        c = Contract(
            company_id=_cid(), customer_id=customer.id, project_id=project_id,
            title=title, contract_number=(request.form.get("contract_number")
                                          or None),
            value=_dec(request.form.get("value")),
            currency=_valid_currency(request.form.get("currency")),
            start_date=start,
            review_days=request.form.get("review_days", type=int) or 5,
            rereview_days=request.form.get("rereview_days", type=int) or 3,
            notify_client=bool(request.form.get("notify_client")),
            notify_emails=(request.form.get("notify_emails") or None),
            notes=(request.form.get("notes") or None),
            document_url=(request.form.get("document_url") or None),
            created_by_id=current_user.id)
        db.session.add(c)
        db.session.flush()
        svc.ensure_project(c, current_user.id)
        svc.log_event(c, "contract_created", f"أُنشئ عقد «{c.title}».")
        db.session.commit()
        if c.notify_client and not customer.email and not c.notify_emails:
            flash("تنبيه: لا يوجد إيميل للعميل، لن تصله إشعارات العقد.",
                  "warning")
        return redirect(url_for("contracts.detail", contract_id=c.id))
    return render_template("contracts/form.html", customers=customers,
                           projects=projects)


def _detail_context(c, new_portal_url=None):
    progress = {s.id: svc.sprint_progress(s) for s in c.sprints}
    tasks = {}
    for s in c.sprints:
        if s.milestone_id:
            tasks[s.id] = (Task.query.filter_by(
                company_id=_cid(), milestone_id=s.milestone_id)
                .filter(Task.archived_at.is_(None))
                .order_by(Task.created_at).all())
    pct, done, total = svc.contract_progress(c)
    from app.services.currency import currency_choices
    return dict(
        contract=c, ball=svc.responsibility(c), progress=progress,
        tasks=tasks, users=_company_users(), task_types=TASK_TYPES,
        task_type_labels=TASK_TYPE_LABELS_AR,
        task_statuses=list(TaskStatus),
        next_payment=svc.next_due_payment(c), overall_pct=pct,
        overall_done=done, overall_total=total,
        timeline=svc.timeline_rows(c), next_action=svc.next_action(c),
        payment_sprints={p.id: svc.payment_sprints(p) for p in c.payments},
        payment_origin={p.id: svc.payment_origin(c, p) for p in c.payments},
        payment_trigger={p.id: svc.payment_trigger_met(c, p)
                         for p in c.payments},
        payment_auto_label=svc.payment_auto_label,
        portal_tokens=ContractPortalToken.query.filter_by(
            contract_id=c.id, company_id=_cid())
        .order_by(ContractPortalToken.created_at.desc()).all(),
        new_portal_url=new_portal_url,
        currency_choices=currency_choices(),
        sprint_name=svc.sprint_name, money_ar=svc.money_ar,
        event_label_ar=svc.event_label_ar,
        email_status_ar=svc.EMAIL_STATUS_AR,
        delay=svc.delay_analysis(c),
        minutes=AcceptanceMinute.query.filter_by(
            contract_id=c.id, company_id=_cid())
        .order_by(AcceptanceMinute.accepted_at.desc()).all(),
        email_test_mode=bool(getattr(g.active_company,
                                     "contract_email_test_mode", False)))


@bp.route("/<hid:contract_id>")
@login_required
@require_permission("contracts.view")
def detail(contract_id):
    c = _contract_or_404(contract_id)
    for p in c.payments:
        if p.invoice_id:
            svc.sync_payment_invoice_status(c, p)
    db.session.commit()
    return render_template(
        "contracts/detail.html",
        **_detail_context(c, request.args.get("portal_url")))


def _wants_ajax():
    return (request.headers.get("X-Requested-With") == "XMLHttpRequest"
            or "application/json" in (request.headers.get("Accept") or ""))


def _guard(reason_required=False, what="هذا الإجراء"):
    """MARSOUD-CONTRACTS-GUARD-01 — server-side manual-action guard:
    external/financial actions need explicit confirmation (and a
    documented reason when overriding the natural trigger)."""
    if request.form.get("confirm_guard") != "1":
        raise svc.ContractError(
            f"{what} إجراء يدوي له أثر خارجي/مالي ويحتاج تأكيدًا صريحًا")
    reason = (request.form.get("guard_reason") or "").strip()
    if reason_required and not reason:
        raise svc.ContractError(f"{what} يحتاج سببًا موثقًا")
    return reason


def _action(contract_id, fn, success, extra=None):
    """MARSOUD-CONTRACTS-UX-02 — AJAX actions return the re-rendered
    detail body fragment; the page swaps it in place (no reload,
    tab/scroll/open sprints preserved client-side)."""
    c = _contract_or_404(contract_id)
    try:
        fn(c)
        db.session.commit()
    except svc.ContractError as e:
        db.session.rollback()
        if _wants_ajax():
            return jsonify(ok=False, message=str(e)), 422
        flash(str(e), "danger")
        return redirect(url_for("contracts.detail", contract_id=c.id))
    if _wants_ajax():
        payload = {"ok": True, "message": success,
                   "html": render_template(
                       "contracts/_detail_body.html",
                       **_detail_context(c))}
        if extra:
            payload.update(extra(c) if callable(extra) else extra)
        return jsonify(payload)
    flash(success, "success")
    return redirect(url_for("contracts.detail", contract_id=c.id))


@bp.route("/<hid:contract_id>/activate", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def activate(contract_id):
    def fn(c):
        _guard(what="تفعيل العقد")
        svc.activate_contract(c, current_user.id)
    return _action(contract_id, fn,
                   "تم تفعيل العقد وحساب الجدول الأساسي.")


@bp.route("/<hid:contract_id>/pause", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def pause(contract_id):
    def fn(c):
        _guard(what="إيقاف العقد")
        c.status = ContractStatus.PAUSED
        svc.log_event(c, "contract_paused", "أُوقف العقد مؤقتًا.")
    return _action(contract_id, fn, "تم إيقاف العقد مؤقتًا.")


@bp.route("/<hid:contract_id>/delete", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def delete(contract_id):
    def fn(c):
        _guard(reason_required=True, what="حذف العقد")
        c.deleted_at = datetime.utcnow()
        c.deleted_by_id = current_user.id
        c.deletion_reason = (request.form.get("guard_reason")
                             or request.form.get("reason") or None)
        svc.log_event(c, "contract_deleted", "حُذف العقد حذفًا ناعمًا.")
    c = _contract_or_404(contract_id)
    try:
        fn(c)
    except svc.ContractError as e:
        db.session.rollback()
        flash(str(e), "danger")
        return redirect(url_for("contracts.detail", contract_id=c.id))
    db.session.commit()
    flash("تم حذف العقد.", "success")
    return redirect(url_for("contracts.index"))


@bp.route("/<hid:contract_id>/sprints/new", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_new(contract_id):
    def fn(c):
        seq = max([s.seq for s in c.sprints], default=0) + 1
        s = ContractSprint(
            company_id=_cid(), contract_id=c.id, seq=seq,
            title=(request.form.get("title") or f"سبرنت {seq}").strip(),
            goal=(request.form.get("goal") or None),
            duration_days=request.form.get("duration_days", type=int) or 5,
            created_by_id=current_user.id)
        db.session.add(s)
        db.session.flush()
        svc.ensure_milestone(c, s)
        svc.log_event(c, "sprint_added", f"أُضيف سبرنت «{s.title}».", sprint=s)
    return _action(contract_id, fn, "تمت إضافة السبرنت.")


@bp.route("/<hid:contract_id>/sprints/<hid:sprint_id>/start", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_start(contract_id, sprint_id):
    def fn(c):
        _guard(what="بدء السبرنت")
        svc.start_sprint(c, _sprint_or_404(c, sprint_id))
    return _action(contract_id, fn, "بدأ السبرنت.")


@bp.route("/<hid:contract_id>/sprints/<hid:sprint_id>/deliver",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_deliver(contract_id, sprint_id):
    force = bool(request.form.get("force"))
    reason = (request.form.get("force_reason") or "").strip()
    def fn(c):
        _guard(what="تسليم السبرنت للعميل")
        s = _sprint_or_404(c, sprint_id)
        if force and not reason:
            raise svc.ContractError(
                "تجاوز بوابة التسليم يحتاج سببًا موثقًا")
        svc.deliver_sprint(c, s, force=force)
        if force and reason:
            svc.log_event(c, "delivery_forced",
                          f"سُلّم «{s.title}» بتجاوز بوابة التسليم: {reason}",
                          sprint=s)
    return _action(contract_id, fn, "تم تسليم السبرنت وبدأت مهلة المراجعة.")


@bp.route("/<hid:contract_id>/sprints/<hid:sprint_id>/reply", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_reply(contract_id, sprint_id):
    def fn(c):
        _guard(what="تسجيل رد العميل")
        s = _sprint_or_404(c, sprint_id)
        svc.record_client_reply(
            c, s, request.form.get("reply_type") or "issues",
            replied_on=_parse_date(request.form.get("replied_on")),
            issues_text=(request.form.get("issues_text") or None),
            classification=(request.form.get("classification") or "defect"),
            fix_days=request.form.get("fix_days", type=int) or 0)
    return _action(contract_id, fn, "تم تسجيل رد العميل.")


@bp.route("/<hid:contract_id>/sprints/<hid:sprint_id>/acceptance/new",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def acceptance_new(contract_id, sprint_id):
    def fn(c):
        s = _sprint_or_404(c, sprint_id)
        seq = max([i.seq for i in s.acceptance_items], default=0) + 1
        db.session.add(SprintAcceptanceItem(
            company_id=_cid(), sprint_id=s.id, seq=seq,
            text=(request.form.get("text") or "").strip(),
            created_by_id=current_user.id))
    return _action(contract_id, fn, "تمت إضافة بند القبول.")


@bp.route("/<hid:contract_id>/acceptance/<hid:item_id>/toggle",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def acceptance_toggle(contract_id, item_id):
    def fn(c):
        item = SprintAcceptanceItem.query.filter_by(
            id=item_id, company_id=_cid()).first()
        if item is None or item.sprint.contract_id != c.id:
            abort(404)
        item.is_met = not item.is_met
        item.met_at = datetime.utcnow() if item.is_met else None
        item.met_by_id = current_user.id if item.is_met else None
    return _action(contract_id, fn, "تم تحديث بند القبول.")


@bp.route("/<hid:contract_id>/sprints/<hid:sprint_id>/tasks/new",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_task_new(contract_id, sprint_id):
    def fn(c):
        s = _sprint_or_404(c, sprint_id)
        svc.ensure_project(c, current_user.id)
        svc.ensure_milestone(c, s)
        task_type = request.form.get("task_type") or "task"
        if task_type not in TASK_TYPES:
            task_type = "task"
        assignee = request.form.get("assigned_to_id", type=int) \
            or current_user.id
        db.session.add(Task(
            company_id=_cid(),
            title=(request.form.get("title") or "مهمة سبرنت").strip(),
            description=(request.form.get("description") or None),
            project_id=c.project_id, milestone_id=s.milestone_id,
            assigned_to_id=assignee, created_by_id=current_user.id,
            priority=TaskPriority.MEDIUM,
            start_date=(s.forecast_start or s.baseline_start),
            deadline=(s.forecast_end or s.baseline_end),
            task_type=task_type))
        svc.log_event(c, "sprint_task_added",
                      f"أُضيفت مهمة داخلية ({TASK_TYPE_LABELS_AR[task_type]}) "
                      f"لسبرنت «{s.title}».", sprint=s)
    return _action(contract_id, fn, "تمت إضافة المهمة الداخلية.")


@bp.route("/<hid:contract_id>/payments/new", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def payment_new(contract_id):
    def fn(c):
        percent = request.form.get("percent")
        amount = _dec(request.form.get("amount"))
        if percent and not amount:
            amount = (c.value * _dec(percent) / Decimal("100")).quantize(
                Decimal("0.01"))
        trigger = request.form.get("trigger") or "on_acceptance"
        payment = ContractPayment(
            company_id=_cid(), contract_id=c.id,
            sprint_id=request.form.get("sprint_id", type=int) or None,
            title=(request.form.get("title") or "دفعة").strip(),
            percent=_dec(percent) if percent else None, amount=amount,
            trigger=trigger,
            due_date=_parse_date(request.form.get("due_date")),
            created_by_id=current_user.id)
        db.session.add(payment)
        db.session.flush()
        sprint_ids = request.form.getlist("sprint_ids", type=int)
        if not sprint_ids and payment.sprint_id:
            sprint_ids = [payment.sprint_id]
        svc.link_payment_sprints(c, payment, sprint_ids)
    return _action(contract_id, fn, "تمت إضافة الدفعة.")


@bp.route("/<hid:contract_id>/payments/<hid:payment_id>/status",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def payment_status(contract_id, payment_id):
    def fn(c):
        p = _payment_or_404(c, payment_id)
        try:
            target = PaymentStatus(request.form.get("status"))
        except ValueError:
            raise svc.ContractError("حالة دفعة غير صالحة")
        svc.manual_payment_status(
            c, p, target,
            confirm=request.form.get("confirm_guard") == "1",
            reason=(request.form.get("guard_reason") or ""))
    return _action(contract_id, fn, "تم تحديث الدفعة.")


@bp.route("/<hid:contract_id>/change-requests/new", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def change_request_new(contract_id):
    def fn(c):
        db.session.add(ContractChangeRequest(
            company_id=_cid(), contract_id=c.id,
            sprint_id=request.form.get("sprint_id", type=int) or None,
            title=(request.form.get("title") or "طلب تغيير").strip(),
            description=(request.form.get("description") or None),
            days_impact=request.form.get("days_impact", type=int) or 0,
            value_impact=_dec(request.form.get("value_impact")),
            created_by_id=current_user.id))
    return _action(contract_id, fn, "تم اقتراح طلب التغيير (بلا أثر قبل الاعتماد).")


@bp.route("/<hid:contract_id>/change-requests/<hid:cr_id>/decide",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def change_request_decide(contract_id, cr_id):
    def fn(c):
        _guard(what="حسم طلب التغيير")
        cr = ContractChangeRequest.query.filter_by(
            id=cr_id, contract_id=c.id, company_id=_cid()).first()
        if cr is None:
            abort(404)
        svc.decide_change_request(
            c, cr, approve=request.form.get("decision") == "approve",
            decided_by_id=current_user.id)
    return _action(contract_id, fn, "تم حسم طلب التغيير.")


@bp.route("/<hid:contract_id>/weekly-digest", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def weekly_digest(contract_id):
    def fn(c):
        _guard(what="إرسال ملخص التقدم للعميل")
        svc.weekly_progress_digest(c)
    return _action(contract_id, fn,
                   "تم إرسال ملخص التقدم للعميل (أو تسجيله).")



# ─── MARSOUD-CONTRACTS-UX-02: acceptance/task inline CRUD ────────────
def _acceptance_or_404(contract, item_id):
    item = SprintAcceptanceItem.query.filter_by(
        id=item_id, company_id=_cid()).first()
    if item is None or item.sprint.contract_id != contract.id:
        abort(404)
    return item


@bp.route("/<hid:contract_id>/acceptance/<hid:item_id>/edit",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def acceptance_edit(contract_id, item_id):
    def fn(c):
        item = _acceptance_or_404(c, item_id)
        text = (request.form.get("text") or "").strip()
        if text:
            item.text = text
    return _action(contract_id, fn, "تم تعديل بند القبول.")


@bp.route("/<hid:contract_id>/acceptance/<hid:item_id>/delete",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def acceptance_delete(contract_id, item_id):
    def fn(c):
        db.session.delete(_acceptance_or_404(c, item_id))
    return _action(contract_id, fn, "تم حذف بند القبول.")


@bp.route("/<hid:contract_id>/acceptance/<hid:item_id>/move",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def acceptance_move(contract_id, item_id):
    def fn(c):
        item = _acceptance_or_404(c, item_id)
        items = sorted(item.sprint.acceptance_items, key=lambda i: i.seq)
        idx = items.index(item)
        step = -1 if request.form.get("dir") == "up" else 1
        j = idx + step
        if 0 <= j < len(items):
            items[idx], items[j] = items[j], items[idx]
            for n, it in enumerate(items, 1):
                it.seq = n
    return _action(contract_id, fn, "تم ترتيب بنود القبول.")


def _task_or_404(contract, task_id):
    t = Task.query.filter_by(id=task_id, company_id=_cid()).first()
    sprint_ids = {s.milestone_id for s in contract.sprints}
    if t is None or t.milestone_id not in sprint_ids:
        abort(404)
    return t


@bp.route("/<hid:contract_id>/tasks/<hid:task_id>/edit", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_task_edit(contract_id, task_id):
    def fn(c):
        t = _task_or_404(c, task_id)
        if request.form.get("title"):
            t.title = request.form["title"].strip()
        if request.form.get("task_type") in TASK_TYPES:
            t.task_type = request.form["task_type"]
        if request.form.get("status"):
            try:
                t.status = TaskStatus(request.form["status"])
            except ValueError:
                raise svc.ContractError("حالة مهمة غير صالحة")
            t.completed_at = (datetime.utcnow()
                              if t.status == TaskStatus.DONE else None)
        if "start_date" in request.form:
            t.start_date = _parse_date(request.form.get("start_date"))
        if "deadline" in request.form:
            t.deadline = _parse_date(request.form.get("deadline"))
        if request.form.get("assigned_to_id", type=int):
            t.assigned_to_id = request.form["assigned_to_id"]
    return _action(contract_id, fn, "تم تحديث المهمة.")


@bp.route("/<hid:contract_id>/tasks/<hid:task_id>/delete",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_task_delete(contract_id, task_id):
    def fn(c):
        t = _task_or_404(c, task_id)
        t.archived_at = datetime.utcnow()
    return _action(contract_id, fn, "تم حذف المهمة.")


@bp.route("/<hid:contract_id>/resume", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def resume(contract_id):
    def fn(c):
        _guard(what="استئناف العقد")
        c.status = ContractStatus.ACTIVE
        svc.log_event(c, "contract_activated", "استُؤنف تنفيذ العقد.")
    return _action(contract_id, fn, "تم استئناف العقد.")

# ─── MARSOUD-CONTRACTS-UX-01: invoices, settings, client portal ──────
def _payment_or_404(contract, payment_id):
    p = ContractPayment.query.filter_by(
        id=payment_id, contract_id=contract.id, company_id=_cid()).first()
    if p is None:
        abort(404)
    return p


@bp.route("/<hid:contract_id>/payments/<hid:payment_id>/invoice",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def payment_invoice_generate(contract_id, payment_id):
    def fn(c):
        reason = _guard(what="توليد فاتورة الدفعة")
        p = _payment_or_404(c, payment_id)
        if p.status == PaymentStatus.SCHEDULED:
            met, warning = svc.payment_trigger_met(c, p)
            if not met and not reason:
                raise svc.ContractError(
                    f"{warning} — توليد الفاتورة قبل تحقق المحفز "
                    f"يحتاج سببًا موثقًا")
            svc.mark_payment_due(
                c, p, date.today(),
                reason="استحقاق يدوي" + (f": {reason}" if reason else ""),
                sprint=p.sprint, origin="manual",
                override_reason=reason or None)
        else:
            svc.generate_invoice_for_payment(c, p, current_user.id,
                                             origin="manual")
    return _action(contract_id, fn, "تم توليد فاتورة الدفعة (مسودة).")


@bp.route("/<hid:contract_id>/payments/<hid:payment_id>/invoice/issue",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def payment_invoice_issue(contract_id, payment_id):
    def fn(c):
        _guard(what="إصدار وإرسال الفاتورة")
        p = _payment_or_404(c, payment_id)
        try:
            svc.issue_payment_invoice(c, p, actor_id=current_user.id)
        except Exception as e:  # ledger setup errors surface clearly
            raise svc.ContractError(f"تعذر إصدار الفاتورة: {e}")
    return _action(contract_id, fn,
                   "أُصدرت الفاتورة ورُحّلت وأُرسلت للعميل بالـ PDF.")


@bp.route("/<hid:contract_id>/payments/<hid:payment_id>/revert",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def payment_revert(contract_id, payment_id):
    def fn(c):
        p = _payment_or_404(c, payment_id)
        svc.revert_payment(
            c, p, confirm=request.form.get("confirm_guard") == "1",
            reason=(request.form.get("guard_reason") or ""))
    return _action(contract_id, fn,
                   "أُعيدت الدفعة إلى مجدولة وأُلغيت فاتورتها المسودة.")


@bp.route("/<hid:contract_id>/settings", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def contract_settings(contract_id):
    def fn(c):
        terms = request.form.get("payment_terms_business_days", type=int)
        c.payment_terms_business_days = terms or None
        mode = request.form.get("invoice_mode") or "draft"
        if mode == "auto_send" and c.invoice_mode != "auto_send":
            _guard(what="تفعيل الإصدار والإرسال التلقائي للفواتير")
        c.invoice_mode = mode if mode in ("draft", "auto_send") else "draft"
        c.notify_client = bool(request.form.get("notify_client"))
        if request.form.get("currency"):
            c.currency = _valid_currency(request.form.get("currency"))
        svc.log_event(c, "contract_settings",
                      f"حُدّثت إعدادات العقد: مهلة سداد "
                      f"{svc.payment_terms_days(c)} أيام عمل، "
                      f"وضع الفوترة {c.invoice_mode}.")
    return _action(contract_id, fn, "تم حفظ إعدادات العقد.")


@bp.route("/<hid:contract_id>/portal-links/new", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def portal_link_new(contract_id):
    c = _contract_or_404(contract_id)
    if request.form.get("email_client") and \
            request.form.get("confirm_guard") != "1":
        msg = "إرسال رابط البوابة للعميل بإيميل يحتاج تأكيدًا صريحًا"
        if _wants_ajax():
            return jsonify(ok=False, message=msg), 422
        flash(msg, "danger")
        return redirect(url_for("contracts.detail", contract_id=c.id))
    days = request.form.get("days", type=int) or 90
    row, raw = svc.create_portal_token(
        c, label=(request.form.get("label") or None), days=days,
        actor_id=current_user.id)
    db.session.commit()
    url = url_for("contracts.portal", token=raw, _external=True)
    if request.form.get("email_client"):
        svc.notify_client(
            c, "portal_link", "بوابة متابعة عقدكم",
            ["يمكنكم متابعة تقدم السبرنتات والدفعات وقبول التسليمات "
             "أو التعليق عليها من بوابة العقد."],
            cta_url=url, cta_label="فتح بوابة العقد")
        db.session.commit()
    if _wants_ajax():
        return jsonify(
            ok=True, portal_url=url,
            message="أُنشئ رابط بوابة العميل — انسخه الآن، لن يظهر مرة أخرى.",
            html=render_template("contracts/_detail_body.html",
                                 **_detail_context(c, url)))
    flash("أُنشئ رابط بوابة العميل — انسخه الآن، لن يظهر مرة أخرى.",
          "success")
    return redirect(url_for("contracts.detail", contract_id=c.id,
                            portal_url=url))


@bp.route("/<hid:contract_id>/portal-links/<hid:token_id>/revoke",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def portal_link_revoke(contract_id, token_id):
    def fn(c):
        _guard(what="إلغاء رابط بوابة العميل")
        row = ContractPortalToken.query.filter_by(
            id=token_id, contract_id=c.id, company_id=_cid()).first()
        if row is None:
            abort(404)
        row.revoked_at = datetime.utcnow()
        svc.log_event(c, "portal_link_revoked", "أُلغي رابط بوابة عميل.")
    return _action(contract_id, fn, "أُلغي رابط البوابة.")


def _portal_contract(token):
    row = svc.resolve_portal_token(token)
    if row is None:
        abort(404)
    # MARSOUD-CLIENT-PORTAL-UNIFIED-01 — the guest link is a limited
    # single-contract door into the same client surface: when the
    # company (or the platform) switches the client portal off, the
    # guest door closes too.
    from app.services.client_portal import portal_enabled
    if not portal_enabled(row.contract.company):
        abort(404)
    db.session.commit()  # last_used_at
    return row.contract


@bp.route("/portal/<token>")
def portal(token):
    """Public token link: read-only progress/payments, no internal
    tasks or costs. Tenant isolation via the token's contract."""
    c = _portal_contract(token)
    pct, done, total = svc.contract_progress(c)
    return render_template(
        "contracts/portal.html", contract=c, token=token,
        ball=svc.ball_in_court(c), overall_pct=pct,
        progress={s.id: svc.sprint_progress(s) for s in c.sprints},
        payment_sprints={p.id: svc.payment_sprints(p) for p in c.payments})


@bp.route("/portal/<token>/sprints/<hid:sprint_id>/reply", methods=["POST"])
def portal_reply(token, sprint_id):
    c = _portal_contract(token)
    s = ContractSprint.query.filter_by(
        id=sprint_id, contract_id=c.id, company_id=c.company_id).first()
    if s is None:
        abort(404)
    try:
        svc.record_client_reply(
            c, s, request.form.get("reply_type") or "issues",
            issues_text=(request.form.get("issues_text") or None),
            classification="defect", fix_days=0, accepted_by="portal")
        db.session.commit()
        flash("تم تسجيل ردكم، شكرًا لكم.", "success")
    except svc.ContractError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("contracts.portal", token=token))


# ─── MARSOUD-CONTRACTS-SUITE-01 routes ────────────────────────────────
@bp.route("/delay-analysis")
@login_required
@require_permission("contracts.view")
def delay_analysis():
    contracts = Contract.query.filter_by(company_id=_cid()).filter(
        Contract.deleted_at.is_(None)).all()
    board = svc.contract_dashboard(contracts=contracts)
    totals = {"us": 0, "client": 0, "change_request": 0, "rework": 0,
              "total": 0}
    for r in board["rows"]:
        for k in totals:
            totals[k] += r["delay"][k]
    return render_template("contracts/delay.html", rows=board["rows"],
                           totals=totals, causes_ar=svc.DELAY_CAUSES_AR)


@bp.route("/templates")
@login_required
@require_permission("contracts.view")
def templates():
    rows = ContractTemplate.query.filter_by(company_id=_cid()).filter(
        ContractTemplate.deleted_at.is_(None)).order_by(
        ContractTemplate.created_at.desc()).all()
    customers = Customer.query.filter_by(company_id=_cid()).order_by(
        Customer.name).all()
    from app.services.currency import currency_choices
    return render_template("contracts/templates.html", templates=rows,
                           customers=customers,
                           currency_choices=currency_choices(),
                           today=date.today().isoformat())


@bp.route("/<hid:contract_id>/save-template", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def save_template(contract_id):
    def fn(c):
        name = (request.form.get("name") or "").strip()
        if not name:
            raise svc.ContractError("اسم القالب مطلوب")
        svc.save_contract_as_template(
            c, name, description=(request.form.get("description") or None),
            include_tasks=bool(request.form.get("include_tasks")),
            actor_id=current_user.id)
    return _action(contract_id, fn, "حُفظ هيكل العقد كقالب للشركة.")


@bp.route("/templates/<hid:template_id>/create-contract",
          methods=["POST"])
@login_required
@require_permission("contracts.create")
def create_from_template(template_id):
    tpl = ContractTemplate.query.filter_by(
        id=template_id, company_id=_cid()).first()
    if tpl is None or tpl.deleted_at is not None:
        abort(404)
    customer = Customer.query.filter_by(
        id=request.form.get("customer_id", type=int),
        company_id=_cid()).first()
    start = _parse_date(request.form.get("start_date"))
    title = (request.form.get("title") or "").strip()
    if not customer or not title or not start:
        flash("العميل والعنوان وتاريخ البدء مطلوبة.", "danger")
        return redirect(url_for("contracts.templates"))
    try:
        c = svc.create_contract_from_template(
            tpl, customer=customer, title=title,
            value=_dec(request.form.get("value")),
            currency=_valid_currency(request.form.get("currency")),
            start_date=start, actor_id=current_user.id)
        db.session.commit()
    except svc.ContractError as e:
        db.session.rollback()
        flash(str(e), "danger")
        return redirect(url_for("contracts.templates"))
    flash("أُنشئ العقد من القالب — راجع السبرنتات والدفعات ثم فعّله.",
          "success")
    return redirect(url_for("contracts.detail", contract_id=c.id))


@bp.route("/templates/<hid:template_id>/toggle", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def template_toggle(template_id):
    tpl = ContractTemplate.query.filter_by(
        id=template_id, company_id=_cid()).first()
    if tpl is None or tpl.deleted_at is not None:
        abort(404)
    if request.form.get("confirm_guard") != "1":
        flash("تفعيل/إيقاف قالب يحتاج تأكيدًا صريحًا.", "danger")
        return redirect(url_for("contracts.templates"))
    tpl.is_active = not tpl.is_active
    db.session.commit()
    flash("حُدّثت حالة القالب.", "success")
    return redirect(url_for("contracts.templates"))


@bp.route("/templates/<hid:template_id>/delete", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def template_delete(template_id):
    tpl = ContractTemplate.query.filter_by(
        id=template_id, company_id=_cid()).first()
    if tpl is None or tpl.deleted_at is not None:
        abort(404)
    reason = (request.form.get("guard_reason") or "").strip()
    if request.form.get("confirm_guard") != "1" or not reason:
        flash("حذف قالب يحتاج تأكيدًا وسببًا موثقًا.", "danger")
        return redirect(url_for("contracts.templates"))
    tpl.deleted_at = datetime.utcnow()
    tpl.deleted_by_id = current_user.id
    tpl.deletion_reason = reason
    tpl.is_active = False
    db.session.commit()
    flash("حُذف القالب حذفًا ناعمًا.", "success")
    return redirect(url_for("contracts.templates"))


@bp.route("/<hid:contract_id>/email-preview")
@login_required
@require_permission("contracts.view")
def email_preview(contract_id):
    c = _contract_or_404(contract_id)
    kind = request.args.get("kind") or "weekly_progress"
    try:
        preview = svc.preview_contract_email(c, kind)
    except svc.ContractError as e:
        abort(422, description=str(e))
    return Response(preview["html"], mimetype="text/html")


@bp.route("/<hid:contract_id>/email-test-send", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def email_test_send(contract_id):
    c = _contract_or_404(contract_id)
    kind = request.form.get("kind") or "weekly_progress"
    try:
        result = svc.send_test_contract_email(c, kind, current_user)
    except svc.ContractError as e:
        if _wants_ajax():
            return jsonify(ok=False, message=str(e)), 422
        flash(str(e), "danger")
        return redirect(url_for("contracts.detail", contract_id=c.id))
    msg = (f"أُرسلت نسخة تجريبية إلى {result['sent_to']} فقط "
           f"بعنوان «{result['subject']}» — لم يصل شيء للعميل.")
    if _wants_ajax():
        return jsonify(ok=True, message=msg)
    flash(msg, "success")
    return redirect(url_for("contracts.detail", contract_id=c.id))


@bp.route("/email-test-mode", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def email_test_mode():
    if request.form.get("confirm_guard") != "1":
        flash("تبديل وضع تجربة الإيميلات يحتاج تأكيدًا صريحًا.",
              "danger")
        return redirect(url_for("contracts.index"))
    company = g.active_company
    company.contract_email_test_mode = bool(
        request.form.get("enabled"))
    db.session.commit()
    flash("وضع تجربة إيميلات العقود: "
          + ("مفعّل — الإيميلات تذهب لمنشئ العقد بوسم [تجريبي] "
             "ولا تصل للعميل." if company.contract_email_test_mode
             else "موقف — الإيميلات تصل للعميل طبيعيًا."), "success")
    return redirect(request.referrer or url_for("contracts.index"))


# ─── MARSOUD-CONTRACTS-DIGEST-01: internal morning digest ───────────
@bp.route("/digest-settings", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def digest_settings():
    if request.form.get("confirm_guard") != "1":
        flash("تغيير إعدادات الملخص الصباحي يحتاج تأكيدًا صريحًا.",
              "danger")
        return redirect(url_for("contracts.index"))
    company = g.active_company
    company.contract_digest_enabled = bool(request.form.get("enabled"))
    hhmm = (request.form.get("time") or "08:00").strip()
    try:
        hh, mm = [int(x) for x in hhmm.split(":")[:2]]
        assert 0 <= hh <= 23 and 0 <= mm <= 59
        company.contract_digest_time = f"{hh:02d}:{mm:02d}"
    except (ValueError, AssertionError):
        flash("وقت الملخص غير صحيح (HH:MM).", "danger")
        return redirect(url_for("contracts.index"))
    weekdays = [w for w in request.form.getlist("weekdays")
                if w.isdigit() and 0 <= int(w) <= 6]
    company.contract_digest_weekdays = ",".join(weekdays) or None
    roles = [r for r in request.form.getlist("roles")
             if r in ("owner", "admin", "ceo", "project_manager",
                      "sales_manager")]
    company.contract_digest_roles = ",".join(
        roles or list(svc.DIGEST_DEFAULT_ROLES))
    db.session.commit()
    flash("الملخص الصباحي الداخلي: "
          + (f"مفعّل الساعة {company.contract_digest_time} "
             "لأدوار الشركة المختارة — لا يصل للعميل."
             if company.contract_digest_enabled else "موقف."),
          "success")
    return redirect(url_for("contracts.index"))


@bp.route("/digest-preview")
@login_required
@require_permission("contracts.view")
def digest_preview():
    preview = svc.preview_contract_digest(g.active_company)
    return Response(preview["html"], mimetype="text/html")


@bp.route("/digest-test-send", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def digest_test_send():
    if request.form.get("confirm_guard") != "1":
        flash("الإرسال التجريبي يحتاج تأكيدًا صريحًا.", "danger")
        return redirect(url_for("contracts.index"))
    try:
        result = svc.send_test_contract_digest(
            g.active_company, current_user)
    except svc.ContractError as e:
        flash(str(e), "danger")
        return redirect(url_for("contracts.index"))
    flash(f"أُرسل ملخص تجريبي إلى {result['sent_to']} فقط — "
          "لم يصل شيء للعميل ولا لبقية الفريق.", "success")
    return redirect(url_for("contracts.index"))


@bp.route("/<hid:contract_id>/minutes/<hid:minute_id>.pdf")
@login_required
@require_permission("contracts.view")
def minute_download(contract_id, minute_id):
    c = _contract_or_404(contract_id)
    minute = AcceptanceMinute.query.filter_by(
        id=minute_id, contract_id=c.id, company_id=_cid()).first()
    if minute is None:
        abort(404)
    pdf = svc.minute_pdf(minute)
    if pdf is not None and hasattr(pdf, "getvalue"):
        pdf = pdf.getvalue()
    if not pdf:
        abort(503, description="تعذر توليد PDF المحضر")
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition":
            f"attachment; filename=acceptance-minute-{minute.number}.pdf"})
