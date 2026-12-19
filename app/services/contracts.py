"""MARSOUD-CONTRACTS-01 (Abdelhamid 2026-12-17) — schedule engine,
review cycles and client emails for the contracts module.

Rules (spec phase 1):
- Baseline dates are frozen at activation; forecast recalculates.
- Client review inside the SLA is not delay; only the excess shifts
  the forecast, recorded as client_review_overdue.
- Rework days and the actual re-review duration shift later sprints.
- Approved change requests shift by days_impact; proposed ones don't.
- Accepted sprints never move.
- Business days use the company's rest_weekdays (default Fri/Sat).
"""
from datetime import datetime, timedelta, date
from decimal import Decimal

from flask import render_template

from app import db
from app.models import (
    Contract, ContractSprint, ContractPayment, ContractDelivery,
    SprintAcceptanceItem,
    ContractChangeRequest, ContractEvent, ContractEmailLog,
    ContractReminderSent, ContractPaymentSprint, ContractPortalToken,
    ContractTemplate, AcceptanceMinute,
    ContractStatus, SprintStatus, PaymentStatus,
    DeliveryStatus, ChangeRequestStatus, Project, ProjectStatus,
    Milestone, Task, TaskStatus,
)
from app.services.time import today_in_company_tz


class ContractError(Exception):
    pass

# ─── MARSOUD-CONTRACTS-UX-02: professional labels / formatting ───────
import re as _re
from app.services.currency import currency_name_ar

def sprint_name(sprint):
    """Clean sprint name: stored titles already carry «سبرنت N —», so
    strip that prefix; the seq is shown separately as a badge."""
    title = (getattr(sprint, "title", "") or "").strip()
    return _re.sub(r"^سبرنت\s*\d+\s*[—\-:]\s*", "", title) or title

def sprint_label(sprint):
    return f"{sprint.seq} — {sprint_name(sprint)}"

def money_ar(amount, currency):
    """200,000 جنيه مصري — thousands separators, no trailing zeros."""
    try:
        v = float(amount or 0)
    except (TypeError, ValueError):
        return str(amount)
    txt = f"{v:,.2f}".rstrip("0").rstrip(".")
    name = currency_name_ar(currency)
    return f"{txt} {name}".strip()

def date_ar(d):
    return d.strftime("%d-%m-%Y") if d else "—"

EVENT_LABELS_AR = {
    "contract_created": "أُنشئ العقد", "contract_activated": "فُعّل العقد",
    "contract_paused": "أُوقف العقد مؤقتًا", "contract_deleted": "حُذف العقد",
    "contract_settings": "حُدّثت إعدادات العقد",
    "sprint_added": "أُضيف سبرنت", "sprint_started": "بدأ تنفيذ السبرنت",
    "sprint_delivered": "تم تسليم السبرنت",
    "delivery_forced": "سُلّم السبرنت بتجاوز بوابة التسليم",
    "sprint_accepted": "قُبل السبرنت",
    "client_review_overdue": "تأخرت مراجعة العميل",
    "rereview_duration": "اكتملت إعادة المراجعة",
    "rework": "وردت ملاحظات وبدأ الإصلاح",
    "feedback_received": "استُلمت ملاحظات العميل",
    "payment_due": "استحقت دفعة", "payment_status": "حُدّثت حالة دفعة",
    "payment_invoiced": "صدرت فاتورة دفعة",
    "payment_reverted": "أُعيدت دفعة إلى مجدولة",
    "sprint_implicitly_accepted": "قُبل السبرنت ضمنيًا لانقضاء المهلة",
    "invoice_issued": "أُصدرت الفاتورة وأُرسلت",
    "invoice_voided": "أُلغيت الفاتورة",
    "payment_invoice_sync": "حُدّثت حالة الدفعة من الفاتورة",
    "change_request_approved": "اعُتمد طلب تغيير",
    "change_request_rejected": "رُفض طلب تغيير",
    "portal_link_created": "أُنشئ رابط بوابة العميل",
    "portal_link_revoked": "أُلغي رابط بوابة العميل",
    "portal_link": "أُرسل رابط بوابة العميل",
    "weekly_progress": "أُرسل ملخص التقدم",
    "review_reminder_1d": "تذكير بقرب انتهاء مهلة المراجعة",
    "review_overdue": "تجاوزت مهلة المراجعة",
    "sprint_task_added": "أُضيفت مهمة داخلية",
    "acceptance_updated": "حُدّث بند قبول",
    "task_updated": "حُدّثت مهمة داخلية",
    "acceptance_minute": "صدر محضر قبول",
}
EMAIL_STATUS_AR = {"sent": "أُرسل", "log_only": "سُجّل فقط",
                   "failed": "فشل الإرسال", "test": "تجريبي — لم يصل للعميل"}

def event_label_ar(event_type):
    return EVENT_LABELS_AR.get(event_type, "حدث في العقد")


# ─── Business days ────────────────────────────────────────────────────
def _rest(contract):
    company = contract.company
    return company.rest_weekdays if company else {4, 5}


def is_business_day(d, rest):
    return d.weekday() not in rest


def next_business_day(d, rest):
    while not is_business_day(d, rest):
        d += timedelta(days=1)
    return d


def add_business_days(d, n, rest):
    """Date n business days after d (d itself not counted)."""
    step = 1 if n >= 0 else -1
    remaining = abs(n)
    while remaining:
        d += timedelta(days=step)
        if is_business_day(d, rest):
            remaining -= 1
    return d


def business_days_between(a, b, rest):
    """Business days from a (exclusive) to b (inclusive); negative if b<a."""
    if a == b:
        return 0
    if b < a:
        return -business_days_between(b, a, rest)
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if is_business_day(d, rest):
            n += 1
    return n


def sprint_end(start, duration_days, rest):
    """A sprint of N business days starting on start ends N-1 later."""
    return add_business_days(start, max(duration_days - 1, 0), rest)


# ─── Events ───────────────────────────────────────────────────────────
def log_event(contract, event_type, summary, sprint=None, actor="us",
              days_impact=0, cause=None, meta=None):
    ev = ContractEvent(
        company_id=contract.company_id, contract_id=contract.id,
        sprint_id=sprint.id if sprint else None, event_type=event_type,
        actor=actor, occurred_at=datetime.utcnow(),
        days_impact=days_impact, cause=cause, summary=summary, meta=meta)
    db.session.add(ev)
    return ev


# ─── Project / milestone mirrors ──────────────────────────────────────
def ensure_project(contract, manager_id):
    if contract.project_id:
        return contract.project
    end = contract.start_date + timedelta(days=90)
    project = Project(
        company_id=contract.company_id,
        name=contract.title, customer_id=contract.customer_id,
        type="contract", manager_id=manager_id,
        start_date=contract.start_date, end_date=end,
        status=ProjectStatus.PLANNING,
        notes=f"مشروع عقد {contract.contract_number or contract.title}")
    db.session.add(project)
    db.session.flush()
    contract.project_id = project.id
    return project


def ensure_milestone(contract, sprint):
    if sprint.milestone_id:
        ms = db.session.get(Milestone, sprint.milestone_id)
        if ms:
            ms.name = sprint.title
            ms.target_date = sprint.forecast_end or sprint.baseline_end
            ms.order = sprint.seq
            if sprint.status == SprintStatus.ACCEPTED and not ms.completed_at:
                ms.completed_at = sprint.accepted_at or datetime.utcnow()
            return ms
    project = ensure_project(contract, contract.created_by_id)
    ms = Milestone(project_id=project.id, name=sprint.title,
                   target_date=sprint.forecast_end or sprint.baseline_end,
                   order=sprint.seq)
    db.session.add(ms)
    db.session.flush()
    sprint.milestone_id = ms.id
    return ms


# ─── Schedule ─────────────────────────────────────────────────────────
def _ordered_sprints(contract):
    return [s for s in sorted(contract.sprints, key=lambda s: s.seq)
            if s.status != SprintStatus.CANCELLED]


def activate_contract(contract, manager_id=None):
    if contract.status not in (ContractStatus.DRAFT, ContractStatus.PAUSED):
        raise ContractError("العقد ليس مسودة")
    sprints = _ordered_sprints(contract)
    if not sprints:
        raise ContractError("أضف سبرنتًا واحدًا على الأقل قبل التفعيل")
    ensure_project(contract, manager_id or contract.created_by_id)
    rest = _rest(contract)
    cursor = next_business_day(contract.start_date, rest)
    for s in sprints:
        if s.baseline_start is None:
            s.baseline_start = cursor
            s.baseline_end = sprint_end(cursor, s.duration_days, rest)
            s.forecast_start, s.forecast_end = s.baseline_start, s.baseline_end
        cursor = add_business_days(s.baseline_end, 1, rest)
        ensure_milestone(contract, s)
    contract.status = ContractStatus.ACTIVE
    if contract.project:
        contract.project.end_date = sprints[-1].forecast_end
    for s in sprints:
        schedule_sprint_tasks(s)
    # Signing / fixed-date payments fall due at activation (or their
    # fixed date if later); invoice generation follows invoice_mode.
    today = today_in_company_tz(contract.company)
    for p in contract.payments:
        if (p.trigger == "fixed_date"
                and p.status == PaymentStatus.SCHEDULED
                and (p.due_date is None or p.due_date <= today)):
            mark_payment_due(contract, p, today, reason="تفعيل العقد")
    log_event(contract, "contract_activated",
              f"تم تفعيل العقد «{contract.title}» وبدء الجدول الأساسي.")
    db.session.flush()
    notify_client(contract, "contract_activated",
                  "تم تفعيل عقدكم وبدء الجدول الزمني",
                  _summary_lines(contract))
    return contract


def recompute_forecast(contract, from_sprint=None, shift_days=0):
    """Shift forecast of not-yet-accepted sprints after from_sprint
    (inclusive of later ones) by shift_days business days, keeping
    sequence contiguous. Accepted sprints never move."""
    rest = _rest(contract)
    sprints = _ordered_sprints(contract)
    started = from_sprint is None
    cursor = None
    for s in sprints:
        if from_sprint is not None and s.id == from_sprint.id:
            started = True
            cursor = (add_business_days(s.forecast_end, 1, rest)
                      if s.forecast_end else None)
            continue
        if not started:
            continue
        if s.status == SprintStatus.ACCEPTED:
            if s.forecast_end:
                cursor = add_business_days(s.forecast_end, 1, rest)
            continue
        if cursor is None:
            continue
        # Shift the existing forecast by the new delay (prior shifts
        # accumulate), never pulling it before the contiguous cursor.
        new_start = cursor
        if s.forecast_start:
            shifted = add_business_days(s.forecast_start, shift_days, rest)
            new_start = max(cursor, shifted)
        elif shift_days:
            new_start = add_business_days(new_start, shift_days, rest)
        shift_days = 0
        s.forecast_start = new_start
        s.forecast_end = sprint_end(new_start, s.duration_days, rest)
        cursor = add_business_days(s.forecast_end, 1, rest)
        ensure_milestone(contract, s)
        if s.status == SprintStatus.PLANNED:
            schedule_sprint_tasks(s)
    if contract.project and sprints and sprints[-1].forecast_end:
        contract.project.end_date = sprints[-1].forecast_end
    db.session.flush()


def sprint_progress(sprint):
    """Internal task completion % for a sprint (real Tasks)."""
    # MARSOUD-PERF-WEB-NPLUS1-01 — board precomputes (done, total)
    # for every sprint in one conditional GROUP BY.
    _pre = sprint.__dict__.get("_prefetched_progress")
    if _pre is not None:
        done, total = _pre
        return (round(done * 100 / total) if total else 0), done, total
    if not sprint.milestone_id:
        return 0, 0, 0
    q = Task.query.filter_by(milestone_id=sprint.milestone_id)
    q = q.filter(Task.archived_at.is_(None))
    total = q.count()
    done = q.filter(Task.status == TaskStatus.DONE).count()
    pct = round(done * 100 / total) if total else 0
    return pct, done, total


def responsibility(contract):
    """Whose move is next, in professional wording (UX-02)."""
    today = today_in_company_tz(contract.company)
    for s in _ordered_sprints(contract):
        if s.status == SprintStatus.IN_REVIEW:
            d = _open_delivery(s)
            left = (business_days_between(today, d.review_deadline, _rest(contract))
                    if d and d.review_deadline else None)
            overdue = left is not None and left < 0
            return {"holder": "client", "sprint": s, "days_left": left,
                    "label": (f"تأخرت مراجعة العميل منذ {-left} يوم عمل — "
                              f"«{sprint_name(s)}»" if overdue else
                              f"بانتظار مراجعة العميل — «{sprint_name(s)}»"),
                    "short": "بانتظار مراجعة العميل"}
        if s.status in (SprintStatus.IN_PROGRESS, SprintStatus.REWORK):
            return {"holder": "us", "sprint": s, "days_left": None,
                    "label": f"قيد التنفيذ لدينا — «{sprint_name(s)}»",
                    "short": "قيد التنفيذ لدينا"}
    due = next_due_payment(contract)
    if due:
        return {"holder": "client", "sprint": due.sprint, "days_left": None,
                "label": f"بانتظار سداد العميل — «{due.title}» مستحقة",
                "short": "بانتظار سداد العميل"}
    return {"holder": None, "sprint": None, "days_left": None,
            "label": "لا إجراء معلق حاليًا", "short": "لا إجراء معلق"}


def ball_in_court(contract):
    """Back-compat alias; wording is professional since UX-02."""
    return responsibility(contract)


def next_due_payment(contract):
    rows = [p for p in contract.payments
            if p.status in (PaymentStatus.DUE, PaymentStatus.SCHEDULED)]
    rows.sort(key=lambda p: (p.due_date or date.max, p.id))
    return rows[0] if rows else None


# ─── Delivery / review cycle ──────────────────────────────────────────
def _open_delivery(sprint):
    # MARSOUD-PERF-WEB-NPLUS1-01 — the contracts board precomputes
    # this (open statuses only, highest cycle_no first) and marks it
    # explicitly; the mark is cleared when the board finishes, so a
    # delivery created later in the same session is never masked by
    # a stale eager-loaded collection.
    if "_prefetched_open_delivery" in sprint.__dict__:
        return sprint.__dict__["_prefetched_open_delivery"]
    return (ContractDelivery.query
            .filter_by(sprint_id=sprint.id)
            .filter(ContractDelivery.status.in_(
                (DeliveryStatus.IN_REVIEW, DeliveryStatus.ISSUES_RECEIVED,
                 DeliveryStatus.IN_REWORK)))
            .order_by(ContractDelivery.cycle_no.desc()).first())


def start_sprint(contract, sprint):
    if sprint.status not in (SprintStatus.PLANNED, SprintStatus.REWORK):
        raise ContractError("لا يمكن بدء هذا السبرنت من حالته الحالية")
    sprint.status = SprintStatus.IN_PROGRESS
    ensure_milestone(contract, sprint)
    # Tasks become visible in daily lists from the actual start date.
    schedule_sprint_tasks(
        sprint, start=today_in_company_tz(contract.company))
    log_event(contract, "sprint_started", f"بدأ تنفيذ سبرنت «{sprint.title}».",
              sprint=sprint)
    db.session.flush()
    notify_client(contract, "sprint_started",
                  f"بدأ تنفيذ السبرنت {sprint.seq}: {sprint_name(sprint)}",
                  [f"الهدف: {sprint.goal or sprint.title}",
                   f"التسليم المتوقع: {sprint.forecast_end or '—'}"],
                  sprint=sprint)


def deliver_sprint(contract, sprint, delivered_on=None, force=False):
    """Record a delivery (or redelivery) and open the review window.
    Warns (ContractError) when internal tasks are unfinished unless
    force=True with the reason recorded by the caller."""
    rest = _rest(contract)
    pct, done, total = sprint_progress(sprint)
    unmet = [i for i in sprint.acceptance_items if not i.is_met]
    blockers = []
    if total and done < total:
        blockers.append(f"{total - done} مهمة داخلية غير منتهية")
    if unmet:
        blockers.append(f"{len(unmet)} بند قبول غير متحقق")
    if blockers and not force:
        raise ContractError(
            "بوابة التسليم: يوجد " + " و".join(blockers) +
            " في هذا السبرنت — أكملها أو تجاوز بسبب موثق")
    prev = _open_delivery(sprint)
    cycle = (max([d.cycle_no for d in sprint.deliveries], default=0) + 1)
    delivered_on = delivered_on or today_in_company_tz(contract.company)
    review = contract.review_days if cycle == 1 else contract.rereview_days
    delivery = ContractDelivery(
        company_id=contract.company_id, sprint_id=sprint.id,
        cycle_no=cycle,
        delivered_at=datetime(delivered_on.year, delivered_on.month,
                              delivered_on.day),
        review_deadline=add_business_days(delivered_on, review, rest),
        status=DeliveryStatus.IN_REVIEW)
    db.session.add(delivery)
    if prev and prev.status != DeliveryStatus.ACCEPTED:
        prev.status = DeliveryStatus.SUPERSEDED
    sprint.status = SprintStatus.IN_REVIEW
    # on_delivery payments become due (all linked sprints delivered+)
    for p in contract.payments:
        if (p.trigger == "on_delivery"
                and p.status == PaymentStatus.SCHEDULED
                and sprint.id in [x.id for x in payment_sprints(p)]
                and all(x.status in (SprintStatus.IN_REVIEW,
                                     SprintStatus.ACCEPTED)
                        for x in payment_sprints(p))):
            mark_payment_due(contract, p, delivered_on,
                             reason=f"تسليم «{sprint.title}»",
                             sprint=sprint)
    log_event(contract, "sprint_delivered",
              f"تم تسليم «{sprint.title}» (دورة {cycle}) ومهلة مراجعة "
              f"حتى {delivery.review_deadline}.", sprint=sprint)
    db.session.flush()
    items = [f"• {i.text}" for i in sprint.acceptance_items]
    notify_client(contract, "sprint_delivered",
                  f"تم تسليم السبرنت {sprint.seq}: {sprint_name(sprint)}",
                  [f"مهلة المراجعة حتى: {delivery.review_deadline} "
                   f"({review} أيام عمل)"] + items, sprint=sprint)
    return delivery


def record_client_reply(contract, sprint, reply_type, replied_on=None,
                        issues_text=None, classification=None, fix_days=0,
                        accepted_by="explicit"):
    delivery = _open_delivery(sprint)
    if not delivery or delivery.status != DeliveryStatus.IN_REVIEW:
        raise ContractError("لا توجد دورة مراجعة مفتوحة لهذا السبرنت")
    rest = _rest(contract)
    replied_on = replied_on or today_in_company_tz(contract.company)
    delivery.client_replied_at = datetime(replied_on.year, replied_on.month,
                                          replied_on.day)
    delivery.reply_type = reply_type
    # Client delay = business days beyond the review deadline only.
    overdue = 0
    if delivery.review_deadline and replied_on > delivery.review_deadline:
        overdue = business_days_between(delivery.review_deadline, replied_on, rest)
    if overdue:
        log_event(contract, "client_review_overdue",
                  f"رد العميل على «{sprint.title}» بعد المهلة بـ{overdue} "
                  f"يوم عمل؛ يُرحَّل الجدول بنفس المقدار.",
                  sprint=sprint, actor="client", days_impact=overdue,
                  cause="client_review_overdue")
    if reply_type == "accepted":
        # Re-review actual duration also shifts later sprints when this
        # was a redelivery cycle (spec worked example: +fix +actual
        # re-review). First-cycle acceptance inside SLA shifts nothing.
        extra = overdue
        if delivery.cycle_no > 1:
            actual = business_days_between(
                delivery.delivered_at.date(), replied_on, rest)
            extra += actual
            if actual:
                log_event(contract, "rereview_duration",
                          f"استغرقت إعادة مراجعة «{sprint.title}» {actual} "
                          f"يوم عمل وتُرحَّل للسبرنتات التالية.",
                          sprint=sprint, actor="client", days_impact=actual,
                          cause="rework")
        accept_sprint(contract, sprint, shift_days=extra, notify=False,
                      accepted_by=accepted_by)
        notify_client(contract, "sprint_accepted",
                      f"تم قبول السبرنت {sprint.seq}: {sprint_name(sprint)}",
                      ["شكرًا لاعتمادكم التسليم."], sprint=sprint,
                      attachments=minute_attachment(contract, sprint))
        return delivery
    # issues
    delivery.issues_text = issues_text
    delivery.classification = classification or "defect"
    delivery.fix_days = fix_days or 0
    delivery.fix_deadline = add_business_days(replied_on, delivery.fix_days, rest)
    delivery.status = DeliveryStatus.IN_REWORK
    sprint.status = SprintStatus.REWORK
    shift = overdue + (delivery.fix_days or 0)
    if delivery.fix_days:
        log_event(contract, "rework",
                  f"ملاحظات عميل على «{sprint.title}» "
                  f"({delivery.classification}) وإصلاح خلال "
                  f"{delivery.fix_days} يوم عمل حتى {delivery.fix_deadline}.",
                  sprint=sprint, actor="client",
                  days_impact=delivery.fix_days, cause="rework")
    if shift:
        recompute_forecast(contract, from_sprint=sprint, shift_days=shift)
    # Auto-create internal fix ticket(s) classified by the reply.
    _create_fix_task(contract, sprint, delivery)
    db.session.flush()
    notify_client(contract, "feedback_received",
                  f"استلمنا ملاحظاتكم على السبرنت {sprint.seq}: {sprint_name(sprint)}",
                  [f"خطة الإصلاح: {delivery.fix_days} يوم عمل، "
                   f"وإعادة التسليم المتوقعة بحلول {delivery.fix_deadline}."],
                  sprint=sprint)
    return delivery


def _create_fix_task(contract, sprint, delivery):
    ensure_milestone(contract, sprint)
    ttype = ("change_request" if delivery.classification == "change_request"
             else "bug")
    task = Task(
        company_id=contract.company_id,
        title=f"إصلاح ملاحظات العميل — {sprint_name(sprint)}",
        description=delivery.issues_text,
        project_id=contract.project_id, milestone_id=sprint.milestone_id,
        assigned_to_id=contract.created_by_id,
        start_date=today_in_company_tz(contract.company),
        deadline=delivery.fix_deadline, task_type=ttype)
    db.session.add(task)
    db.session.flush()
    return task


def accept_sprint(contract, sprint, shift_days=0, notify=True,
                  accepted_by="explicit"):
    sprint.status = SprintStatus.ACCEPTED
    sprint.accepted_at = datetime.utcnow()
    sprint.accepted_by = accepted_by
    delivery = _open_delivery(sprint)
    if delivery:
        delivery.status = DeliveryStatus.ACCEPTED
    ensure_milestone(contract, sprint)
    today = today_in_company_tz(contract.company)
    for p in contract.payments:
        linked = payment_sprints(p)
        if (p.trigger == "on_acceptance"
                and p.status == PaymentStatus.SCHEDULED
                and sprint.id in [x.id for x in linked]
                and all(x.status == SprintStatus.ACCEPTED for x in linked)):
            mark_payment_due(
                contract, p, today,
                reason=("قبول ضمني لانقضاء مهلة المراجعة والتذكير: "
                        if accepted_by == "implicit" else "قبول ")
                + " + ".join(x.title for x in linked),
                sprint=sprint)
    log_event(contract, "sprint_accepted", f"قُبل سبرنت «{sprint.title}».",
              sprint=sprint, actor="client")
    if shift_days:
        recompute_forecast(contract, from_sprint=sprint, shift_days=shift_days)
    completed = all(s.status in (SprintStatus.ACCEPTED,
                                 SprintStatus.CANCELLED)
                    for s in _ordered_sprints(contract))
    if completed:
        contract.status = ContractStatus.COMPLETED
    db.session.flush()
    # MARSOUD-CONTRACTS-SUITE-01 — electronic acceptance minute.
    generate_acceptance_minute(contract, sprint, kind=accepted_by)
    if completed:
        generate_acceptance_minute(contract, None, kind="contract")
    if notify:
        notify_client(contract, "sprint_accepted",
                      f"تم قبول السبرنت {sprint.seq}: {sprint_name(sprint)}", ["شكرًا لاعتمادكم."],
                      sprint=sprint,
                      attachments=minute_attachment(contract, sprint))


def decide_change_request(contract, cr, approve, decided_by_id=None):
    if cr.status != ChangeRequestStatus.PROPOSED:
        raise ContractError("طلب التغيير محسوم بالفعل")
    cr.status = (ChangeRequestStatus.APPROVED if approve
                 else ChangeRequestStatus.REJECTED)
    cr.decided_at = datetime.utcnow()
    cr.decided_by_id = decided_by_id
    if approve:
        log_event(contract, "change_request_approved",
                  f"اعُتمد طلب تغيير «{cr.title}»: {cr.days_impact} يوم، "
                  f"{money_ar(cr.value_impact, contract.currency)}.",
                  sprint=cr.sprint, days_impact=cr.days_impact or 0,
                  cause="change_request")
        anchor = cr.sprint
        if anchor is None:
            pending = [s for s in _ordered_sprints(contract)
                       if s.status != SprintStatus.ACCEPTED]
            anchor = pending[0] if pending else None
            if anchor is not None:
                # Shift the anchor itself too: recompute from previous.
                prev = None
                for s in _ordered_sprints(contract):
                    if s.id == anchor.id:
                        break
                    prev = s
                if prev is None:
                    rest = _rest(contract)
                    anchor.forecast_start = add_business_days(
                        anchor.forecast_start, cr.days_impact or 0, rest)
                    anchor.forecast_end = sprint_end(
                        anchor.forecast_start, anchor.duration_days, rest)
                    recompute_forecast(contract, from_sprint=anchor)
                else:
                    recompute_forecast(contract, from_sprint=prev,
                                       shift_days=cr.days_impact or 0)
        else:
            recompute_forecast(contract, from_sprint=anchor,
                               shift_days=cr.days_impact or 0)
        notify_client(contract, "change_request_approved",
                      f"اعُتمد طلب التغيير: {cr.title}",
                      [f"الأثر: {cr.days_impact} يوم عمل، "
                       f"{money_ar(cr.value_impact, contract.currency)}."],
                      sprint=cr.sprint)
    else:
        log_event(contract, "change_request_rejected",
                  f"رُفض طلب تغيير «{cr.title}» دون أثر على الجدول.",
                  sprint=cr.sprint)
    db.session.flush()
    return cr


# ─── Client emails ────────────────────────────────────────────────────
def _summary_lines(contract):
    lines = []
    for s in _ordered_sprints(contract):
        lines.append(f"• {s.title}: {s.forecast_start or '—'} ← "
                     f"{s.forecast_end or '—'}")
    for p in contract.payments:
        lines.append(f"• {p.title}: {money_ar(p.amount, contract.currency)}")
    lines.append(f"مهلة مراجعة كل تسليم: {contract.review_days} أيام عمل.")
    return lines


def _recipients(contract):
    out = []
    if contract.customer and contract.customer.email:
        out.append(contract.customer.email.strip())
    for piece in (contract.notify_emails or "").split(","):
        piece = piece.strip()
        if piece and piece not in out:
            out.append(piece)
    return out


def _smtp_will_send(company_id):
    try:
        from app.services.email import _resolve_mail_config
        cfg, _src = _resolve_mail_config(company_id)
        return bool(cfg.get("SMTP_HOST"))
    except Exception:
        return False


def _email_context(contract, event_type, sprint=None, payment=None):
    """Structured tables for the client email template."""
    pct, done, total = contract_progress(contract)
    sprint_rows = []
    for s in _ordered_sprints(contract):
        sp, sd, st = sprint_progress(s)
        sprint_rows.append({
            "seq": s.seq, "title": sprint_name(s), "status": s.status.label_ar,
            "baseline": f"{s.baseline_start or '—'} ← {s.baseline_end or '—'}",
            "forecast": f"{s.forecast_start or '—'} ← {s.forecast_end or '—'}",
            "pct": sp, "done": sd, "total": st})
    payment_rows = []
    for p in contract.payments:
        inv = p.invoice
        payment_rows.append({
            "title": p.title, "amount": p.amount,
            "status": p.status.label_ar,
            "sprints": " + ".join(str(x.seq) for x in payment_sprints(p)),
            "due": (inv.due_date if inv else p.due_date),
            "invoice": inv.number if inv else None})
    delivery = _open_delivery(sprint) if sprint else None
    return {
        "company": contract.company, "event_type": event_type,
        "progress_pct": pct, "progress_done": done,
        "progress_total": total, "sprint_rows": sprint_rows,
        "payment_rows": payment_rows,
        "acceptance_items": ([i.text for i in sprint.acceptance_items]
                             if sprint else []),
        "review_deadline": (delivery.review_deadline if delivery else None),
        "responsibility": responsibility(contract)["label"],
        "payment": payment, "money_ar": money_ar,
    }


def render_contract_email(contract, event_type, subject, lines,
                          sprint=None, payment=None, cta_url=None,
                          cta_label=None):
    """MARSOUD-CONTRACTS-SUITE-01 — actual render used by both the
    real send and the safe preview/test-send (identical HTML)."""
    ctx = _email_context(contract, event_type, sprint=sprint,
                         payment=payment)
    try:
        html = render_template(
            "emails/contract_event.html", contract=contract, sprint=sprint,
            subject=subject, lines=lines, cta_url=cta_url,
            cta_label=cta_label or "فتح بوابة العقد", **ctx)
    except Exception:
        html = "<br>".join([subject] + list(lines))
    return html


# Previewable email kinds: event_type -> (subject, lines builder)
def email_preview_spec(contract, event_type, sprint=None, payment=None):
    sprint = sprint or next(
        (x for x in _ordered_sprints(contract)
         if x.status != SprintStatus.ACCEPTED), None) or (
        _ordered_sprints(contract)[0] if _ordered_sprints(contract)
        else None)
    payment = payment or next_due_payment(contract)
    specs = {
        "contract_activated": (
            "تم تفعيل عقدكم وبدء الجدول الزمني", _summary_lines(contract)),
        "sprint_started": (
            f"بدأ تنفيذ السبرنت {sprint.seq}: {sprint_name(sprint)}"
            if sprint else "بدأ تنفيذ سبرنت",
            [f"الهدف: {sprint.goal or sprint.title}" if sprint else ""]),
        "sprint_delivered": (
            f"تم تسليم السبرنت {sprint.seq}: {sprint_name(sprint)}"
            if sprint else "تم تسليم سبرنت",
            [f"مهلة المراجعة: {contract.review_days} أيام عمل."] +
            ([f"• {i.text}" for i in sprint.acceptance_items]
             if sprint else [])),
        "sprint_accepted": (
            f"تم قبول السبرنت {sprint.seq}: {sprint_name(sprint)}"
            if sprint else "تم قبول سبرنت", ["شكرًا لاعتمادكم."]),
        "payment_due": (
            f"استحقت دفعة: {payment.title}" if payment
            else "استحقت دفعة",
            [f"المبلغ: {money_ar(payment.amount, contract.currency)}"]
            if payment else []),
        "weekly_progress": ("ملخص تقدم عقدكم", _summary_lines(contract)),
        "feedback_received": (
            f"استلمنا ملاحظاتكم على السبرنت {sprint.seq}"
            if sprint else "استلمنا ملاحظاتكم",
            ["سنعمل على الإصلاح وإعادة التسليم وفق الجدول."]),
    }
    if event_type not in specs:
        raise ContractError("نوع إيميل غير قابل للمعاينة")
    subject, lines = specs[event_type]
    return subject, lines, sprint, payment


def preview_contract_email(contract, event_type, sprint=None,
                           payment=None):
    subject, lines, sprint, payment = email_preview_spec(
        contract, event_type, sprint=sprint, payment=payment)
    html = render_contract_email(contract, event_type, subject, lines,
                                 sprint=sprint, payment=payment)
    return {"subject": subject, "html": html,
            "recipients": _recipients(contract)}


def send_test_contract_email(contract, event_type, user, sprint=None,
                             payment=None):
    """Safe test-send: ONLY to the acting user's own email, subject
    tagged [تجريبي]; writes no client email log and changes no state."""
    if not user or not (user.email or "").strip():
        raise ContractError("لا يوجد إيميل لحسابك لإرسال التجربة إليه")
    subject, lines, sprint, payment = email_preview_spec(
        contract, event_type, sprint=sprint, payment=payment)
    html = render_contract_email(contract, event_type, subject, lines,
                                 sprint=sprint, payment=payment)
    from app.services.email import send_email
    ok = send_email(user.email.strip(), f"[تجريبي] {subject}", html,
                    company_id=contract.company_id)
    return {"sent_to": user.email.strip(), "ok": bool(ok),
            "subject": f"[تجريبي] {subject}"}


def notify_client(contract, event_type, subject, lines, sprint=None,
                  payment=None, cta_url=None, cta_label=None,
                  attachments=None):
    """Send + log. Status sent/log_only/failed — send_email's True is
    not proof of delivery in log-only mode. Company test mode
    (MARSOUD-CONTRACTS-SUITE-01) redirects to the contract creator
    with a [تجريبي] tag and logs status 'test' — client never gets it."""
    if not contract.notify_client:
        return []
    recipients = _recipients(contract)
    if not recipients:
        return []
    from app.services.email import send_email
    html = render_contract_email(
        contract, event_type, subject, lines, sprint=sprint,
        payment=payment, cta_url=cta_url, cta_label=cta_label)
    company = contract.company
    test_mode = bool(company and getattr(
        company, "contract_email_test_mode", False))
    will_send = _smtp_will_send(contract.company_id)
    logs = []
    if test_mode:
        creator = contract.created_by_id and db.session.get(
            __import__("app.models", fromlist=["User"]).User,
            contract.created_by_id)
        target = (creator.email.strip()
                  if creator and creator.email else None)
        if target:
            ok = send_email(target, f"[تجريبي] {subject}", html,
                            attachments=attachments,
                            company_id=contract.company_id)
            status = "test" if ok else "failed"
        else:
            ok, target, status = False, recipients[0], "log_only"
        log = ContractEmailLog(
            company_id=contract.company_id, contract_id=contract.id,
            sprint_id=sprint.id if sprint else None,
            event_type=event_type, recipient=target,
            subject=f"[تجريبي] {subject}", status=status,
            error=("وضع التجربة: لم يُرسل للعميل "
                   f"({', '.join(recipients)})"))
        db.session.add(log)
        logs.append(log)
        db.session.flush()
        return logs
    for rcpt in recipients:
        ok = send_email(rcpt, subject, html, attachments=attachments,
                        company_id=contract.company_id)
        status = "sent" if (ok and will_send) else (
            "log_only" if ok else "failed")
        log = ContractEmailLog(
            company_id=contract.company_id, contract_id=contract.id,
            sprint_id=sprint.id if sprint else None, event_type=event_type,
            recipient=rcpt, subject=subject, status=status,
            error=None if ok else "send_email returned False")
        db.session.add(log)
        logs.append(log)
    db.session.flush()
    return logs


# ─── Cron reminders ───────────────────────────────────────────────────
def process_contract_reminders(today=None):
    """Review-deadline reminders (1 business day before + overdue) and
    fixed-date payment dues. Dedup via contract_reminders_sent."""
    sent = 0
    deliveries = (ContractDelivery.query
                  .filter_by(status=DeliveryStatus.IN_REVIEW).all())
    for d in deliveries:
        contract = d.sprint.contract
        if contract.deleted_at or contract.status != ContractStatus.ACTIVE:
            continue
        rest = _rest(contract)
        today_c = today or today_in_company_tz(contract.company)
        if not d.review_deadline:
            continue
        left = business_days_between(today_c, d.review_deadline, rest)
        kind = None
        if left == 1:
            kind = "review_reminder_1d"
        elif left < 0:
            kind = "review_overdue"
        if not kind:
            continue
        exists = ContractReminderSent.query.filter_by(
            delivery_id=d.id, kind=kind, threshold=str(d.review_deadline)
        ).first()
        if exists:
            continue
        subject = (f"تذكير: مهلة مراجعة السبرنت {d.sprint.seq} تنتهي "
                   f"{d.review_deadline}" if kind.endswith("1d")
                   else f"تجاوزت مهلة مراجعة السبرنت {d.sprint.seq} "
                        f"({d.review_deadline})")
        logs = notify_client(contract, kind, subject,
                             [f"مهلة المراجعة: {d.review_deadline}"],
                             sprint=d.sprint)
        if logs and all(l.status != "failed" for l in logs):
            db.session.add(ContractReminderSent(
                company_id=contract.company_id, contract_id=contract.id,
                delivery_id=d.id, kind=kind,
                threshold=str(d.review_deadline)))
            sent += 1
    # Implicit acceptance: review deadline + 3 business days grace
    # after the overdue reminder, with no client reply, accepts the
    # sprint for schedule/payment purposes (not deemed conformity)
    # and makes linked on_acceptance payments due automatically.
    for d in list(deliveries):
        contract = d.sprint.contract
        if contract.deleted_at or contract.status != ContractStatus.ACTIVE:
            continue
        if d.sprint.status != SprintStatus.IN_REVIEW or not d.review_deadline:
            continue
        rest = _rest(contract)
        today_c = today or today_in_company_tz(contract.company)
        implicit_on = add_business_days(d.review_deadline, 3, rest)
        if today_c <= implicit_on:
            continue
        log_event(contract, "sprint_implicitly_accepted",
                  f"انقضت مهلة مراجعة «{d.sprint.title}» ({d.review_deadline}) "
                  f"و3 أيام عمل بعد التذكير دون رد؛ قُبل ضمنيًا لأغراض "
                  f"الجدول والدفع دون إقرار بالمطابقة.",
                  sprint=d.sprint, actor="system",
                  cause="implicit_acceptance")
        accept_sprint(contract, d.sprint, notify=False,
                      accepted_by="implicit")
        notify_client(contract, "sprint_accepted",
                      f"تم قبول السبرنت {d.sprint.seq}: "
                      f"{sprint_name(d.sprint)}",
                      ["انقضت مهلة المراجعة ومهلة التذكير دون ملاحظات، "
                       "فاستحقت الدفعة المرتبطة وفق العقد."],
                      sprint=d.sprint,
                      attachments=minute_attachment(contract, d.sprint))
        sent += 1
    # Fixed-date payments becoming due (+ invoice generation).
    for p in ContractPayment.query.filter_by(
            status=PaymentStatus.SCHEDULED, trigger="fixed_date").all():
        contract = p.contract
        if contract.deleted_at or contract.status != ContractStatus.ACTIVE:
            continue
        today_c = today or today_in_company_tz(contract.company)
        if p.due_date and p.due_date <= today_c:
            mark_payment_due(contract, p, today_c, reason="حلّ تاريخها",
                             sprint=p.sprint)
            sent += 1
    # Mirror invoice settlement (paid/partial/overdue/void) + internal
    # alerts (late sprint, payment near/overdue, review ending).
    alerts = 0
    for contract in Contract.query.filter(
            Contract.deleted_at.is_(None),
            Contract.status == ContractStatus.ACTIVE).all():
        today_c = today or today_in_company_tz(contract.company)
        for p in contract.payments:
            if p.invoice_id:
                sync_payment_invoice_status(contract, p)
        alerts += _internal_alerts(contract, today_c)
    db.session.commit()
    return {"contract_reminders_sent": sent,
            "contract_internal_alerts": alerts}


def progress_pdf(contract):
    """Weekly progress PDF via the existing WeasyPrint pipeline;
    returns bytes or None when PDF rendering is unavailable."""
    try:
        from app.services.export import (_weasyprint_render,
                                         _company_logo_data_uri)
        ctx = _email_context(contract, "weekly_progress")
        return _weasyprint_render(
            "pdfs/contract_progress.html", contract=contract,
            company_logo_data_uri=_company_logo_data_uri(contract.company),
            **ctx)
    except Exception:
        return None


def weekly_progress_digest(contract):
    lines = []
    for s in _ordered_sprints(contract):
        pct, done, total = sprint_progress(s)
        lines.append(f"• {s.title}: {s.status.label_ar} — إنجاز داخلي "
                     f"{pct}% ({done}/{total}) — التسليم المتوقع "
                     f"{s.forecast_end or '—'}")
    lines.append(ball_in_court(contract)["label"])
    pdf = progress_pdf(contract)
    if pdf is not None and hasattr(pdf, "getvalue"):
        pdf = pdf.getvalue()
    attachments = ([(f"contract-{contract.id}-progress.pdf", pdf,
                     "application/pdf")] if pdf else None)
    return notify_client(contract, "weekly_progress",
                         "ملخص تقدم عقدكم", lines,
                         attachments=attachments)


# ─── MARSOUD-CONTRACTS-UX-01: scheduling, payments/invoices, portal ──
def schedule_sprint_tasks(sprint, start=None):
    """Align internal task dates with the sprint window. Future
    start_date keeps tasks out of daily lists until the sprint starts
    (Task.is_scheduled). Done tasks are never touched."""
    if not sprint.milestone_id:
        return 0
    start = start or sprint.forecast_start or sprint.baseline_start
    end = sprint.forecast_end or sprint.baseline_end
    n = 0
    for t in Task.query.filter_by(milestone_id=sprint.milestone_id).filter(
            Task.archived_at.is_(None)).all():
        if t.status == TaskStatus.DONE:
            continue
        if start:
            t.start_date = start
        if end:
            t.deadline = end
        n += 1
    return n


def payment_sprints(payment):
    linked = [link.sprint for link in payment.sprint_links if link.sprint]
    if linked:
        return sorted(linked, key=lambda s: s.seq)
    return [payment.sprint] if payment.sprint else []


def link_payment_sprints(contract, payment, sprint_ids):
    """Replace the payment's sprint links (company-scoped)."""
    valid = {s.id: s for s in contract.sprints}
    chosen = [valid[i] for i in dict.fromkeys(sprint_ids or []) if i in valid]
    for link in list(payment.sprint_links):
        db.session.delete(link)
    db.session.flush()
    for s in chosen:
        db.session.add(ContractPaymentSprint(
            company_id=contract.company_id, payment_id=payment.id,
            sprint_id=s.id, created_by_id=contract.created_by_id))
    payment.sprint_id = chosen[-1].id if chosen else None
    db.session.flush()
    return chosen


def payment_terms_days(contract):
    if contract.payment_terms_business_days:
        return contract.payment_terms_business_days
    company = contract.company
    return (company.contract_payment_terms_business_days
            if company and company.contract_payment_terms_business_days
            else 5)



# ─── MARSOUD-CONTRACTS-GUARD-01: manual-action guard + automation ───
def payment_trigger_met(contract, payment, today=None):
    """(met, warning_ar) — has the payment's natural trigger fired?
    on_acceptance: every linked sprint accepted (contract rule);
    on_delivery: every linked sprint delivered/in review/accepted;
    fixed_date: its date arrived (signing payment: contract active)."""
    today = today or today_in_company_tz(contract.company)
    linked = payment_sprints(payment)
    if payment.trigger == "on_acceptance":
        if linked and all(x.status == SprintStatus.ACCEPTED for x in linked):
            return True, ""
        pending = [str(x.seq) for x in linked
                   if x.status != SprintStatus.ACCEPTED]
        return False, ("السبرنت لم يُقبل بعد" if len(pending) == 1 else
                       "لم تُقبل كل السبرنتات المرتبطة بعد") + \
            (f" (المتبقي: {' + '.join(pending)})" if pending else "")
    if payment.trigger == "on_delivery":
        if linked and all(x.status in (SprintStatus.IN_REVIEW,
                                       SprintStatus.ACCEPTED)
                          for x in linked):
            return True, ""
        return False, "لم تُسلَّم كل السبرنتات المرتبطة بعد"
    if payment.trigger == "fixed_date":
        if payment.due_date and payment.due_date <= today:
            return True, ""
        if payment.due_date is None and contract.status == ContractStatus.ACTIVE:
            return True, ""
        return False, f"لم يحلّ تاريخ الاستحقاق بعد ({payment.due_date or '—'})"
    return False, "محفز استحقاق غير معروف"


def payment_auto_label(payment):
    return {"on_acceptance": "تلقائي عند القبول",
            "on_delivery": "تلقائي عند التسليم",
            "fixed_date": "تلقائي عند حلول التاريخ"}.get(
                payment.trigger, "تلقائي عند تحقق المحفز")


def payment_origin(contract, payment):
    """Last due/status change origin for the payments tab badge:
    automatic (event-driven) vs manual (guarded override), with the
    recorded reason and date. Falls back to summary matching for
    events logged before meta carried payment_id."""
    for e in sorted(contract.events, key=lambda x: x.id or 0, reverse=True):
        meta = e.meta or {}
        if meta.get("payment_id") == payment.id and e.event_type in (
                "payment_due", "payment_status", "payment_reverted",
                "payment_invoiced", "invoice_issued",
                "payment_invoice_sync", "invoice_voided"):
            origin = meta.get("origin") or "automatic"
            return {"origin": origin,
                    "label": "يدوي" if origin == "manual" else "تلقائي",
                    "reason": meta.get("reason") or e.summary,
                    "at": e.occurred_at}
        if (e.event_type in ("payment_due", "payment_status")
                and payment.title in (e.summary or "")):
            manual = "يدوي" in e.summary or e.event_type == "payment_status"
            return {"origin": "manual" if manual else "automatic",
                    "label": "يدوي" if manual else "تلقائي",
                    "reason": e.summary, "at": e.occurred_at}
    return {"origin": None, "label": payment_auto_label(payment),
            "reason": "لم تستحق بعد — ستستحق تلقائيًا عند تحقق محفزها",
            "at": None}


def manual_payment_status(contract, payment, target, confirm=False,
                          reason=""):
    """Guarded manual status change. Server-side: no silent one-click
    external/financial effect — confirm always, reason mandatory for
    due-before-trigger / paid / waived."""
    reason = (reason or "").strip()
    if target == PaymentStatus.SCHEDULED:
        return revert_payment(contract, payment, confirm=confirm,
                              reason=reason)
    if not confirm:
        raise ContractError(
            "إجراء يدوي يحتاج تأكيدًا صريحًا قبل التنفيذ")
    if target == PaymentStatus.DUE:
        met, warning = payment_trigger_met(contract, payment)
        if not met and not reason:
            raise ContractError(
                f"{warning} — الاستحقاق اليدوي قبل تحقق المحفز يحتاج "
                f"سببًا موثقًا")
        return mark_payment_due(
            contract, payment, today_in_company_tz(contract.company),
            reason=("استحقاق يدوي" + (f": {reason}" if reason else "")),
            sprint=payment.sprint, origin="manual",
            override_reason=reason or None)
    if target in (PaymentStatus.PAID, PaymentStatus.WAIVED):
        if not reason:
            raise ContractError(
                "تغيير حالة الدفعة يدويًا لمدفوعة/معفاة يحتاج سببًا موثقًا")
        payment.status = target
        if target == PaymentStatus.PAID:
            payment.paid_at = datetime.utcnow()
        log_event(contract, "payment_status",
                  f"دفعة «{payment.title}» أصبحت {target.label_ar} "
                  f"يدويًا: {reason}.", sprint=payment.sprint,
                  meta={"payment_id": payment.id, "origin": "manual",
                        "reason": reason})
        db.session.flush()
        return payment
    raise ContractError("حالة دفعة يدوية غير مسموحة من هنا")


def revert_payment(contract, payment, confirm=False, reason=""):
    """Safe undo for a payment made due by mistake: back to scheduled
    and its unposted draft invoice cancelled. Posted/paid invoices
    are never touched."""
    from app.models import InvoiceStatus
    reason = (reason or "").strip()
    if not confirm:
        raise ContractError("التراجع عن استحقاق دفعة يحتاج تأكيدًا صريحًا")
    if payment.status == PaymentStatus.SCHEDULED:
        raise ContractError("الدفعة مجدولة أصلًا")
    invoice = payment.invoice
    if invoice is not None and invoice.status != InvoiceStatus.DRAFT:
        raise ContractError(
            f"لا يمكن التراجع: فاتورة {invoice.number} مرحّلة/مصدرة "
            f"({invoice.status.value}) — عالجها محاسبيًا أولًا")
    if payment.status in (PaymentStatus.PAID, PaymentStatus.PARTIALLY_PAID):
        raise ContractError("لا يمكن التراجع عن دفعة مسددة")
    inv_no = invoice.number if invoice else None
    if invoice is not None:
        invoice.status = InvoiceStatus.CANCELLED
    payment.invoice_id = None
    payment.invoiced_at = None
    payment.due_date = (payment.due_date
                        if payment.trigger == "fixed_date" else None)
    payment.status = PaymentStatus.SCHEDULED
    payment.paid_at = None
    log_event(contract, "payment_reverted",
              f"أُعيدت دفعة «{payment.title}» إلى مجدولة"
              + (f" وأُلغيت فاتورتها المسودة {inv_no}" if inv_no else "")
              + (f" — السبب: {reason}." if reason else "."),
              sprint=payment.sprint,
              meta={"payment_id": payment.id, "origin": "manual",
                    "reason": reason or "تراجع يدوي"})
    db.session.flush()
    return payment


def mark_payment_due(contract, payment, on_date, reason="", sprint=None,
                     origin="automatic", override_reason=None):
    """Due transition + invoice generation (draft by default; see
    invoice_mode). Idempotent: only a SCHEDULED payment transitions,
    so the due email/invoice fire exactly once. Manual origin before
    the natural trigger requires a documented override reason."""
    if payment.status != PaymentStatus.SCHEDULED:
        return payment
    if origin == "manual":
        met, warning = payment_trigger_met(contract, payment, today=on_date)
        if not met and not (override_reason or "").strip():
            raise ContractError(
                f"{warning} — الاستحقاق اليدوي قبل تحقق المحفز يحتاج "
                f"سببًا موثقًا")
    payment.status = PaymentStatus.DUE
    payment.due_date = on_date
    log_event(contract, "payment_due",
              f"استحقت دفعة «{payment.title}»"
              + (f" — {reason}." if reason else "."),
              sprint=sprint or payment.sprint,
              meta={"payment_id": payment.id, "origin": origin,
                    "reason": reason})
    invoice = generate_invoice_for_payment(contract, payment,
                                              origin=origin, reason=reason)
    lines = [f"المبلغ: {money_ar(payment.amount, contract.currency)}"]
    if invoice is not None:
        lines.append(f"الفاتورة: {invoice.number} — تستحق السداد بحلول "
                     f"{invoice.due_date} ({payment_terms_days(contract)} "
                     f"أيام عمل من الإصدار).")
    notify_client(contract, "payment_due",
                  f"استحقت دفعة: {payment.title}", lines,
                  sprint=sprint or payment.sprint, payment=payment)
    return payment


def generate_invoice_for_payment(contract, payment, actor_id=None,
                                 origin="automatic", reason=""):
    """Create the real invoice for a due payment. One ACTIVE invoice
    per payment: re-calls return the existing one. Default mode is a
    DRAFT awaiting human accounting issue (posting to the ledger and
    tax treatment stay a deliberate act); contract.invoice_mode=
    'auto_send' posts + emails the PDF immediately. Tax rate is 0 so
    the invoice total equals the agreed contract amount — the issuer
    adjusts tax on the draft if the contract is tax-exclusive."""
    from app.models import Invoice, InvoiceItem, InvoiceStatus
    if payment.invoice_id:
        existing = db.session.get(Invoice, payment.invoice_id)
        if existing and existing.status not in (
                InvoiceStatus.VOIDED, InvoiceStatus.CANCELLED):
            return existing
        payment.invoice_id = None
    today = today_in_company_tz(contract.company)
    from app.services.numbering import next_number
    linked = payment_sprints(payment)
    accepted = ", ".join(
        f"{s.title} (قُبل {s.accepted_at.date()})" if s.accepted_at
        else s.title for s in linked)
    desc = (f"{payment.title} — عقد «{contract.title}»"
            + (f" — السبرنتات: {accepted}" if accepted else ""))
    invoice = Invoice(
        company_id=contract.company_id,
        number=next_number(contract.company_id, "INVOICE"),
        customer_id=contract.customer_id, issue_date=today,
        due_date=add_business_days(today, payment_terms_days(contract),
                                   _rest(contract)),
        currency=(contract.currency or "SAR")[:3], tax_rate=0,
        status=InvoiceStatus.DRAFT, source="CONTRACT",
        notes=desc, created_by_id=actor_id or contract.created_by_id)
    db.session.add(invoice)
    db.session.flush()
    db.session.add(InvoiceItem(
        invoice_id=invoice.id, description=desc, quantity=1,
        unit_price=float(payment.amount or 0)))
    db.session.flush()
    invoice.recalc()
    payment.invoice_id = invoice.id
    payment.invoiced_at = datetime.utcnow()
    if payment.status == PaymentStatus.DUE:
        payment.status = PaymentStatus.INVOICED
    log_event(contract, "payment_invoiced",
              f"تولّدت فاتورة {invoice.number} لدفعة «{payment.title}» "
              f"({money_ar(payment.amount, contract.currency)})، استحقاق "
              f"{invoice.due_date}.", sprint=payment.sprint,
              meta={"invoice_id": invoice.id, "payment_id": payment.id,
                  "origin": origin, "reason": reason})
    db.session.flush()
    if (contract.invoice_mode or "draft") == "auto_send":
        issue_payment_invoice(contract, payment, actor_id=actor_id)
    return invoice


def issue_payment_invoice(contract, payment, actor_id=None, send_email=True):
    """Human issue step: post draft to ledger (existing invoicing
    service) + email the PDF via the existing invoice email."""
    from app.models import InvoiceStatus
    invoice = payment.invoice
    if invoice is None:
        invoice = generate_invoice_for_payment(contract, payment, actor_id)
    if invoice.status == InvoiceStatus.DRAFT:
        from app.services.invoicing import post_invoice_to_ledger
        invoice.status = InvoiceStatus.SENT
        post_invoice_to_ledger(
            invoice, created_by=actor_id or contract.created_by_id)
        log_event(contract, "invoice_issued",
                  f"أُصدرت ورُحّلت فاتورة {invoice.number} لدفعة "
                  f"«{payment.title}».", sprint=payment.sprint,
                  meta={"invoice_id": invoice.id})
    if payment.status in (PaymentStatus.DUE, PaymentStatus.SCHEDULED):
        payment.status = PaymentStatus.INVOICED
    db.session.flush()
    if send_email:
        from app.services.invoicing import send_invoice_notification
        send_invoice_notification(invoice)
    return invoice


def sync_payment_invoice_status(contract, payment):
    """Mirror invoice settlement onto the contract payment."""
    from app.models import InvoiceStatus
    invoice = payment.invoice
    if invoice is None:
        return payment.status
    mapping = {
        InvoiceStatus.PAID: PaymentStatus.PAID,
        InvoiceStatus.PARTIALLY_PAID: PaymentStatus.PARTIALLY_PAID,
        InvoiceStatus.OVERDUE: PaymentStatus.OVERDUE,
        InvoiceStatus.SENT: PaymentStatus.INVOICED,
        InvoiceStatus.DRAFT: PaymentStatus.INVOICED,
    }
    if invoice.status in (InvoiceStatus.VOIDED, InvoiceStatus.CANCELLED):
        if payment.status != PaymentStatus.WAIVED:
            payment.status = PaymentStatus.DUE
            log_event(contract, "invoice_voided",
                      f"أُلغيت فاتورة {invoice.number}؛ عادت دفعة "
                      f"«{payment.title}» مستحقة بلا فاتورة.",
                      sprint=payment.sprint,
                      meta={"invoice_id": invoice.id})
            payment.invoice_id = None
            payment.invoiced_at = None
        return payment.status
    target = mapping.get(invoice.status)
    if target and payment.status != target \
            and payment.status != PaymentStatus.WAIVED:
        payment.status = target
        if target == PaymentStatus.PAID and not payment.paid_at:
            payment.paid_at = datetime.utcnow()
        log_event(contract, "payment_invoice_sync",
                  f"دفعة «{payment.title}» أصبحت {target.label_ar} "
                  f"تبعًا لفاتورة {invoice.number}.",
                  sprint=payment.sprint, meta={"invoice_id": invoice.id})
    return payment.status


def contract_progress(contract):
    """Overall % from internal tasks across sprints."""
    done = total = 0
    for s in _ordered_sprints(contract):
        _pct, d, t = sprint_progress(s)
        done += d
        total += t
    return (round(done * 100 / total) if total else 0), done, total


def timeline_rows(contract):
    """Visual timeline geometry (percent offsets) + delay flags."""
    sprints = _ordered_sprints(contract)
    starts = [s.baseline_start or s.forecast_start for s in sprints]
    ends = [s.forecast_end or s.baseline_end for s in sprints]
    starts = [d for d in starts if d]
    ends = [d for d in ends if d]
    if not starts or not ends:
        return []
    lo, hi = min(starts), max(ends)
    span = max((hi - lo).days, 1)
    today = today_in_company_tz(contract.company)
    rows = []
    for s in sprints:
        st = s.forecast_start or s.baseline_start
        en = s.forecast_end or s.baseline_end
        if not st or not en:
            continue
        delay = 0
        if s.baseline_end and en > s.baseline_end:
            delay = business_days_between(s.baseline_end, en, _rest(contract))
        rows.append({
            "sprint": s,
            "offset_pct": round((st - lo).days * 100 / span, 1),
            "width_pct": max(round((en - st).days * 100 / span, 1), 2),
            "delay_days": delay,
            "late": bool(s.status in (SprintStatus.PLANNED,
                                      SprintStatus.IN_PROGRESS,
                                      SprintStatus.REWORK)
                         and en < today),
        })
    return rows


def next_action(contract):
    """One clear next step for the contract page header."""
    if contract.status == ContractStatus.DRAFT:
        return {"label": "فعّل العقد لتثبيت الجدول الأساسي",
                "kind": "activate"}
    for s in _ordered_sprints(contract):
        if s.status == SprintStatus.PLANNED:
            return {"label": f"ابدأ «{s.title}»", "kind": "start",
                    "sprint": s}
        if s.status in (SprintStatus.IN_PROGRESS, SprintStatus.REWORK):
            return {"label": f"سلّم «{s.title}» للعميل", "kind": "deliver",
                    "sprint": s}
        if s.status == SprintStatus.IN_REVIEW:
            d = _open_delivery(s)
            return {"label": f"بانتظار مراجعة العميل لـ«{s.title}»"
                             + (f" حتى {d.review_deadline}"
                                if d and d.review_deadline else ""),
                    "kind": "wait", "sprint": s}
    due = next_due_payment(contract)
    if due and due.status in (PaymentStatus.DUE, PaymentStatus.OVERDUE):
        return {"label": f"حصّل دفعة «{due.title}»", "kind": "collect",
                "payment": due}
    return {"label": "لا إجراء معلق", "kind": "none"}


# ─── Client portal tokens ─────────────────────────────────────────────
def create_portal_token(contract, label=None, days=90, actor_id=None):
    """Returns (row, raw_token); only the hash is stored."""
    import hashlib
    import secrets
    raw = secrets.token_urlsafe(32)
    row = ContractPortalToken(
        company_id=contract.company_id, contract_id=contract.id,
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        label=label, created_by_id=actor_id or contract.created_by_id,
        expires_at=(datetime.utcnow() + timedelta(days=days)
                    if days else None))
    db.session.add(row)
    db.session.flush()
    log_event(contract, "portal_link_created",
              "أُنشئ رابط بوابة عميل" + (f" ({label})" if label else "")
              + f" صالح {days} يومًا." if days else "أُنشئ رابط بوابة عميل.")
    return row, raw


def resolve_portal_token(raw):
    import hashlib
    if not raw:
        return None
    row = ContractPortalToken.query.filter_by(
        token_hash=hashlib.sha256(raw.encode()).hexdigest()).first()
    if row is None or not row.is_active:
        return None
    contract = row.contract
    if contract is None or contract.deleted_at is not None \
            or contract.company_id != row.company_id:
        return None
    row.last_used_at = datetime.utcnow()
    return row


def portal_url(contract):
    """CTA link for client emails, if an active token + SITE_URL."""
    try:
        from flask import current_app, url_for
        base = (current_app.config.get("SITE_URL") or "").rstrip("/")
        if not base:
            return None
        # Raw tokens are never stored, so email CTAs can only point at
        # a link the operator created and shared; we surface the
        # portal root hint only when a token exists.
        active = any(t.is_active for t in ContractPortalToken.query
                     .filter_by(contract_id=contract.id).all())
        return base + "/contracts/portal/" if active else None
    except Exception:
        return None


def _alert_recipients(contract):
    """Contract creator + company owners/admins (in-app bell)."""
    from app.models.user import user_companies
    ids = set()
    if contract.created_by_id:
        ids.add(contract.created_by_id)
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == contract.company_id,
            user_companies.c.role.in_(("owner", "admin", "ceo",
                                      "project_manager")))).fetchall()
    ids.update(r.user_id for r in rows)
    return sorted(ids)


def _internal_alert(contract, kind, threshold, title, body,
                    sprint=None, payment=None):
    key = f"{contract.id}:{kind}:{threshold}"
    if ContractReminderSent.query.filter_by(dedupe_key=key).first():
        return 0
    # MARSOUD-PUSH-COMPLETE-01 — central entry (bell + push);
    # ContractReminderSent below stays the source-level dedup,
    # the emit dedupe key is belt-and-braces per recipient.
    from app.services.opsflow_extras import emit_notification
    for uid in _alert_recipients(contract):
        emit_notification(
            uid, company_id=contract.company_id,
            kind="CONTRACT_ALERT", title=title, body=body,
            link_url=f"/contracts/{contract.id}",
            dedupe_key=f"contract-alert:{key}:{uid}",
            commit=False)
    db.session.add(ContractReminderSent(
        company_id=contract.company_id, contract_id=contract.id,
        sprint_id=sprint.id if sprint else None,
        payment_id=payment.id if payment else None,
        kind=kind, threshold=str(threshold)[:40], dedupe_key=key))
    db.session.flush()
    return 1


def _internal_alerts(contract, today_c):
    n = 0
    rest = _rest(contract)
    for s in _ordered_sprints(contract):
        if (s.status in (SprintStatus.PLANNED, SprintStatus.IN_PROGRESS,
                         SprintStatus.REWORK)
                and s.forecast_end and s.forecast_end < today_c):
            n += _internal_alert(
                contract, "sprint_late", f"s{s.id}:{s.forecast_end}",
                f"سبرنت متأخر: {s.title}",
                f"عقد «{contract.title}» — كان متوقعًا {s.forecast_end}.",
                sprint=s)
        if s.status == SprintStatus.IN_REVIEW:
            d = _open_delivery(s)
            if d and d.review_deadline:
                left = business_days_between(today_c, d.review_deadline, rest)
                if left in (1, 0) or left < 0:
                    n += _internal_alert(
                        contract, "review_ending",
                        f"d{d.id}:{d.review_deadline}:{left}",
                        f"مراجعة عميل قربت تنتهي: {s.title}",
                        f"مهلة مراجعة «{s.title}» تنتهي "
                        f"{d.review_deadline}.", sprint=s)
    for p in contract.payments:
        inv = p.invoice
        due = inv.due_date if inv else p.due_date
        if p.status in (PaymentStatus.DUE, PaymentStatus.INVOICED,
                        PaymentStatus.PARTIALLY_PAID,
                        PaymentStatus.OVERDUE) and due:
            left = business_days_between(today_c, due, rest)
            if left <= 2:
                n += _internal_alert(
                    contract, "payment_due_soon", f"p{p.id}:{due}:{left}",
                    f"دفعة قربت/تأخرت: {p.title}",
                    f"{money_ar(p.amount, contract.currency)} — الاستحقاق {date_ar(due)}"
                    + (f" — فاتورة {inv.number}" if inv else ""),
                    payment=p)
    return n


# ─── MARSOUD-CONTRACTS-SUITE-01: dashboard / delay / minutes / templates
def expected_payment_date(contract, payment):
    """Best current estimate of when a payment falls due."""
    if payment.invoice and payment.invoice.due_date:
        return payment.invoice.due_date
    if payment.due_date:
        return payment.due_date
    linked = payment_sprints(payment)
    ends = [s.forecast_end or s.baseline_end for s in linked]
    ends = [d for d in ends if d]
    return max(ends) if ends else None


def contract_dashboard(company_id=None, contracts=None, today=None):
    """Aggregated contracts board (company or, for superadmin, all)."""
    if contracts is None:
        q = Contract.query.filter(Contract.deleted_at.is_(None))
        if company_id is not None:
            q = q.filter_by(company_id=company_id)
        contracts = q.order_by(Contract.created_at.desc()).all()
    # MARSOUD-PERF-WEB-NPLUS1-01 (Abdelhamid 2026-12-19) — the board
    # walks sprints/deliveries/payments(+links/invoice)/events/
    # change_requests/customer/company per contract. Eager-load the
    # whole page in a handful of selectin queries (populate_existing
    # so a caller-passed list is refreshed in place, order kept), and
    # batch sprint task progress into one conditional GROUP BY.
    # Company isolation is unchanged: rows come from the caller's
    # already-scoped list / the company filter above.
    if contracts:
        from sqlalchemy.orm import joinedload as _jl, selectinload as _sil
        _ids = [c.id for c in contracts]
        (Contract.query.options(
            _jl(Contract.customer), _jl(Contract.company),
            _jl(Contract.project),
            _sil(Contract.sprints).selectinload(ContractSprint.deliveries),
            _sil(Contract.payments).selectinload(
                ContractPayment.sprint_links)
                .joinedload(ContractPaymentSprint.sprint),
            _sil(Contract.payments).joinedload(ContractPayment.sprint),
            _sil(Contract.payments).joinedload(ContractPayment.invoice),
            _sil(Contract.events), _sil(Contract.change_requests))
         .filter(Contract.id.in_(_ids)).populate_existing().all())
        _milestone_ids = [sp.milestone_id for c in contracts
                          for sp in c.sprints if sp.milestone_id]
        _prog = {}
        if _milestone_ids:
            from sqlalchemy import case as _case, func as _func
            for _mid, _total, _done in (
                    db.session.query(
                        Task.milestone_id, _func.count(Task.id),
                        _func.coalesce(_func.sum(_case(
                            (Task.status == TaskStatus.DONE, 1),
                            else_=0)), 0))
                    .filter(Task.milestone_id.in_(_milestone_ids),
                            Task.archived_at.is_(None))
                    .group_by(Task.milestone_id).all()):
                _prog[_mid] = (int(_done or 0), int(_total or 0))
        for c in contracts:
            for sp in c.sprints:
                sp._prefetched_progress = _prog.get(
                    sp.milestone_id, (0, 0)) if sp.milestone_id else (0, 0)
                _open = [d for d in sp.deliveries if d.status in (
                    DeliveryStatus.IN_REVIEW,
                    DeliveryStatus.ISSUES_RECEIVED,
                    DeliveryStatus.IN_REWORK)]
                sp._prefetched_open_delivery = (
                    max(_open, key=lambda d: d.cycle_no or 0)
                    if _open else None)
    rows, upcoming, totals = [], [], {}
    stats = {"contracts": len(contracts), "active": 0, "waiting_client": 0,
             "waiting_us": 0, "overdue": 0, "due_payments": 0}
    for c in contracts:
        today_c = today or today_in_company_tz(c.company)
        resp = responsibility(c)
        pct, done, total = contract_progress(c)
        overdue_items = []
        for s in _ordered_sprints(c):
            if (s.status in (SprintStatus.PLANNED,
                             SprintStatus.IN_PROGRESS, SprintStatus.REWORK)
                    and s.forecast_end and s.forecast_end < today_c):
                overdue_items.append(f"سبرنت متأخر: {sprint_name(s)}")
            if s.status == SprintStatus.IN_REVIEW:
                d = _open_delivery(s)
                if d and d.review_deadline and d.review_deadline < today_c:
                    overdue_items.append(
                        f"مراجعة عميل متجاوزة: {sprint_name(s)}")
        for p in c.payments:
            exp = expected_payment_date(c, p)
            if p.status in (PaymentStatus.DUE, PaymentStatus.INVOICED,
                            PaymentStatus.PARTIALLY_PAID,
                            PaymentStatus.OVERDUE):
                stats["due_payments"] += 1
                if exp and exp < today_c and p.status != PaymentStatus.PAID:
                    overdue_items.append(f"دفعة متأخرة: {p.title}")
            if (p.status != PaymentStatus.PAID
                    and p.status != PaymentStatus.WAIVED and exp
                    and today_c <= exp <= today_c + timedelta(days=30)):
                upcoming.append({"contract": c, "payment": p, "date": exp,
                                 "amount": p.amount,
                                 "currency": c.currency})
                key = c.currency
                totals[key] = totals.get(key, Decimal("0")) + (
                    p.amount or Decimal("0"))
        if c.status == ContractStatus.ACTIVE:
            stats["active"] += 1
        if resp["holder"] == "client":
            stats["waiting_client"] += 1
        elif resp["holder"] == "us":
            stats["waiting_us"] += 1
        if overdue_items:
            stats["overdue"] += 1
        rows.append({"contract": c, "responsibility": resp, "pct": pct,
                     "done": done, "total": total,
                     "overdue_items": overdue_items,
                     "next_payment": next_due_payment(c),
                     "next_action": next_action(c),
                     "delay": delay_analysis(c)["totals"]})
    upcoming.sort(key=lambda r: (r["date"], r["payment"].id))
    # Prefetch marks are board-scoped only (see _open_delivery).
    for c in contracts:
        for sp in c.sprints:
            sp.__dict__.pop("_prefetched_progress", None)
            sp.__dict__.pop("_prefetched_open_delivery", None)
    return {"rows": rows, "upcoming": upcoming, "stats": stats,
            "upcoming_totals": totals}


DELAY_CAUSES_AR = {"us": "لدينا", "client": "مراجعة العميل",
                   "change_request": "طلبات تغيير", "rework": "إصلاحات"}


def delay_analysis(contract):
    """Delay days split by cause, per sprint and total, from the
    append-only event log + baseline/forecast. Unattributed forecast
    drift counts as ours (execution), never silently dropped."""
    per_sprint = {}
    for s in _ordered_sprints(contract):
        total_delay = 0
        if s.baseline_end and s.forecast_end and \
                s.forecast_end > s.baseline_end:
            total_delay = business_days_between(
                s.baseline_end, s.forecast_end, _rest(contract))
        per_sprint[s.id] = {"sprint": s, "us": 0, "client": 0,
                            "change_request": 0, "rework": 0,
                            "total": total_delay}
    cause_map = {"client_review_overdue": "client",
                 "change_request": "change_request",
                 "rework": "rework"}
    for e in contract.events:
        days = e.days_impact or 0
        if not days:
            continue
        bucket = cause_map.get(e.cause or "")
        if bucket is None:
            continue
        target = per_sprint.get(e.sprint_id)
        if target is None:
            # contract-level event: attribute to first unfinished sprint
            target = next((r for r in per_sprint.values()
                           if r["sprint"].status != SprintStatus.ACCEPTED),
                          None)
        if target is not None:
            target[bucket] += days
    totals = {"us": 0, "client": 0, "change_request": 0, "rework": 0,
              "total": 0}
    for row in per_sprint.values():
        attributed = row["client"] + row["change_request"] + row["rework"]
        row["us"] = max(row["total"] - attributed, 0)
        # If attributed exceeds forecast drift (e.g. absorbed), keep
        # the honest attributed total.
        row["total"] = max(row["total"], attributed + row["us"])
        for k in totals:
            totals[k] += row[k]
    max_total = max([r["total"] for r in per_sprint.values()] + [1])
    return {"rows": list(per_sprint.values()), "totals": totals,
            "causes_ar": DELAY_CAUSES_AR, "max_total": max_total}


def _next_minute_number(company_id):
    n = AcceptanceMinute.query.filter_by(company_id=company_id).count()
    while True:
        n += 1
        number = f"ACC-{n:04d}"
        if not AcceptanceMinute.query.filter_by(
                company_id=company_id, number=number).first():
            return number


def generate_acceptance_minute(contract, sprint=None, kind="explicit"):
    """Idempotent per (contract, sprint, kind-group). Snapshot freezes
    acceptance items + linked payment state at acceptance time."""
    if sprint is not None:
        existing = AcceptanceMinute.query.filter_by(
            contract_id=contract.id, sprint_id=sprint.id).first()
        if existing:
            return existing
    else:
        existing = AcceptanceMinute.query.filter_by(
            contract_id=contract.id, kind="contract").first()
        if existing:
            return existing
    linked_payments = []
    for p in contract.payments:
        linked = payment_sprints(p)
        if sprint is None or sprint.id in [x.id for x in linked]:
            linked_payments.append({
                "title": p.title, "amount": str(p.amount or 0),
                "status": p.status.label_ar,
                "invoice": p.invoice.number if p.invoice else None,
                "due_date": str(expected_payment_date(contract, p) or "")})
    items = ([{"text": i.text, "is_met": bool(i.is_met)}
              for i in sprint.acceptance_items] if sprint else [
        {"text": f"{sprint_name(s)}: {i.text}", "is_met": bool(i.is_met)}
        for s in _ordered_sprints(contract)
        for i in s.acceptance_items])
    snapshot = {
        "contract_title": contract.title,
        "contract_number": contract.contract_number,
        "customer": contract.customer.name if contract.customer else None,
        "sprint_seq": sprint.seq if sprint else None,
        "sprint_title": sprint_name(sprint) if sprint else None,
        "currency": contract.currency,
        "value": str(contract.adjusted_value or 0),
        "acceptance_items": items,
        "payments": linked_payments,
        "kind": kind,
    }
    minute = AcceptanceMinute(
        company_id=contract.company_id, contract_id=contract.id,
        sprint_id=sprint.id if sprint else None,
        payment_id=None, number=_next_minute_number(contract.company_id),
        kind=kind, accepted_at=(sprint.accepted_at if sprint
                                and sprint.accepted_at
                                else datetime.utcnow()),
        snapshot=snapshot, created_by_id=contract.created_by_id)
    db.session.add(minute)
    db.session.flush()
    log_event(contract,
              "acceptance_minute",
              f"صدر محضر {'استحقاق' if kind == 'implicit' else 'قبول'} "
              f"{minute.number}"
              + (f" لسبرنت «{sprint.title}»." if sprint
                 else " للعقد كاملًا."),
              sprint=sprint, actor="system",
              meta={"minute_id": minute.id, "number": minute.number,
                    "kind": kind})
    db.session.flush()
    return minute


def minute_pdf(minute):
    try:
        from app.services.export import (_weasyprint_render,
                                         _company_logo_data_uri)
        contract = minute.contract
        return _weasyprint_render(
            "pdfs/acceptance_minute.html", contract=contract,
            minute=minute, snapshot=minute.snapshot or {},
            money_ar=money_ar,
            company_logo_data_uri=_company_logo_data_uri(contract.company))
    except Exception:
        return None


def minute_attachment(contract, sprint):
    minute = AcceptanceMinute.query.filter_by(
        contract_id=contract.id,
        sprint_id=sprint.id if sprint else None).first()
    if not minute:
        return None
    pdf = minute_pdf(minute)
    if pdf is not None and hasattr(pdf, "getvalue"):
        pdf = pdf.getvalue()
    if not pdf:
        return None
    return [(f"acceptance-minute-{minute.number}.pdf", pdf,
             "application/pdf")]


def save_contract_as_template(contract, name, description=None,
                              include_tasks=True, actor_id=None):
    """Relative structure only — no customer/notify/document data."""
    value = contract.adjusted_value or Decimal("0")
    sprints_payload = []
    for s in _ordered_sprints(contract):
        tasks = []
        if include_tasks and s.milestone_id:
            tasks = [{"title": t.title,
                      "task_type": getattr(t, "task_type", None) or "task",
                      "description": t.description}
                     for t in Task.query.filter_by(
                         milestone_id=s.milestone_id)
                     .filter(Task.archived_at.is_(None))
                     .order_by(Task.created_at).all()]
        sprints_payload.append({
            "seq": s.seq, "title": s.title, "goal": s.goal,
            "duration_days": s.duration_days,
            "acceptance_items": [i.text for i in s.acceptance_items],
            "tasks": tasks})
    payments_payload = []
    for p in contract.payments:
        percent = None
        if p.percent:
            percent = str(p.percent)
        elif value:
            percent = str((Decimal(str(p.amount or 0)) * 100 / value)
                          .quantize(Decimal("0.01")))
        offset = None
        if p.trigger == "fixed_date" and p.due_date:
            offset = (p.due_date - contract.start_date).days
        payments_payload.append({
            "title": p.title, "percent": percent,
            "trigger": p.trigger,
            "sprint_seqs": [x.seq for x in payment_sprints(p)],
            "due_offset_days": offset})
    payload = {
        "review_days": contract.review_days,
        "rereview_days": contract.rereview_days,
        "invoice_mode": contract.invoice_mode,
        "payment_terms_business_days":
            contract.payment_terms_business_days,
        "sprints": sprints_payload, "payments": payments_payload}
    tpl = ContractTemplate(
        company_id=contract.company_id, name=name.strip()[:200],
        description=description, payload=payload,
        source_contract_id=contract.id,
        created_by_id=actor_id or contract.created_by_id)
    db.session.add(tpl)
    db.session.flush()
    return tpl


def create_contract_from_template(template, *, customer, title, value,
                                  currency, start_date, actor_id=None):
    """Proportional amounts from percents; dates relative to start."""
    if template.deleted_at is not None or not template.is_active:
        raise ContractError("القالب غير مفعّل")
    if customer.company_id != template.company_id:
        raise ContractError("العميل ليس من شركة القالب")
    payload = template.payload or {}
    value = Decimal(str(value or 0))
    c = Contract(
        company_id=template.company_id, customer_id=customer.id,
        title=title.strip()[:200], value=value, currency=currency,
        start_date=start_date,
        review_days=payload.get("review_days") or 5,
        rereview_days=payload.get("rereview_days") or 3,
        invoice_mode=payload.get("invoice_mode") or "draft",
        payment_terms_business_days=payload.get(
            "payment_terms_business_days"),
        created_by_id=actor_id)
    db.session.add(c)
    db.session.flush()
    ensure_project(c, actor_id)
    sprint_by_seq = {}
    for sp in payload.get("sprints", []):
        s = ContractSprint(
            company_id=c.company_id, contract_id=c.id,
            seq=sp.get("seq") or len(sprint_by_seq) + 1,
            title=sp.get("title") or "سبرنت", goal=sp.get("goal"),
            duration_days=sp.get("duration_days") or 5,
            created_by_id=actor_id)
        db.session.add(s)
        db.session.flush()
        sprint_by_seq[s.seq] = s
        for i, text in enumerate(sp.get("acceptance_items", []), 1):
            db.session.add(SprintAcceptanceItem(
                company_id=c.company_id, sprint_id=s.id, seq=i,
                text=text, created_by_id=actor_id))
        if sp.get("tasks"):
            ensure_milestone(c, s)
            for t in sp["tasks"]:
                db.session.add(Task(
                    company_id=c.company_id, title=t.get("title") or "مهمة",
                    description=t.get("description"),
                    project_id=c.project_id, milestone_id=s.milestone_id,
                    assigned_to_id=actor_id,
                    task_type=t.get("task_type") or "task"))
    for pp in payload.get("payments", []):
        percent = Decimal(str(pp.get("percent") or 0))
        amount = (value * percent / 100).quantize(Decimal("0.01"))
        due = None
        if pp.get("trigger") == "fixed_date" and \
                pp.get("due_offset_days") is not None:
            due = start_date + timedelta(days=int(pp["due_offset_days"]))
        p = ContractPayment(
            company_id=c.company_id, contract_id=c.id,
            title=pp.get("title") or "دفعة", percent=percent or None,
            amount=amount, trigger=pp.get("trigger") or "on_acceptance",
            due_date=due, created_by_id=actor_id)
        db.session.add(p)
        db.session.flush()
        link_payment_sprints(c, p, [sprint_by_seq[seq].id
                                    for seq in pp.get("sprint_seqs", [])
                                    if seq in sprint_by_seq])
    log_event(c, "contract_created",
              f"أُنشئ عقد «{c.title}» من قالب «{template.name}».")
    db.session.flush()
    return c


# ─── MARSOUD-CONTRACTS-DIGEST-01: internal morning digest ────────────
DIGEST_DEFAULT_ROLES = ("owner", "admin", "ceo", "project_manager")


def digest_roles(company):
    raw = getattr(company, "contract_digest_roles", None) or ""
    roles = [r.strip() for r in raw.split(",") if r.strip()]
    return roles or list(DIGEST_DEFAULT_ROLES)


def digest_weekdays(company):
    """Configured weekdays, or company workdays when unset."""
    raw = (getattr(company, "contract_digest_weekdays", None) or "").strip()
    if raw:
        try:
            return {int(x) for x in raw.split(",") if x.strip() != ""}
        except ValueError:
            pass
    rest = getattr(company, "rest_weekdays", {4, 5}) or {4, 5}
    return {d for d in range(7) if d not in rest}


def digest_recipients(company):
    """Active company members in the configured roles, with emails.
    Internal only — never the client."""
    from app.models import User
    from app.models.user import user_companies
    roles = digest_roles(company)
    if getattr(company, "contract_email_test_mode", False):
        roles = ["owner"]
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == company.id,
            user_companies.c.role.in_(tuple(roles)))).fetchall()
    ids = sorted({r.user_id for r in rows})
    users = User.query.filter(User.id.in_(ids)).all() if ids else []
    return [u for u in users
            if getattr(u, "is_active", True) and (u.email or "").strip()]


def build_morning_digest(company, today=None):
    """Read-only aggregation for the internal digest (no side effects,
    so preview is stateless)."""
    today = today or today_in_company_tz(company)
    board = contract_dashboard(company_id=company.id, today=today)
    overdue, waiting_client, decisions, progress = [], [], [], []
    for row in board["rows"]:
        c = row["contract"]
        if c.status != ContractStatus.ACTIVE:
            continue
        for item in row["overdue_items"]:
            overdue.append(f"«{c.title}»: {item}")
        resp = row["responsibility"]
        if resp["holder"] == "client":
            waiting_client.append(f"«{c.title}»: {resp['label']}")
        na = row["next_action"]
        if na and na.get("label"):
            decisions.append(f"«{c.title}»: {na['label']}")
        progress.append({
            "title": c.title, "pct": row["pct"],
            "done": row["done"], "total": row["total"],
            "responsibility": resp["label"]})
    due_today, due_soon = [], []
    for u in board["upcoming"]:
        line = (f"«{u['contract'].title}» — {u['payment'].title}: "
                f"{money_ar(u['amount'], u['currency'])} "
                f"({date_ar(u['date'])})")
        if u["date"] <= today:
            due_today.append(line)
        elif u["date"] <= today + timedelta(days=7):
            due_soon.append(line)
    return {
        "company": company, "today": today, "stats": board["stats"],
        "overdue": overdue, "due_today": due_today,
        "due_soon": due_soon, "waiting_client": waiting_client,
        "decisions": decisions, "progress": progress,
        "has_content": bool(progress),
    }


def render_contract_digest(company, today=None):
    data = build_morning_digest(company, today=today)
    test = bool(getattr(company, "contract_email_test_mode", False))
    subject = (f"{'[تجريبي] ' if test else ''}ملخص العقود الصباحي — "
               f"{company.name} — {date_ar(data['today'])}")
    try:
        html = render_template(
            "emails/contract_morning_digest.html",
            subject=subject, money_ar=money_ar, date_ar=date_ar, **data)
    except Exception:
        lines = [subject] + data["overdue"] + data["due_today"] \
            + data["waiting_client"]
        html = "<br>".join(lines)
    return subject, html, data


def preview_contract_digest(company):
    subject, html, data = render_contract_digest(company)
    return {"subject": subject, "html": html,
            "recipients": [u.email for u in digest_recipients(company)],
            "has_content": data["has_content"]}


def send_test_contract_digest(company, user):
    """Test-send to the acting user only; no dedupe row, no state."""
    if not (getattr(user, "email", "") or "").strip():
        raise ContractError("لا يوجد بريد للمستخدم الحالي")
    subject, html, _data = render_contract_digest(company)
    if not subject.startswith("[تجريبي]"):
        subject = "[تجريبي] " + subject
    from app.services.email import send_email
    ok = send_email(user.email, subject, html, company_id=company.id)
    return {"sent_to": user.email, "subject": subject, "ok": bool(ok)}


def process_contract_digests(now_local=None):
    """Cron entry: one internal digest per enabled company per local
    day, at/after the configured time on configured weekdays.
    Dedupe row is reserved first (unique company+date); log-only SMTP
    never marks a day sent, so a later tick can still deliver."""
    from app.models import Company, ContractDigestSent
    from app.services.time import now_in_company_tz
    from app.services.email import send_email
    out = {"sent": 0, "skipped": 0, "failed": 0}
    companies = Company.query.filter(
        Company.is_active.is_(True),
        Company.contract_digest_enabled.is_(True)).all()
    for company in companies:
        now = now_local or now_in_company_tz(company)
        today = now.date()
        if today.weekday() not in digest_weekdays(company):
            out["skipped"] += 1
            continue
        hhmm = (getattr(company, "contract_digest_time", None)
                or "08:00").strip()
        try:
            hh, mm = [int(x) for x in hhmm.split(":")[:2]]
        except (ValueError, AttributeError):
            hh, mm = 8, 0
        if (now.hour, now.minute) < (hh, mm):
            out["skipped"] += 1
            continue
        if ContractDigestSent.query.filter_by(
                company_id=company.id, digest_date=today).first():
            out["skipped"] += 1
            continue
        data = build_morning_digest(company, today=today)
        if not data["has_content"]:
            out["skipped"] += 1
            continue
        recipients = digest_recipients(company)
        if not recipients:
            out["skipped"] += 1
            continue
        if not _smtp_will_send(company.id):
            # log-only: do not burn the day (same lesson as reminders)
            out["skipped"] += 1
            continue
        row = ContractDigestSent(
            company_id=company.id, digest_date=today,
            recipients_count=len(recipients), status="sending")
        db.session.add(row)
        try:
            db.session.flush()
        except Exception:
            db.session.rollback()
            out["skipped"] += 1
            continue
        subject, html, _ = render_contract_digest(company, today=today)
        sent = 0
        for u in recipients:
            if send_email(u.email, subject, html,
                          company_id=company.id):
                sent += 1
        if sent == 0:
            db.session.delete(row)
            company.contract_digest_last_status = "failed"
            out["failed"] += 1
        else:
            row.status = "sent" if sent == len(recipients) else "partial"
            row.recipients_count = sent
            company.contract_digest_last_sent_on = today
            company.contract_digest_last_status = row.status
            out["sent"] += 1
        db.session.commit()
    return out
