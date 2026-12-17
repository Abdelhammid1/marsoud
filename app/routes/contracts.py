"""MARSOUD-CONTRACTS-01 (Abdelhamid 2026-12-17) — contracts blueprint.
Company-scoped; every query filters by the active company."""
from datetime import datetime, date
from decimal import Decimal, InvalidOperation

from flask import (Blueprint, render_template, redirect, url_for, flash,
                   request, g, abort)
from flask_login import login_required, current_user

from app import db
from app.models import (
    Contract, ContractSprint, SprintAcceptanceItem, ContractPayment,
    ContractChangeRequest, ContractStatus, SprintStatus, PaymentStatus,
    ChangeRequestStatus, Customer, Project, Task, TaskStatus,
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


def _company_users():
    rows = db.session.execute(
        user_companies.select().where(user_companies.c.company_id == _cid())
    ).fetchall()
    return [u for u in (db.session.get(User, r.user_id) for r in rows) if u]


@bp.route("/")
@login_required
@require_permission("contracts.view")
def index():
    q = (request.args.get("q") or "").strip()
    query = Contract.query.filter_by(company_id=_cid()).filter(
        Contract.deleted_at.is_(None))
    if q:
        query = query.filter(Contract.title.ilike(f"%{q}%"))
    contracts = query.order_by(Contract.created_at.desc()).all()
    balls = {c.id: svc.ball_in_court(c) for c in contracts}
    return render_template("contracts/index.html", contracts=contracts,
                           balls=balls, q=q)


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
            currency=(request.form.get("currency") or "SAR").strip(),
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


@bp.route("/<hid:contract_id>")
@login_required
@require_permission("contracts.view")
def detail(contract_id):
    c = _contract_or_404(contract_id)
    progress = {s.id: svc.sprint_progress(s) for s in c.sprints}
    tasks = {}
    for s in c.sprints:
        if s.milestone_id:
            tasks[s.id] = (Task.query.filter_by(
                company_id=_cid(), milestone_id=s.milestone_id)
                .filter(Task.archived_at.is_(None))
                .order_by(Task.created_at).all())
    return render_template(
        "contracts/detail.html", contract=c, ball=svc.ball_in_court(c),
        progress=progress, tasks=tasks, users=_company_users(),
        task_types=TASK_TYPES, task_type_labels=TASK_TYPE_LABELS_AR,
        next_payment=svc.next_due_payment(c))


def _action(contract_id, fn, success):
    c = _contract_or_404(contract_id)
    try:
        fn(c)
        db.session.commit()
        flash(success, "success")
    except svc.ContractError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("contracts.detail", contract_id=c.id))


@bp.route("/<hid:contract_id>/activate", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def activate(contract_id):
    return _action(contract_id,
                   lambda c: svc.activate_contract(c, current_user.id),
                   "تم تفعيل العقد وحساب الجدول الأساسي.")


@bp.route("/<hid:contract_id>/pause", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def pause(contract_id):
    def fn(c):
        c.status = ContractStatus.PAUSED
        svc.log_event(c, "contract_paused", "أُوقف العقد مؤقتًا.")
    return _action(contract_id, fn, "تم إيقاف العقد مؤقتًا.")


@bp.route("/<hid:contract_id>/delete", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def delete(contract_id):
    def fn(c):
        c.deleted_at = datetime.utcnow()
        c.deleted_by_id = current_user.id
        c.deletion_reason = request.form.get("reason") or None
        svc.log_event(c, "contract_deleted", "حُذف العقد حذفًا ناعمًا.")
    c = _contract_or_404(contract_id)
    fn(c)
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
    return _action(contract_id,
                   lambda c: svc.start_sprint(c, _sprint_or_404(c, sprint_id)),
                   "بدأ السبرنت.")


@bp.route("/<hid:contract_id>/sprints/<hid:sprint_id>/deliver",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_deliver(contract_id, sprint_id):
    force = bool(request.form.get("force"))
    reason = (request.form.get("force_reason") or "").strip()
    def fn(c):
        s = _sprint_or_404(c, sprint_id)
        svc.deliver_sprint(c, s, force=force)
        if force and reason:
            svc.log_event(c, "delivery_forced",
                          f"سُلّم «{s.title}» رغم مهام غير منتهية: {reason}",
                          sprint=s)
    return _action(contract_id, fn, "تم تسليم السبرنت وبدأت مهلة المراجعة.")


@bp.route("/<hid:contract_id>/sprints/<hid:sprint_id>/reply", methods=["POST"])
@login_required
@require_permission("contracts.manage")
def sprint_reply(contract_id, sprint_id):
    def fn(c):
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
            deadline=s.forecast_end, task_type=task_type))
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
        db.session.add(ContractPayment(
            company_id=_cid(), contract_id=c.id,
            sprint_id=request.form.get("sprint_id", type=int) or None,
            title=(request.form.get("title") or "دفعة").strip(),
            percent=_dec(percent) if percent else None, amount=amount,
            trigger=trigger,
            due_date=_parse_date(request.form.get("due_date")),
            created_by_id=current_user.id))
    return _action(contract_id, fn, "تمت إضافة الدفعة.")


@bp.route("/<hid:contract_id>/payments/<hid:payment_id>/status",
          methods=["POST"])
@login_required
@require_permission("contracts.manage")
def payment_status(contract_id, payment_id):
    def fn(c):
        p = ContractPayment.query.filter_by(
            id=payment_id, contract_id=c.id, company_id=_cid()).first()
        if p is None:
            abort(404)
        target = request.form.get("status")
        p.status = PaymentStatus(target)
        if p.status == PaymentStatus.PAID:
            p.paid_at = datetime.utcnow()
        if p.status == PaymentStatus.DUE and not p.due_date:
            p.due_date = date.today()
        svc.log_event(c, "payment_status",
                      f"دفعة «{p.title}» أصبحت {p.status.label_ar}.",
                      sprint=p.sprint)
        if p.status == PaymentStatus.DUE:
            svc.notify_client(c, "payment_due", f"استحقت دفعة: {p.title}",
                              [f"المبلغ: {p.amount} {c.currency}"],
                              sprint=p.sprint)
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
    return _action(contract_id, lambda c: svc.weekly_progress_digest(c),
                   "تم إرسال ملخص التقدم للعميل (أو تسجيله).")
