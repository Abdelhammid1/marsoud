from app.services.url_ids import encode_id
"""CRM + Projects + Tasks services — business logic for Cycle 7.

The route layer stays thin; this module owns:
  - lead status transitions with audit-log events
  - lead → won → convert to project (auto-creates Marsoud Customer)
  - project status transitions with gated check + audit events
  - task lifecycle hooks that recompute project progress
"""
from datetime import datetime, date
from app import db
from app.models import (
    Lead, LeadStatus, LeadStatusEvent,
    Project, ProjectStatus, ProjectStatusEvent, PROJECT_TRANSITIONS,
    Task, TaskStatus,
    Customer,
)


class CRMError(Exception):
    """Domain error raised by the CRM/Projects/Tasks services."""


# ─── MARSOUD-LEAD-AUTOCONTACT (Abdelhamid 2026-07-13) ────────────────────
def ensure_primary_contact(lead):
    """Idempotent — insert a LeadContact row cloning the lead's
    name + phone if the lead has NO contacts yet. Reused by:

      · /leads/new  — auto-create a contact on lead insert.
      · Backfill migration — one-shot pass for pre-existing leads.
      · Future importers.

    Business rules from the ticket:
      · One-per-lead: skip if any LeadContact exists.
      · Deleting a contact must NOT cascade to the lead (already
        the FK behaviour — nullable lead_id and no ondelete cascade).
      · Users can freely edit, delete, or add contacts later; this
        helper never overwrites an existing row."""
    from app.models import LeadContact
    if not lead or not lead.id:
        return None
    already = LeadContact.query.filter_by(lead_id=lead.id).first()
    if already:
        return already
    contact = LeadContact(
        company_id=lead.company_id,
        lead_id=lead.id,
        name=lead.client_name,
        phone=lead.phone,
        is_primary=True,
    )
    db.session.add(contact)
    db.session.flush()
    return contact


# ─── Leads ───────────────────────────────────────────────────────────────
# ─── MARSOUD-METRIC-AUTOMATION (2026-08-05) ─────────────────────────────
def _log_status_change(entity_type, obj, *, from_status, to_status,
                       actor_id, company_id, label=None, extra=None):
    """Write a status transition to the unified activity log.

    The metric job reads UserActivityLog and NOTHING else — no direct
    reads from Lead or Task — so everything it needs to score the event
    has to be on the row itself. That means the from/to statuses go in
    extra_data; entity_id alone would force the job back into the source
    table, and the row would then describe whatever the lead looks like
    TODAY rather than what happened at the time.

    Wrapped so a logging failure can never break a status change, which
    is the same contract log_action itself keeps.
    """
    try:
        from app.services.activity import log_action
        payload = {
            "from_status": from_status.name if from_status else None,
            "to_status": to_status.name if to_status else None,
        }
        if extra:
            payload.update({k: v for k, v in extra.items() if v is not None})
        log_action(
            action_type="UPDATE", entity_type=entity_type,
            entity_id=obj.id, entity_label=label,
            extra_data=payload, company_id=company_id, user_id=actor_id,
        )
    except Exception:
        import logging
        logging.getLogger("ledgeros.crm").exception(
            "activity log failed for %s %s", entity_type, getattr(obj, "id", "?"))


def change_lead_status(lead, new_status, *, changed_by_id, note=None,
                       lost_reason=None, unqualified_reasons=None,
                       lost_reason_code=None):
    """Transition a lead to a new status + record an event row."""
    if not isinstance(new_status, LeadStatus):
        try:
            new_status = LeadStatus[new_status]
        except KeyError:
            raise CRMError("حالة غير معروفة")
    if lead.is_converted:
        raise CRMError("لا يمكن تغيير حالة عميل تم تحويله لمشروع")
    if new_status == lead.status:
        raise CRMError("الحالة الحالية مطابقة")

    if new_status == LeadStatus.UNQUALIFIED:
        if not unqualified_reasons:
            raise CRMError("اختار سبب واحد على الأقل لغير مؤهل")
        note = ((note or "").strip() + " | غير مؤهل: "
                + "، ".join(unqualified_reasons)).strip(" |")
    old = lead.status
    lead.status = new_status
    if new_status == LeadStatus.LOST:
        lead.lost_reason = (lost_reason or "").strip() or None
        # MARSOUD-LEADS-AUTOMATION-01 — controlled code for grouping;
        # free text above is kept. Unknown codes are dropped.
        from app.services.leads_automation import LOST_REASON_CODES
        code = (lost_reason_code or "").strip().upper()
        lead.lost_reason_code = code if code in LOST_REASON_CODES else None
    if new_status == LeadStatus.UNQUALIFIED:
        from app.services.lead_options import dumps_list
        lead.unqualified_reasons = dumps_list(unqualified_reasons)
    elif old == LeadStatus.UNQUALIFIED:
        lead.unqualified_reasons = None

    db.session.add(LeadStatusEvent(
        lead_id=lead.id, from_status=old, to_status=new_status,
        changed_by_id=changed_by_id, note=(note or "").strip() or None,
    ))
    db.session.commit()

    # MARSOUD-METRIC-AUTOMATION (2026-08-05) — the unified activity log
    # is the ONLY source the metric job reads; it never touches the Lead
    # table. So the transition itself has to be legible from the log row,
    # which is why the statuses go into extra_data rather than being
    # implied by entity_id.
    #
    # changed_by_id, not lead.assigned_to_id: the points belong to
    # whoever actually moved the lead, which the ticket calls out for
    # WON in particular.
    _log_status_change(
        "lead", lead, from_status=old, to_status=new_status,
        actor_id=changed_by_id, company_id=lead.company_id,
        label=lead.client_name)

    # Notify the assigned rep if someone else moved it
    try:
        from app.services.opsflow_extras import notify
        from app.models import NotificationKind
        if changed_by_id != lead.assigned_to_id and lead.assigned_to_id:
            notify(
                lead.assigned_to_id, company_id=lead.company_id,
                kind=NotificationKind.LEAD_STATUS_CHANGED,
                title=f"تغيرت حالة عميل محتمل: {lead.client_name}",
                body=f"{old.label_ar if old else '—'} → {new_status.label_ar}",
                link_url=f"/leads/{encode_id(lead.id)}",
            )
    except Exception:
        import logging
        logging.getLogger("ledgeros.crm").exception("lead notify failed")
    return lead


def convert_lead_to_project(lead, *, project_name, project_type, manager_id,
                             start_date, end_date, created_by_id,
                             customer_id=None):
    """Lead → Won → "Convert to Project".

    Auto-creates a Marsoud `Customer` from lead.client_name/email/phone if
    one doesn't already match by email. Returns the new Project.
    """
    if lead.status != LeadStatus.WON:
        raise CRMError("لا يمكن التحويل قبل الوصول لحالة (ربحناها)")
    if lead.is_converted:
        raise CRMError("هذا العميل المحتمل تم تحويله مسبقاً")
    if end_date <= start_date:
        raise CRMError("تاريخ النهاية يجب أن يكون بعد البداية")

    # Resolve customer — either explicit or auto from the lead.
    customer = None
    if customer_id:
        customer = db.session.get(Customer, customer_id)
        if not customer or customer.company_id != lead.company_id:
            raise CRMError("العميل المختار غير موجود")
        if (not getattr(customer, "whatsapp_username", None)
                and getattr(lead, "whatsapp_username", None)):
            customer.whatsapp_username = lead.whatsapp_username
    else:
        # Try to dedupe by email within the same company.
        if lead.email:
            customer = Customer.query.filter_by(
                company_id=lead.company_id, email=lead.email.lower(),
            ).first()
        if customer is None:
            customer = Customer(
                company_id=lead.company_id,
                name=lead.client_name,
                email=(lead.email or "").lower() or None,
                phone=lead.phone,
                # MARSOUD-LEADS-AUTOMATION-01 — username moves with
                # the lead into the customer record.
                whatsapp_username=getattr(
                    lead, "whatsapp_username", None),
                # MARSOUD-COMM-01 — carry the lead's sales rep through to
                # the customer so payments earn commission automatically.
                # The commission_rate isn't set here on purpose — the
                # owner decides it on the customer page (the rate may
                # differ from a generic default).
                sales_rep_id=lead.assigned_to_id,
            )
            db.session.add(customer)
            db.session.flush()
        else:
            # MARSOUD-COMM-01 — also fill the rep on a deduped existing
            # customer that doesn't have one yet. Don't override an
            # already-set sales_rep_id (the owner may have changed it).
            if not customer.sales_rep_id and lead.assigned_to_id:
                customer.sales_rep_id = lead.assigned_to_id
            if (not getattr(customer, "whatsapp_username", None)
                    and getattr(lead, "whatsapp_username", None)):
                customer.whatsapp_username = lead.whatsapp_username

    # PER-CO-NUMBERING (Abdelhamid 2026-07-04).
    from app.services.numbering import next_number
    project = Project(
        company_id=lead.company_id,
        number=next_number(lead.company_id, "PROJECT"),
        name=project_name.strip(),
        lead_id=lead.id,
        customer_id=customer.id,
        type=project_type.strip(),
        manager_id=manager_id,
        start_date=start_date,
        end_date=end_date,
        status=ProjectStatus.PLANNING,
    )
    db.session.add(project)
    db.session.flush()

    db.session.add(ProjectStatusEvent(
        project_id=project.id, from_status=None,
        to_status=ProjectStatus.PLANNING,
        changed_by_id=created_by_id,
        note=f"أُنشئ من تحويل العميل المحتمل #{lead.id}",
    ))
    lead.converted_at = datetime.utcnow()
    lead.converted_customer_id = customer.id
    db.session.commit()
    return project


# ─── Projects ────────────────────────────────────────────────────────────
def change_project_status(project, new_status, *, changed_by_id, note=None):
    if not isinstance(new_status, ProjectStatus):
        try:
            new_status = ProjectStatus[new_status]
        except KeyError:
            raise CRMError("حالة غير معروفة")
    if not project.can_transition_to(new_status):
        allowed = ", ".join(s.label_ar for s in PROJECT_TRANSITIONS.get(project.status, []))
        raise CRMError(f"الانتقال غير مسموح. المسموح حالياً: {allowed or '— لا يوجد —'}")

    # AC-09: cannot move to CLOSED without an approved feedback row
    if new_status == ProjectStatus.CLOSED:
        from app.services.opsflow_extras import project_has_approved_feedback
        if not project_has_approved_feedback(project):
            raise CRMError("لا يمكن إغلاق المشروع قبل الحصول على ملاحظات معتمدة من العميل")

    old = project.status
    project.status = new_status
    db.session.add(ProjectStatusEvent(
        project_id=project.id, from_status=old, to_status=new_status,
        changed_by_id=changed_by_id, note=(note or "").strip() or None,
    ))
    db.session.commit()

    # AC-08 / FR-14: on Delivered, auto-request feedback (move to CLIENT_FEEDBACK
    # + notify any linked client portal user).
    if new_status == ProjectStatus.DELIVERED:
        try:
            from app.services.opsflow_extras import auto_request_feedback_on_delivery
            auto_request_feedback_on_delivery(project)
        except Exception:
            import logging
            logging.getLogger("ledgeros.crm").exception("auto-request feedback failed")
    return project


# ─── Tasks ───────────────────────────────────────────────────────────────
def set_task_status(task, new_status, *, by_user_id=None):
    """Move a task to a new status, update completed_at, and recompute
    parent project progress. Also fires a TASK_STATUS_CHANGED notification."""
    if not isinstance(new_status, TaskStatus):
        try:
            new_status = TaskStatus[new_status]
        except KeyError:
            raise CRMError("حالة مهمة غير معروفة")

    old = task.status
    task.status = new_status
    if new_status == TaskStatus.DONE:
        task.completed_at = datetime.utcnow()
    elif old == TaskStatus.DONE and new_status != TaskStatus.DONE:
        task.completed_at = None

    project = task.project
    if project:
        project.recompute_progress()
    db.session.commit()

    # MARSOUD-METRIC-AUTOMATION — as for leads. `on_time` is decided
    # here, while the due date and completion time are both in hand;
    # the metric job must not have to re-derive it from the Task table.
    on_time = None
    if new_status == TaskStatus.DONE:
        due = task.deadline
        done_on = (task.completed_at.date() if task.completed_at
                   else date.today())
        # No deadline means nothing to be late for.
        on_time = True if not due else done_on <= due
    _log_status_change(
        "task", task, from_status=old, to_status=new_status,
        actor_id=by_user_id, company_id=task.company_id,
        label=task.title,
        # assignee_ids is Task.all_assignees flattened (models/crm.py:500)
        # — the ticket splits the points across whoever was actually on
        # the task, and the job must not go back to the table to find out.
        extra={"on_time": on_time, "assignee_ids": task.assignee_ids})

    # Notify every watcher (assignees + creator) + project manager,
    # skipping the actor. MARSOUD-TASK-NOTIFY-CREATOR: the creator
    # used to be missing from this set — the ticket calls this out
    # explicitly ("عاوز لما اعمل مهمة لحد ويعمل عليها اي ابديت
    # يجيلي نوتفكيشن داخل السيستم"). watchers_for() handles the
    # assignees + creator union in one place.
    try:
        from app.services.opsflow_extras import notify_users
        from app.services.tasks_extras import watchers_for
        from app.models import NotificationKind
        recipients = watchers_for(task, exclude={by_user_id})
        if project and project.manager_id and by_user_id != project.manager_id:
            recipients.add(project.manager_id)
        if recipients:
            notify_users(
                list(recipients), company_id=task.company_id,
                kind=NotificationKind.TASK_STATUS_CHANGED,
                title=f"تغيرت حالة مهمة: {task.title}",
                body=f"{old.label_ar} → {new_status.label_ar}",
                link_url=f"/tasks/{encode_id(task.id)}",
            )
    except Exception:
        import logging
        logging.getLogger("ledgeros.crm").exception("task notify failed")
    return task
