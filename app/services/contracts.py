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
    ContractChangeRequest, ContractEvent, ContractEmailLog,
    ContractReminderSent, ContractStatus, SprintStatus, PaymentStatus,
    DeliveryStatus, ChangeRequestStatus, Project, ProjectStatus,
    Milestone, Task, TaskStatus,
)
from app.services.time import today_in_company_tz


class ContractError(Exception):
    pass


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
    log_event(contract, "contract_activated",
              f"تم تفعيل العقد «{contract.title}» وبدء الجدول الأساسي.")
    db.session.flush()
    notify_client(contract, "contract_activated",
                  f"تم تفعيل عقدك: {contract.title}",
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
    if contract.project and sprints and sprints[-1].forecast_end:
        contract.project.end_date = sprints[-1].forecast_end
    db.session.flush()


def sprint_progress(sprint):
    """Internal task completion % for a sprint (real Tasks)."""
    if not sprint.milestone_id:
        return 0, 0, 0
    q = Task.query.filter_by(milestone_id=sprint.milestone_id)
    q = q.filter(Task.archived_at.is_(None))
    total = q.count()
    done = q.filter(Task.status == TaskStatus.DONE).count()
    pct = round(done * 100 / total) if total else 0
    return pct, done, total


def ball_in_court(contract):
    """Who holds the ball now + the next due payment."""
    today = today_in_company_tz(contract.company)
    for s in _ordered_sprints(contract):
        if s.status == SprintStatus.IN_REVIEW:
            d = _open_delivery(s)
            left = (business_days_between(today, d.review_deadline, _rest(contract))
                    if d and d.review_deadline else None)
            return {"holder": "client", "sprint": s, "days_left": left,
                    "label": f"الكرة عند العميل — مراجعة «{s.title}»"}
        if s.status in (SprintStatus.IN_PROGRESS, SprintStatus.REWORK):
            return {"holder": "us", "sprint": s, "days_left": None,
                    "label": f"الكرة عندنا — تنفيذ «{s.title}»"}
    due = next_due_payment(contract)
    if due:
        return {"holder": "client", "sprint": due.sprint, "days_left": None,
                "label": f"الكرة عند العميل ماليًا — دفعة «{due.title}» مستحقة"}
    return {"holder": None, "sprint": None, "days_left": None,
            "label": "لا إجراء معلق حاليًا"}


def next_due_payment(contract):
    rows = [p for p in contract.payments
            if p.status in (PaymentStatus.DUE, PaymentStatus.SCHEDULED)]
    rows.sort(key=lambda p: (p.due_date or date.max, p.id))
    return rows[0] if rows else None


# ─── Delivery / review cycle ──────────────────────────────────────────
def _open_delivery(sprint):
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
    log_event(contract, "sprint_started", f"بدأ تنفيذ سبرنت «{sprint.title}».",
              sprint=sprint)
    db.session.flush()
    notify_client(contract, "sprint_started",
                  f"بدأنا سبرنت: {sprint.title}",
                  [f"الهدف: {sprint.goal or sprint.title}",
                   f"التسليم المتوقع: {sprint.forecast_end or '—'}"],
                  sprint=sprint)


def deliver_sprint(contract, sprint, delivered_on=None, force=False):
    """Record a delivery (or redelivery) and open the review window.
    Warns (ContractError) when internal tasks are unfinished unless
    force=True with the reason recorded by the caller."""
    rest = _rest(contract)
    pct, done, total = sprint_progress(sprint)
    if total and done < total and not force:
        raise ContractError(
            f"يوجد {total - done} مهمة داخلية غير منتهية في هذا السبرنت")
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
    # on_delivery payments become due
    for p in contract.payments:
        if (p.sprint_id == sprint.id and p.trigger == "on_delivery"
                and p.status == PaymentStatus.SCHEDULED):
            p.status = PaymentStatus.DUE
            p.due_date = delivered_on
    log_event(contract, "sprint_delivered",
              f"تم تسليم «{sprint.title}» (دورة {cycle}) ومهلة مراجعة "
              f"حتى {delivery.review_deadline}.", sprint=sprint)
    db.session.flush()
    items = [f"• {i.text}" for i in sprint.acceptance_items]
    notify_client(contract, "sprint_delivered",
                  f"تم تسليم: {sprint.title}",
                  [f"مهلة المراجعة حتى: {delivery.review_deadline} "
                   f"({review} أيام عمل)"] + items, sprint=sprint)
    return delivery


def record_client_reply(contract, sprint, reply_type, replied_on=None,
                        issues_text=None, classification=None, fix_days=0):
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
        accept_sprint(contract, sprint, shift_days=extra, notify=False)
        notify_client(contract, "sprint_accepted",
                      f"تم قبول: {sprint.title}",
                      ["شكرًا لاعتمادكم التسليم."], sprint=sprint)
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
                  f"استلمنا ملاحظاتكم على: {sprint.title}",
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
        title=f"إصلاح ملاحظات العميل: {sprint.title}",
        description=delivery.issues_text,
        project_id=contract.project_id, milestone_id=sprint.milestone_id,
        assigned_to_id=contract.created_by_id,
        deadline=delivery.fix_deadline, task_type=ttype)
    db.session.add(task)
    db.session.flush()
    return task


def accept_sprint(contract, sprint, shift_days=0, notify=True):
    sprint.status = SprintStatus.ACCEPTED
    sprint.accepted_at = datetime.utcnow()
    sprint.accepted_by = "explicit"
    delivery = _open_delivery(sprint)
    if delivery:
        delivery.status = DeliveryStatus.ACCEPTED
    ensure_milestone(contract, sprint)
    today = today_in_company_tz(contract.company)
    for p in contract.payments:
        if (p.sprint_id == sprint.id and p.trigger == "on_acceptance"
                and p.status == PaymentStatus.SCHEDULED):
            p.status = PaymentStatus.DUE
            p.due_date = today
            log_event(contract, "payment_due",
                      f"استحقت دفعة «{p.title}» بقبول «{sprint.title}».",
                      sprint=sprint)
            notify_client(contract, "payment_due",
                          f"استحقت دفعة: {p.title}",
                          [f"المبلغ: {p.amount} {contract.currency}"],
                          sprint=sprint)
    log_event(contract, "sprint_accepted", f"قُبل سبرنت «{sprint.title}».",
              sprint=sprint, actor="client")
    if shift_days:
        recompute_forecast(contract, from_sprint=sprint, shift_days=shift_days)
    if all(s.status in (SprintStatus.ACCEPTED, SprintStatus.CANCELLED)
           for s in _ordered_sprints(contract)):
        contract.status = ContractStatus.COMPLETED
    db.session.flush()
    if notify:
        notify_client(contract, "sprint_accepted",
                      f"تم قبول: {sprint.title}", ["شكرًا لاعتمادكم."],
                      sprint=sprint)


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
                  f"{cr.value_impact} {contract.currency}.",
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
                       f"{cr.value_impact} {contract.currency}."],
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
        lines.append(f"• دفعة {p.title}: {p.amount} {contract.currency}")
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


def notify_client(contract, event_type, subject, lines, sprint=None):
    """Send + log. Status sent/log_only/failed — send_email's True is
    not proof of delivery in log-only mode."""
    if not contract.notify_client:
        return []
    recipients = _recipients(contract)
    if not recipients:
        return []
    from app.services.email import send_email
    try:
        html = render_template(
            "emails/contract_event.html", contract=contract, sprint=sprint,
            subject=subject, lines=lines)
    except Exception:
        html = "<br>".join([subject] + list(lines))
    will_send = _smtp_will_send(contract.company_id)
    logs = []
    for rcpt in recipients:
        ok = send_email(rcpt, subject, html, company_id=contract.company_id)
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
        subject = (f"تذكير: مهلة مراجعة {d.sprint.title} تنتهي "
                   f"{d.review_deadline}" if kind.endswith("1d")
                   else f"تجاوزت مهلة مراجعة {d.sprint.title} "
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
    # Fixed-date payments becoming due.
    for p in ContractPayment.query.filter_by(
            status=PaymentStatus.SCHEDULED, trigger="fixed_date").all():
        contract = p.contract
        today_c = today or today_in_company_tz(contract.company)
        if p.due_date and p.due_date <= today_c:
            p.status = PaymentStatus.DUE
            log_event(contract, "payment_due",
                      f"استحقت دفعة «{p.title}» بتاريخها.", sprint=p.sprint)
            notify_client(contract, "payment_due",
                          f"استحقت دفعة: {p.title}",
                          [f"المبلغ: {p.amount} {contract.currency}"],
                          sprint=p.sprint)
            sent += 1
    db.session.commit()
    return {"contract_reminders_sent": sent}


def weekly_progress_digest(contract):
    """Lines for the weekly client progress summary (rides the daily
    digest job; sent explicitly per contract)."""
    lines = []
    for s in _ordered_sprints(contract):
        pct, done, total = sprint_progress(s)
        lines.append(f"• {s.title}: {s.status.label_ar} — إنجاز داخلي "
                     f"{pct}% ({done}/{total}) — التسليم المتوقع "
                     f"{s.forecast_end or '—'}")
    ball = ball_in_court(contract)
    lines.append(ball["label"])
    return notify_client(contract, "weekly_progress",
                         f"ملخص تقدم عقدك: {contract.title}", lines)
