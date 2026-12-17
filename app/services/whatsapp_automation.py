"""MARSOUD-WHATSAPP-AUTOMATION-01 (Abdelhamid 2026-12-17) — batch 3:
scheduled follow-ups, event automation rules and button actions.

- Follow-ups: one scheduled APPROVED-template send (utility or
  marketing) to a lead/customer/conversation. Cron sends what is
  due with dedupe_key, a per-company daily cap, opt-out respect
  (marketing additionally needs a recorded opt-in), company work
  hours + weekend respect (postponed, never sent at night), and
  automatic cancellation the moment the customer replies.
- Event engine: per-company rules (event → simple condition →
  delay → approved template with buttons) with an execution ledger,
  dedup, opt-out/work-hours respect, per-rule stop and a company
  master switch (+ platform kill switch in superadmin). Hooks into
  the existing systems (lead created, payment received, contract
  sprint delivered/accepted via SQLAlchemy listeners; invoice
  due/overdue, subscription renewal and appointment reminders via
  the cron sweep) — every hook is savepoint-wrapped so an automation
  failure can never break the host operation.
- Button actions: accept / reject / call request / opt-out /
  transfer to staff from webhook quick-reply presses, linked to the
  conversation + lead/customer, updating stage/status + ledger.
- In-conversation payment: invoice PDF + the company's EXISTING
  payment-link pattern (no new provider), payment-receipt
  confirmation template on settlement.
- Convert a conversation to a client support ticket or a draft
  quote (draft invoice) with a summary of the thread.

Graph calls go through the batch-2 injectable opener — audits mock
Meta; nothing is ever sent for real in tests.
"""
import json
import logging
import re
from datetime import datetime, timedelta

from app import db
from app.services.whatsapp_foundation import WhatsAppError, audit

log = logging.getLogger("marsoud.whatsapp")

PLACEHOLDERS_AR = {
    "name": "اسم العميل", "company": "اسم شركتك",
    "amount": "المبلغ", "balance": "المتبقي",
    "reference": "المرجع (رقم فاتورة/مرحلة…)",
    "invoice_number": "رقم الفاتورة", "due_date": "تاريخ الاستحقاق",
    "date": "التاريخ", "title": "العنوان",
    "sprint": "اسم المرحلة", "contract": "اسم العقد",
    "meeting_at": "موعد الاجتماع", "phone": "رقم الهاتف",
    "payment_amount": "مبلغ الدفعة المستلمة",
}


def _fmt_money(value, currency=""):
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    text = f"{amount:,.2f}".rstrip("0").rstrip(".")
    return f"{text} {currency}".strip()


def _company(company_id):
    from app.models import Company
    return db.session.get(Company, company_id)


def _flush():
    """Flush unless we are inside the host flush (event hooks):
    added rows then flush with the host transaction."""
    if db.session.info.get("wa_emitting"):
        return
    db.session.flush()


def automation_block_reason(company):
    """None when automation may run for this company."""
    if company is None:
        return "automation_off"
    if company.whatsapp_superadmin_disabled or \
            company.whatsapp_automation_superadmin_disabled:
        return "platform_off"
    if not company.whatsapp_automation_enabled:
        return "automation_off"
    return None


# ─── Context / placeholder resolution (fresh at send time) ──────
def build_context_values(company_id, context):
    """Resolve {placeholder} values from stored ids, fresh now."""
    from app.models import (ContractSprint, Customer, Invoice, Lead,
                            Payment, RecurringInvoice)
    company = _company(company_id)
    values = {"company": company.display_name if company else "",
              "name": "", "amount": "", "balance": "",
              "reference": "", "invoice_number": "", "due_date": "",
              "date": "", "title": "", "sprint": "", "contract": "",
              "meeting_at": "", "phone": "", "payment_amount": ""}
    lead = customer = invoice = None
    if context.get("lead_id"):
        lead = Lead.query.filter_by(
            id=context["lead_id"], company_id=company_id).first()
    if context.get("customer_id"):
        customer = Customer.query.filter_by(
            id=context["customer_id"], company_id=company_id).first()
    if context.get("invoice_id"):
        invoice = Invoice.query.filter_by(
            id=context["invoice_id"], company_id=company_id).first()
        if invoice is not None and customer is None \
                and invoice.customer_id:
            customer = Customer.query.filter_by(
                id=invoice.customer_id,
                company_id=company_id).first()
    if customer is not None:
        values["name"] = customer.name or ""
        values["phone"] = customer.phone or ""
    if lead is not None:
        values["name"] = values["name"] or lead.client_name or ""
        values["phone"] = values["phone"] or lead.phone or ""
        values["title"] = lead.service_needed or ""
        if lead.next_meeting:
            values["meeting_at"] = lead.next_meeting.strftime(
                "%Y-%m-%d %H:%M")
            values["date"] = values["date"] or values["meeting_at"]
        if lead.expected_value:
            values["amount"] = _fmt_money(
                lead.expected_value,
                company.base_currency if company else "")
    if invoice is not None:
        values["invoice_number"] = invoice.number or ""
        values["reference"] = invoice.number or ""
        values["amount"] = _fmt_money(invoice.total,
                                      invoice.currency or "")
        values["balance"] = _fmt_money(invoice.balance,
                                       invoice.currency or "")
        if invoice.due_date:
            values["due_date"] = invoice.due_date.isoformat()
            values["date"] = values["date"] or values["due_date"]
    if context.get("payment_id"):
        payment = Payment.query.filter_by(
            id=context["payment_id"], company_id=company_id).first()
        if payment is not None:
            currency = invoice.currency if invoice else (
                company.base_currency if company else "")
            values["payment_amount"] = _fmt_money(payment.amount,
                                                  currency or "")
            values["amount"] = values["payment_amount"]
    if context.get("sprint_id"):
        sprint = ContractSprint.query.filter_by(
            id=context["sprint_id"], company_id=company_id).first()
        if sprint is not None:
            values["sprint"] = sprint.title or ""
            values["title"] = sprint.title or ""
            values["reference"] = sprint.title or ""
            if sprint.contract is not None:
                values["contract"] = sprint.contract.title or ""
    if context.get("recurring_id"):
        rec = RecurringInvoice.query.filter_by(
            id=context["recurring_id"],
            company_id=company_id).first()
        if rec is not None:
            values["title"] = rec.name or ""
            values["reference"] = rec.name or ""
            if rec.next_run_date:
                values["date"] = rec.next_run_date.isoformat()
                values["due_date"] = values["date"]
    for key in ("name", "title", "reference", "date", "amount"):
        if not values.get(key) and context.get(key):
            values[key] = str(context[key])
    return values


def resolve_params(param_templates, values):
    out = []
    for raw in param_templates or []:
        text = str(raw or "")
        for key, value in values.items():
            text = text.replace("{" + key + "}", str(value or ""))
        out.append(text.strip() or "—")
    return out


def auto_params(template, values):
    """Default variable filling when the rule/manual form gave no
    explicit mapping: name, then reference/amount/date in order."""
    needed = len(template.variables())
    pool = [values.get("name"), values.get("reference"),
            values.get("amount") or values.get("balance"),
            values.get("date") or values.get("due_date"),
            values.get("company")]
    pool = [p for p in pool if p]
    while len(pool) < needed:
        pool.append(values.get("company") or "—")
    return pool[:needed]


# ─── Work hours ─────────────────────────────────────────────────
def next_work_start(company, integration, now=None):
    """Next UTC moment inside company work hours (tz + weekend +
    number work_start/work_end). Returns now when already inside."""
    from zoneinfo import ZoneInfo
    from app.services.whatsapp_inbox import is_working_now
    now = now or datetime.utcnow()
    if integration is None:
        return now
    if is_working_now(company, integration, now=now):
        return now
    try:
        tz = ZoneInfo(company.timezone or "Asia/Riyadh")
    except Exception:
        tz = ZoneInfo("UTC")
    local = now.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
    start_h, start_m = (integration.work_start or "09:00").split(":")
    rest = company.rest_weekdays if company else set()
    for add_days in range(0, 14):
        candidate = (local + timedelta(days=add_days)).replace(
            hour=int(start_h), minute=int(start_m), second=0,
            microsecond=0)
        if candidate <= local:
            continue
        if candidate.weekday() in rest:
            continue
        return candidate.astimezone(
            ZoneInfo("UTC")).replace(tzinfo=None)
    return now + timedelta(days=1)


# ─── Scheduling follow-ups ──────────────────────────────────────
def schedule_followup(company_id, template, scheduled_at,
                      dedupe_key, conversation=None, lead=None,
                      customer=None, params=None, context=None,
                      integration=None, source="manual", rule=None,
                      actor_id=None, respect_work_hours=True):
    """Create (or return the existing deduped) scheduled follow-up.
    Refuses unapproved templates and cross-company rows in plain
    Arabic; opt-out/work-hours are re-checked at send time."""
    from app.models import WhatsAppFollowup
    if template is None or template.company_id != company_id:
        raise WhatsAppError("اختر قالبًا من قوالب شركتك أولًا.")
    if (template.status or "").upper() != "APPROVED":
        raise WhatsAppError(
            "القالب ده لسه مش معتمد من Meta، فلا يمكن جدولته. "
            f"حالته: {template.status_label_ar}.")
    if conversation is not None and \
            conversation.company_id != company_id:
        raise WhatsAppError("المحادثة لا تخص شركتك.")
    if lead is not None and lead.company_id != company_id:
        raise WhatsAppError("العميل المحتمل لا يخص شركتك.")
    if customer is not None and customer.company_id != company_id:
        raise WhatsAppError("العميل لا يخص شركتك.")
    if conversation is None and lead is None and customer is None:
        raise WhatsAppError(
            "اختر عميلًا أو محادثة تُرسل إليها المتابعة.")
    existing = WhatsAppFollowup.query.filter_by(
        company_id=company_id, dedupe_key=dedupe_key).first()
    if existing is not None:
        return existing, False
    ctx = dict(context or {})
    if lead is not None:
        ctx.setdefault("lead_id", lead.id)
    if customer is not None:
        ctx.setdefault("customer_id", customer.id)
    row = WhatsAppFollowup(
        company_id=company_id,
        integration_id=(integration.id if integration else
                        template.integration_id),
        conversation_id=conversation.id if conversation else None,
        lead_id=lead.id if lead else (
            conversation.lead_id if conversation else None),
        customer_id=customer.id if customer else (
            conversation.customer_id if conversation else None),
        template_id=template.id,
        params_json=json.dumps(params or [], ensure_ascii=False),
        context_json=json.dumps(ctx, ensure_ascii=False),
        category=(template.category or "UTILITY").upper(),
        scheduled_at=scheduled_at, status="scheduled",
        dedupe_key=dedupe_key[:200], source=source,
        rule_id=rule.id if rule else None,
        respect_work_hours=bool(respect_work_hours),
        created_by_id=actor_id)
    db.session.add(row)
    _flush()
    return row, True


def cancel_followup(row, reason="manual", actor_id=None):
    if row.status != "scheduled":
        return False
    row.status = "cancelled"
    row.cancel_reason = reason
    audit(row.company_id, "followup_cancelled", actor_id=actor_id,
          detail=f"followup#{row.id} {reason}")
    return True


def cancel_followups_for_conversation(conversation, reason):
    """Customer replied (or opted out): pending follow-ups for this
    conversation / lead / customer are cancelled automatically."""
    from app.models import WhatsAppFollowup
    from sqlalchemy import or_
    clauses = [WhatsAppFollowup.conversation_id == conversation.id]
    if conversation.lead_id:
        clauses.append(
            WhatsAppFollowup.lead_id == conversation.lead_id)
    if conversation.customer_id:
        clauses.append(
            WhatsAppFollowup.customer_id == conversation.customer_id)
    rows = WhatsAppFollowup.query.filter(
        WhatsAppFollowup.company_id == conversation.company_id,
        WhatsAppFollowup.status == "scheduled",
        or_(*clauses)).all()
    for row in rows:
        cancel_followup(row, reason=reason)
    return len(rows)


def _resolve_conversation(row, integration):
    from app.models import WhatsAppConversation
    from app.services.whatsapp_inbox import start_conversation
    if row.conversation_id:
        conv = WhatsAppConversation.query.filter_by(
            id=row.conversation_id, company_id=row.company_id).first()
        if conv is not None:
            return conv
    conv = None
    if row.lead_id:
        conv = WhatsAppConversation.query.filter_by(
            company_id=row.company_id, lead_id=row.lead_id).order_by(
            WhatsAppConversation.id.desc()).first()
    if conv is None and row.customer_id:
        conv = WhatsAppConversation.query.filter_by(
            company_id=row.company_id,
            customer_id=row.customer_id).order_by(
            WhatsAppConversation.id.desc()).first()
    if conv is not None:
        row.conversation_id = conv.id
        return conv
    lead, customer = row.lead, row.customer
    phone = (customer.phone if customer else None) or \
        (lead.phone if lead else None)
    if not phone:
        return None
    conv = start_conversation(row.company_id, integration, phone,
                              lead=lead, customer=customer,
                              actor_id=row.created_by_id)
    row.conversation_id = conv.id
    return conv


def _sent_today_count(company_id, company, now):
    from zoneinfo import ZoneInfo
    from app.models import WhatsAppFollowup
    try:
        tz = ZoneInfo(company.timezone or "Asia/Riyadh")
    except Exception:
        tz = ZoneInfo("UTC")
    local = now.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
    start_local = local.replace(hour=0, minute=0, second=0,
                                microsecond=0)
    start_utc = start_local.astimezone(
        ZoneInfo("UTC")).replace(tzinfo=None)
    return WhatsAppFollowup.query.filter(
        WhatsAppFollowup.company_id == company_id,
        WhatsAppFollowup.status == "sent",
        WhatsAppFollowup.sent_at >= start_utc).count()


def _finish_execution_for(row, status, detail=None):
    from app.models import WhatsAppAutomationExecution
    for execution in WhatsAppAutomationExecution.query.filter_by(
            company_id=row.company_id, followup_id=row.id).all():
        execution.status = status
        execution.executed_at = datetime.utcnow()
        if detail:
            execution.detail = detail[:500]


def process_due_followups(now=None, opener=None, limit=100):
    """Cron worker: send due follow-ups (approved template with its
    buttons) respecting master/platform switches, opt-out (+ opt-in
    for marketing), work hours/weekend (postpone) and daily cap
    (postpone). Returns a stats dict."""
    from app.models import (WhatsAppFollowup, WhatsAppIntegration,
                            WhatsAppTemplate)
    from app.services.whatsapp_foundation import (is_blocked,
                                                  is_opted_out)
    from app.services.whatsapp_inbox import (is_working_now,
                                             send_template)
    now = now or datetime.utcnow()
    rows = (WhatsAppFollowup.query.filter(
        WhatsAppFollowup.status == "scheduled",
        WhatsAppFollowup.scheduled_at <= now)
        .order_by(WhatsAppFollowup.scheduled_at,
                  WhatsAppFollowup.id).limit(limit).all())
    stats = {"sent": 0, "cancelled": 0, "skipped": 0,
             "failed": 0, "postponed": 0}
    for row in rows:
        try:
            company = _company(row.company_id)
            blocked_reason = automation_block_reason(company)
            if blocked_reason:
                row.status = "skipped"
                row.cancel_reason = blocked_reason
                _finish_execution_for(row, "skipped", blocked_reason)
                stats["skipped"] += 1
                db.session.commit()
                continue
            integration = None
            if row.integration_id:
                integration = WhatsAppIntegration.query.filter_by(
                    id=row.integration_id,
                    company_id=row.company_id).first()
            if integration is None:
                integration = WhatsAppIntegration.default_for_company(
                    row.company_id)
            if integration is None:
                row.status = "failed"
                row.error_message = "لا يوجد رقم واتساب مربوط."
                _finish_execution_for(row, "failed",
                                      row.error_message)
                stats["failed"] += 1
                db.session.commit()
                continue
            if row.respect_work_hours and not is_working_now(
                    company, integration, now=now):
                row.scheduled_at = next_work_start(
                    company, integration, now=now)
                stats["postponed"] += 1
                db.session.commit()
                continue
            cap = company.whatsapp_auto_daily_limit or 100
            if _sent_today_count(row.company_id, company,
                                 now) >= cap:
                row.scheduled_at = next_work_start(
                    company, integration,
                    now=now + timedelta(days=1))
                stats["postponed"] += 1
                db.session.commit()
                continue
            conv = _resolve_conversation(row, integration)
            if conv is None:
                row.status = "skipped"
                row.cancel_reason = "no_phone"
                _finish_execution_for(row, "skipped", "no_phone")
                stats["skipped"] += 1
                db.session.commit()
                continue
            if is_blocked(row.company_id, conv.wa_id):
                row.status = "cancelled"
                row.cancel_reason = "blocked"
                _finish_execution_for(row, "cancelled", "blocked")
                stats["cancelled"] += 1
                db.session.commit()
                continue
            if conv.opt_out_at or is_opted_out(row.company_id,
                                               conv.wa_id):
                row.status = "cancelled"
                row.cancel_reason = "opt_out"
                _finish_execution_for(row, "cancelled", "opt_out")
                stats["cancelled"] += 1
                db.session.commit()
                continue
            if row.category == "MARKETING" and not _has_opt_in(
                    row.company_id, conv.wa_id):
                row.status = "skipped"
                row.cancel_reason = "marketing_no_optin"
                _finish_execution_for(row, "skipped",
                                      "marketing_no_optin")
                stats["skipped"] += 1
                db.session.commit()
                continue
            template = WhatsAppTemplate.query.filter_by(
                id=row.template_id, company_id=row.company_id).first()
            if template is None or \
                    (template.status or "").upper() != "APPROVED":
                row.status = "skipped"
                row.cancel_reason = "template_not_approved"
                _finish_execution_for(row, "skipped",
                                      "template_not_approved")
                stats["skipped"] += 1
                db.session.commit()
                continue
            values = build_context_values(row.company_id,
                                          row.context())
            if not values.get("name"):
                values["name"] = conv.display_name or ""
            params = resolve_params(row.params(), values) \
                if row.params() else auto_params(template, values)
            message = send_template(
                conv, integration, template, params=params,
                actor_id=row.created_by_id, opener=opener,
                source="followup" if row.source == "manual"
                else "automation", force=True)
            row.message_id = message.id
            if message.status in ("sent", "queued"):
                row.status = "sent"
                row.sent_at = now
                row.error_message = None
                _finish_execution_for(row, "sent")
                stats["sent"] += 1
            else:
                row.status = "failed"
                row.error_message = message.error_message
                _finish_execution_for(row, "failed",
                                      message.error_message)
                stats["failed"] += 1
            db.session.commit()
        except Exception as exc:  # one bad row never stops the rest
            db.session.rollback()
            log.exception("whatsapp followup %s failed", row.id)
            try:
                fresh = db.session.get(WhatsAppFollowup, row.id)
                if fresh is not None and fresh.status == "scheduled":
                    fresh.status = "failed"
                    fresh.error_message = str(exc)[:500]
                    _finish_execution_for(fresh, "failed", str(exc))
                    db.session.commit()
            except Exception:
                db.session.rollback()
            stats["failed"] += 1
    return stats


def _has_opt_in(company_id, wa_id):
    from app.models import WhatsAppOptLog
    from app.services.whatsapp_foundation import digits_only
    row = (WhatsAppOptLog.query.filter_by(
        company_id=company_id, wa_id=digits_only(wa_id))
        .order_by(WhatsAppOptLog.id.desc()).first())
    return bool(row and row.action == "opt_in")


# ─── Event engine ───────────────────────────────────────────────
def _condition_ok(rule, context, values):
    cond = rule.condition()
    amount_raw = context.get("amount_value")
    if cond.get("min_amount") not in (None, ""):
        try:
            if float(amount_raw or 0) < float(cond["min_amount"]):
                return False
        except (TypeError, ValueError):
            return False
    if cond.get("max_amount") not in (None, ""):
        try:
            if float(amount_raw or 0) > float(cond["max_amount"]):
                return False
        except (TypeError, ValueError):
            return False
    if cond.get("source"):
        if str(context.get("source") or "").upper() != \
                str(cond["source"]).upper():
            return False
    return True


def emit_event(company_id, event_type, context=None, dedupe_suffix="",
               now=None):
    """Fire one event into the company's enabled rules. Each rule
    schedules a follow-up after its delay (deduped per rule+event
    instance) and writes an execution-ledger row. Never raises into
    the host system: savepoint-wrapped, failures logged + ledgered
    when possible. Returns stats dict."""
    stats = {"rules": 0, "scheduled": 0, "skipped": 0,
             "duplicates": 0}
    try:
        nested = db.session.begin_nested()
    except Exception:
        nested = None
    try:
        from app.models import (Customer, Lead, WhatsAppAutomationExecution,
                                WhatsAppAutomationRule,
                                WhatsAppIntegration, WhatsAppTemplate)
        now = now or datetime.utcnow()
        context = dict(context or {})
        company = _company(company_id)
        rules = WhatsAppAutomationRule.query.filter_by(
            company_id=company_id, event_type=event_type,
            is_enabled=True).all()
        stats["rules"] = len(rules)
        lead = customer = None
        if context.get("lead_id"):
            lead = Lead.query.filter_by(
                id=context["lead_id"], company_id=company_id).first()
        if context.get("customer_id"):
            customer = Customer.query.filter_by(
                id=context["customer_id"],
                company_id=company_id).first()
        if customer is None and context.get("invoice_id"):
            from app.models import Invoice
            invoice = Invoice.query.filter_by(
                id=context["invoice_id"],
                company_id=company_id).first()
            if invoice is not None and invoice.customer_id:
                context["customer_id"] = invoice.customer_id
                customer = Customer.query.filter_by(
                    id=invoice.customer_id,
                    company_id=company_id).first()
        if customer is None and context.get("sprint_id"):
            from app.models import ContractSprint
            sprint = ContractSprint.query.filter_by(
                id=context["sprint_id"],
                company_id=company_id).first()
            if sprint is not None and sprint.contract is not None:
                context["customer_id"] = sprint.contract.customer_id
                customer = Customer.query.filter_by(
                    id=sprint.contract.customer_id,
                    company_id=company_id).first()
        values = build_context_values(company_id, context)
        for rule in rules:
            dedupe = f"rule:{rule.id}:{event_type}:{dedupe_suffix}"
            existing = WhatsAppAutomationExecution.query.filter_by(
                company_id=company_id, dedupe_key=dedupe).first()
            if existing is not None:
                stats["duplicates"] += 1
                continue
            execution = WhatsAppAutomationExecution(
                company_id=company_id, rule_id=rule.id,
                event_type=event_type, dedupe_key=dedupe[:220],
                lead_id=lead.id if lead else None,
                customer_id=customer.id if customer else None,
                context_json=json.dumps(context,
                                        ensure_ascii=False))
            db.session.add(execution)
            _flush()
            blocked_reason = automation_block_reason(company)
            if blocked_reason:
                execution.status = "skipped"
                execution.detail = blocked_reason
                execution.executed_at = now
                stats["skipped"] += 1
                continue
            if lead is None and customer is None:
                execution.status = "skipped"
                execution.detail = "لا عميل مرتبط بالحدث"
                execution.executed_at = now
                stats["skipped"] += 1
                continue
            if not _condition_ok(rule, context, values):
                execution.status = "skipped"
                execution.detail = "شرط القاعدة غير متحقق"
                execution.executed_at = now
                stats["skipped"] += 1
                continue
            template = WhatsAppTemplate.query.filter_by(
                id=rule.template_id, company_id=company_id).first()
            if template is None:
                execution.status = "failed"
                execution.detail = "القالب غير موجود"
                execution.executed_at = now
                stats["skipped"] += 1
                continue
            integration = None
            if rule.integration_id:
                integration = WhatsAppIntegration.query.filter_by(
                    id=rule.integration_id,
                    company_id=company_id).first()
            try:
                followup, created = schedule_followup(
                    company_id, template,
                    now + timedelta(minutes=rule.delay_minutes or 0),
                    dedupe_key=dedupe, lead=lead, customer=customer,
                    params=rule.params() or None, context=context,
                    integration=integration, source="rule",
                    rule=rule,
                    respect_work_hours=rule.respect_work_hours)
            except WhatsAppError as exc:
                execution.status = "failed"
                execution.detail = str(exc)[:500]
                execution.executed_at = now
                stats["skipped"] += 1
                continue
            execution.followup = followup
            execution.conversation_id = followup.conversation_id
            execution.status = "scheduled"
            rule.last_triggered_at = now
            stats["scheduled" if created else "duplicates"] += 1
        # Payment-receipt confirmation without a rule: company default
        # template (automation settings) confirms settlement once.
        if event_type == "payment_received" and company is not None \
                and company.whatsapp_payment_template_id \
                and not automation_block_reason(company) \
                and (lead is not None or customer is not None):
            _schedule_payment_confirmation(
                company, context, lead, customer, now, stats)
        if nested is not None:
            nested.commit()
        else:
            db.session.flush()
    except Exception:
        log.exception("whatsapp emit_event %s failed", event_type)
        try:
            if nested is not None:
                nested.rollback()
        except Exception:
            pass
        stats["error"] = 1
    return stats


def _schedule_payment_confirmation(company, context, lead, customer,
                                   now, stats):
    from app.models import (WhatsAppAutomationExecution,
                            WhatsAppTemplate)
    template = WhatsAppTemplate.query.filter_by(
        id=company.whatsapp_payment_template_id,
        company_id=company.id).first()
    if template is None or \
            (template.status or "").upper() != "APPROVED":
        return
    dedupe = f"payment-confirm:{context.get('payment_id')}"
    if WhatsAppAutomationExecution.query.filter_by(
            company_id=company.id, dedupe_key=dedupe).first():
        stats["duplicates"] += 1
        return
    execution = WhatsAppAutomationExecution(
        company_id=company.id, rule_id=None,
        event_type="payment_received", dedupe_key=dedupe,
        lead_id=lead.id if lead else None,
        customer_id=customer.id if customer else None,
        context_json=json.dumps(context, ensure_ascii=False),
        detail="تأكيد استلام دفعة (قالب الشركة الافتراضي)")
    db.session.add(execution)
    _flush()
    followup, _created = schedule_followup(
        company.id, template, now, dedupe_key=dedupe, lead=lead,
        customer=customer, context=context,
        source="payment_confirmation")
    execution.followup = followup
    execution.status = "scheduled"
    stats["scheduled"] += 1


# ─── Time-based sweep (cron) ────────────────────────────────────
def sweep_time_events(now=None):
    """Invoice due/overdue, subscription renewal and appointment
    reminders: scan only companies that actually have an enabled
    rule for the event; dedupe makes re-runs harmless."""
    from datetime import date as _date
    from app.models import (Invoice, InvoiceStatus, Lead,
                            RecurringInvoice, WhatsAppAutomationRule)
    now = now or datetime.utcnow()
    today = now.date()
    stats = {}
    rules = WhatsAppAutomationRule.query.filter(
        WhatsAppAutomationRule.is_enabled.is_(True),
        WhatsAppAutomationRule.event_type.in_(
            ("invoice_due", "invoice_overdue",
             "subscription_renewal", "appointment_reminder"))).all()
    by_event = {}
    for rule in rules:
        by_event.setdefault(rule.event_type, []).append(rule)
    for event_type, event_rules in by_event.items():
        fired = 0
        companies = {r.company_id for r in event_rules}
        for company_id in companies:
            company_rules = [r for r in event_rules
                             if r.company_id == company_id]
            if event_type in ("invoice_due", "invoice_overdue"):
                invoices = Invoice.query.filter(
                    Invoice.company_id == company_id,
                    Invoice.customer_id.isnot(None),
                    Invoice.status.in_(
                        (InvoiceStatus.SENT,
                         InvoiceStatus.PARTIALLY_PAID,
                         InvoiceStatus.OVERDUE))).all()
                for invoice in invoices:
                    if float(invoice.balance or 0) <= 0:
                        continue
                    for rule in company_rules:
                        cond = rule.condition()
                        try:
                            days_before = int(
                                cond.get("days_before") or 0)
                        except (TypeError, ValueError):
                            days_before = 0
                        if event_type == "invoice_due":
                            if invoice.due_date != today + timedelta(
                                    days=days_before):
                                continue
                            suffix = (f"invoice:{invoice.id}:"
                                      f"{invoice.due_date}")
                        else:
                            if not invoice.due_date or \
                                    invoice.due_date >= today:
                                continue
                            suffix = (f"invoice:{invoice.id}:"
                                      f"overdue:{invoice.due_date}")
                        result = emit_event(
                            company_id, event_type,
                            {"invoice_id": invoice.id,
                             "customer_id": invoice.customer_id,
                             "amount_value": float(
                                 invoice.balance or 0)},
                            dedupe_suffix=suffix, now=now)
                        fired += result.get("scheduled", 0)
            elif event_type == "subscription_renewal":
                recs = RecurringInvoice.query.filter_by(
                    company_id=company_id, is_active=True,
                    is_deleted=False).all()
                for rec in recs:
                    for rule in company_rules:
                        cond = rule.condition()
                        try:
                            days_before = int(
                                cond.get("days_before") or 3)
                        except (TypeError, ValueError):
                            days_before = 3
                        if rec.next_run_date != today + timedelta(
                                days=days_before):
                            continue
                        result = emit_event(
                            company_id, event_type,
                            {"recurring_id": rec.id,
                             "customer_id": rec.customer_id},
                            dedupe_suffix=(
                                f"recurring:{rec.id}:"
                                f"{rec.next_run_date}"),
                            now=now)
                        fired += result.get("scheduled", 0)
            elif event_type == "appointment_reminder":
                leads = Lead.query.filter(
                    Lead.company_id == company_id,
                    Lead.next_meeting.isnot(None),
                    Lead.deleted_at.is_(None)).all()
                for lead in leads:
                    for rule in company_rules:
                        cond = rule.condition()
                        try:
                            hours_before = int(
                                cond.get("hours_before") or 24)
                        except (TypeError, ValueError):
                            hours_before = 24
                        window_end = now + timedelta(
                            hours=hours_before)
                        if not (now <= lead.next_meeting
                                <= window_end):
                            continue
                        result = emit_event(
                            company_id, event_type,
                            {"lead_id": lead.id,
                             "source": lead.source},
                            dedupe_suffix=(
                                f"lead:{lead.id}:meeting:"
                                f"{lead.next_meeting.isoformat()}"),
                            now=now)
                        fired += result.get("scheduled", 0)
        stats[event_type] = fired
    return stats


def process_automation_cron(now=None, opener=None):
    """One cron job: sweep time events, then send due follow-ups."""
    sweep = sweep_time_events(now=now)
    sent = process_due_followups(now=now, opener=opener)
    return {"sweep": sweep, "followups": sent}


# ─── Host-system hooks (listeners; never break the host) ────────
_HOOKS_REGISTERED = False


def _queue_event(target, company_id, event_type, context,
                 dedupe_suffix):
    """Queue an event on the session; it fires after the host
    transaction commits (never inside its flush, so automation can
    neither break nor roll back the host operation)."""
    from sqlalchemy.orm import object_session
    session = object_session(target)
    if session is None:
        return
    queue = session.info.setdefault("wa_pending_events", [])
    entry = (company_id, event_type, context, dedupe_suffix)
    if entry not in queue:
        queue.append(entry)


def register_event_hooks():
    """SQLAlchemy listeners: lead created, payment received,
    contract sprint delivered/accepted. Events queue on the session
    and emit after the host commit; a host rollback drops them."""
    global _HOOKS_REGISTERED
    if _HOOKS_REGISTERED:
        return
    _HOOKS_REGISTERED = True
    from sqlalchemy import event as sa_event
    from sqlalchemy.orm import Session
    from app.models import ContractSprint, Lead, Payment

    @sa_event.listens_for(Session, "after_flush_postexec")
    def _flush_queued_events(session, flush_context):
        # Inside the host transaction after its flush: queued events
        # schedule follow-ups in the same transaction (commit/roll
        # back with the host). emit_event is savepoint-wrapped so an
        # automation failure cannot break the host operation.
        if session.info.get("wa_emitting"):
            return
        queue = session.info.pop("wa_pending_events", [])
        if not queue:
            return
        session.info["wa_emitting"] = True
        try:
            for company_id, event_type, context, suffix in queue:
                try:
                    emit_event(company_id, event_type, context,
                               dedupe_suffix=suffix)
                except Exception:
                    log.exception("whatsapp queued event failed")
        finally:
            session.info.pop("wa_emitting", None)

    @sa_event.listens_for(Session, "after_rollback")
    def _drop_queued_events(session):
        session.info.pop("wa_pending_events", None)

    @sa_event.listens_for(Lead, "after_insert")
    def _lead_created(mapper, connection, target):
        try:
            if target.phone and target.phone != "غير محدد":
                _queue_event(
                    target, target.company_id, "lead_created",
                    {"lead_id": target.id, "source": target.source,
                     "amount_value": float(
                         target.expected_value or 0)},
                    f"lead:{target.id}")
        except Exception:
            log.exception("whatsapp lead_created hook failed")

    @sa_event.listens_for(Payment, "after_insert")
    def _payment_received(mapper, connection, target):
        try:
            # Invoice/customer resolved at emit time via payment id;
            # queue ids only (no queries inside the flush).
            _queue_event(
                target, target.company_id, "payment_received",
                {"payment_id": target.id,
                 "invoice_id": target.invoice_id,
                 "amount_value": float(target.amount or 0)},
                f"payment:{target.id}")
        except Exception:
            log.exception("whatsapp payment_received hook failed")

    @sa_event.listens_for(ContractSprint, "before_update")
    def _sprint_status(mapper, connection, target):
        try:
            from sqlalchemy.orm import attributes
            history = attributes.get_history(target, "status")
            if not history.has_changes() or not history.added:
                return
            new = getattr(history.added[0], "value",
                          history.added[0])
            old = getattr(history.deleted[0], "value", None) \
                if history.deleted else None
            if new == old or not target.id:
                return
            event_type = None
            if new in ("delivered", "in_review"):
                event_type = "sprint_delivered"
            elif new == "accepted":
                event_type = "sprint_accepted"
            if not event_type:
                return
            _queue_event(
                target, target.company_id, event_type,
                {"sprint_id": target.id},
                f"sprint:{target.id}:{new}")
        except Exception:
            log.exception("whatsapp sprint hook failed")


# ─── Button actions ─────────────────────────────────────────────
_BUTTON_ALIASES = {
    "accept": "accept", "accepted": "accept", "approve": "accept",
    "approved": "accept", "yes": "accept", "ok": "accept",
    "قبول": "accept", "أوافق": "accept", "اوافق": "accept",
    "موافق": "accept", "تمام": "accept",
    "reject": "reject", "rejected": "reject", "decline": "reject",
    "no": "reject", "رفض": "reject", "لا أوافق": "reject",
    "call": "call_request", "call_request": "call_request",
    "call_me": "call_request", "طلب مكالمة": "call_request",
    "اتصلوا بي": "call_request", "كلمني": "call_request",
    "opt_out": "opt_out", "stop": "opt_out",
    "unsubscribe": "opt_out", "إيقاف الرسائل": "opt_out",
    "إيقاف": "opt_out",
    "transfer": "transfer", "human": "transfer",
    "agent": "transfer", "staff": "transfer",
    "تحويل لموظف": "transfer", "موظف": "transfer",
    "تحدث مع موظف": "transfer",
}


def parse_button(button_id, button_title):
    """'accept:invoice:12' / 'accept' / Arabic title → (action,
    context_type, context_id) or (None, None, None)."""
    raw = str(button_id or "").strip()
    context_type = context_id = None
    action = None
    if raw:
        parts = raw.split(":")
        action = _BUTTON_ALIASES.get(parts[0].strip().lower()) or \
            _BUTTON_ALIASES.get(parts[0].strip())
        if action and len(parts) >= 3 and parts[2].isdigit():
            context_type = parts[1].strip().lower()[:30]
            context_id = int(parts[2])
    if action is None and button_title:
        action = _BUTTON_ALIASES.get(str(button_title).strip()) or \
            _BUTTON_ALIASES.get(str(button_title).strip().lower())
    return action, context_type, context_id


def _notify_staff(conversation, title, body):
    try:
        from app.models import NotificationKind
        from app.services.opsflow_extras import notify
        targets = set()
        if conversation.assigned_to_id:
            targets.add(conversation.assigned_to_id)
        if not targets:
            from app.services.whatsapp_foundation import \
                resolve_assignee
            integration = conversation.integration
            if integration is not None:
                fallback = resolve_assignee(integration)
                if fallback:
                    targets.add(fallback)
        for user_id in targets:
            notify(user_id, company_id=conversation.company_id,
                   kind=NotificationKind.WHATSAPP_MESSAGE,
                   title=title, body=body,
                   link_url=f"/whatsapp/{conversation.id}")
    except Exception:
        log.exception("whatsapp button notify failed")


def _lead_activity(conversation, subject, body):
    if not conversation.lead_id:
        return
    try:
        from app.models import LeadActivity, LeadActivityType
        actor = conversation.assigned_to_id
        if not actor and conversation.integration is not None:
            from app.services.whatsapp_foundation import \
                resolve_assignee
            actor = resolve_assignee(conversation.integration)
        if actor:
            db.session.add(LeadActivity(
                company_id=conversation.company_id,
                lead_id=conversation.lead_id,
                type=LeadActivityType.WHATSAPP, subject=subject,
                body=(body or "")[:1000], created_by_id=actor))
    except Exception:
        log.exception("whatsapp button lead activity failed")


def _set_lead_stage(lead, new_status, note):
    from app.models import LeadStatusEvent
    if lead is None or lead.status == new_status:
        return False
    old = lead.status
    lead.status = new_status
    db.session.add(LeadStatusEvent(
        lead_id=lead.id, from_status=old, to_status=new_status,
        changed_by_id=lead.assigned_to_id, note=note))
    return True


def handle_button_action(conversation, message):
    """Act on one quick-reply press. Idempotent per message."""
    from app.models import (ContractSprint, LeadStatus,
                            WhatsAppButtonAction)
    action, context_type, context_id = parse_button(
        message.button_id, message.button_title)
    if action is None:
        return None
    existing = WhatsAppButtonAction.query.filter_by(
        company_id=conversation.company_id,
        message_id=message.id).first()
    if existing is not None:
        return existing
    row = WhatsAppButtonAction(
        company_id=conversation.company_id,
        conversation_id=conversation.id, message_id=message.id,
        lead_id=conversation.lead_id,
        customer_id=conversation.customer_id, action=action,
        button_id=message.button_id,
        button_title=message.button_title,
        context_type=context_type, context_id=context_id)
    db.session.add(row)
    db.session.flush()
    lead = conversation.lead
    detail = ""
    if action == "opt_out":
        from app.services.whatsapp_foundation import record_opt
        record_opt(conversation.company_id, conversation.wa_id,
                   "opt_out", source="button",
                   conversation=conversation,
                   detail=message.button_title or "opt_out")
        cancel_followups_for_conversation(conversation, "opt_out")
        detail = "أُوقف إرسال الرسائل لهذا العميل"
    elif action == "accept":
        if context_type == "sprint" and context_id:
            sprint = ContractSprint.query.filter_by(
                id=context_id,
                company_id=conversation.company_id).first()
            if sprint is not None and sprint.status.value in (
                    "delivered", "in_review", "rework"):
                from app.models import SprintStatus
                sprint.status = SprintStatus.ACCEPTED
                sprint.accepted_at = datetime.utcnow()
                sprint.accepted_by = "explicit"
                detail = f"قُبلت مرحلة «{sprint.title}» من واتساب"
            else:
                detail = "سُجّل قبول العميل"
        elif lead is not None and lead.is_open:
            if lead.status == LeadStatus.PROPOSAL_SENT:
                _set_lead_stage(lead, LeadStatus.WON,
                                "قبول عبر زر واتساب")
                detail = "قبل العميل العرض — نُقل لمرحلة «ربحناها»"
            else:
                _set_lead_stage(lead, LeadStatus.NEGOTIATION,
                                "قبول/اهتمام عبر زر واتساب")
                detail = "أبدى العميل قبولًا — نُقل لمرحلة التفاوض"
        else:
            detail = "سُجّل قبول العميل"
        conversation.status = "open"
    elif action == "reject":
        if context_type == "sprint" and context_id:
            sprint = ContractSprint.query.filter_by(
                id=context_id,
                company_id=conversation.company_id).first()
            if sprint is not None and sprint.status.value in (
                    "delivered", "in_review"):
                from app.models import SprintStatus
                sprint.status = SprintStatus.REWORK
                detail = f"طلب العميل تعديل مرحلة «{sprint.title}»"
            else:
                detail = "سُجّل رفض العميل"
        elif lead is not None and lead.is_open:
            _set_lead_stage(lead, LeadStatus.LOST,
                            "رفض عبر زر واتساب")
            lead.lost_reason = "رفض عبر واتساب"
            lead.lost_reason_code = "OTHER"
            detail = "رفض العميل — نُقل لمرحلة «خسرناها»"
        else:
            detail = "سُجّل رفض العميل"
        conversation.status = "open"
    elif action == "call_request":
        conversation.status = "open"
        tags = conversation.tags
        if "طلب مكالمة" not in tags:
            conversation.tags = tags + ["طلب مكالمة"]
        detail = "طلب العميل مكالمة — أُشعر المسؤول"
        _notify_staff(conversation, "📞 عميل واتساب يطلب مكالمة",
                      f"{conversation.display_name} طلب مكالمة "
                      "عبر زر واتساب.")
    elif action == "transfer":
        conversation.status = "open"
        if conversation.assigned_to_id is None and \
                conversation.integration is not None:
            from app.services.whatsapp_foundation import \
                resolve_assignee
            conversation.assigned_to_id = resolve_assignee(
                conversation.integration)
        tags = conversation.tags
        if "تحويل لموظف" not in tags:
            conversation.tags = tags + ["تحويل لموظف"]
        detail = "حُوّلت المحادثة لموظف وأُشعر المسؤول"
        _notify_staff(conversation, "🙋 عميل واتساب يطلب موظفًا",
                      f"{conversation.display_name} طلب التحدث "
                      "مع موظف عبر زر واتساب.")
    row.detail = detail[:500]
    _lead_activity(conversation,
                   f"زر واتساب: {row.action_label_ar}", detail)
    audit(conversation.company_id, f"button_{action}",
          integration_id=conversation.integration_id,
          detail=f"conv#{conversation.id} {detail}")
    db.session.commit()
    return row


def on_inbound(conversation, integration, message):
    """Any customer reply cancels pending follow-ups; a button
    press is acted on. Failures never break receiving."""
    try:
        cancel_followups_for_conversation(conversation,
                                          "customer_reply")
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception("whatsapp cancel-on-reply failed")
    if message is not None and (message.button_id or
                                message.button_title):
        try:
            return handle_button_action(conversation, message)
        except Exception:
            db.session.rollback()
            log.exception("whatsapp button action failed")
    return None


# ─── In-conversation payment ────────────────────────────────────
def payment_link_for(company, invoice):
    """The company's EXISTING gateway link pattern, if configured.
    Marsoud adds no new payment provider."""
    pattern = (company.whatsapp_payment_link_url or "").strip() \
        if company else ""
    if not pattern:
        return None
    return (pattern.replace("{invoice_number}",
                            str(invoice.number or ""))
            .replace("{invoice_id}", str(invoice.id))
            .replace("{amount}",
                     f"{float(invoice.balance or 0):.2f}"))


def send_invoice_pdf(conversation, integration, invoice,
                     actor_id=None, opener=None):
    """Invoice PDF inside the conversation (+ existing payment
    link in caption). Needs the 24h window — said plainly."""
    from app.services.whatsapp_inbox import send_media, window_state
    if invoice is None or invoice.company_id != \
            conversation.company_id:
        raise WhatsAppError("الفاتورة لا تخص شركتك.")
    if conversation.customer_id and invoice.customer_id and \
            conversation.customer_id != invoice.customer_id:
        raise WhatsAppError(
            "الفاتورة دي لعميل آخر غير عميل المحادثة — راجع "
            "الاختيار قبل الإرسال.")
    state = window_state(conversation)
    if not state["open"]:
        raise WhatsAppError(
            "إرسال PDF الفاتورة يحتاج مهلة الرد الحر (24 ساعة). "
            "أرسل قالبًا معتمدًا أولًا، وبعد رد العميل أرسل "
            "الفاتورة هنا.")
    from app.services.export import export_invoice_pdf
    pdf = export_invoice_pdf(invoice)
    if hasattr(pdf, "getvalue"):
        pdf = pdf.getvalue()
    if not pdf:
        raise WhatsAppError(
            "تعذّر تجهيز PDF الفاتورة — جرّب من صفحة الفاتورة.")
    company = _company(conversation.company_id)
    link = payment_link_for(company, invoice)
    caption = (f"فاتورة {invoice.number} — الإجمالي "
               f"{_fmt_money(invoice.total, invoice.currency or '')}"
               f"، المتبقي "
               f"{_fmt_money(invoice.balance, invoice.currency or '')}")
    if link:
        caption += f"\nرابط الدفع: {link}"
    message = send_media(
        conversation, integration, pdf,
        f"invoice-{invoice.number}.pdf", "application/pdf",
        caption=caption[:1024], actor_id=actor_id, opener=opener,
        force=True)
    audit(conversation.company_id, "invoice_pdf_sent",
          integration_id=integration.id if integration else None,
          actor_id=actor_id,
          detail=f"invoice#{invoice.id} conv#{conversation.id}"
                 + (" +payment_link" if link else ""))
    db.session.commit()
    return message, link


# ─── Convert conversation → support ticket / quote ──────────────
def conversation_summary(conversation, limit=20):
    from app.models import WhatsAppMessage
    rows = (WhatsAppMessage.query.filter_by(
        company_id=conversation.company_id,
        conversation_id=conversation.id)
        .order_by(WhatsAppMessage.id.desc()).limit(limit).all())
    lines = []
    for msg in reversed(rows):
        who = "الشركة" if msg.direction == "out" else "العميل"
        body = (msg.body or msg.button_title or
                msg.media_filename or "").strip()
        if body:
            lines.append(f"{who}: {body[:300]}")
    return "\n".join(lines) or "محادثة واتساب بلا نصوص بعد."


def convert_to_support_ticket(conversation, actor_id, title=None):
    from app.models import ClientSupportTicket
    customer_id = conversation.customer_id
    if not customer_id and conversation.lead is not None:
        customer_id = conversation.lead.converted_customer_id
    if not customer_id:
        raise WhatsAppError(
            "اربط المحادثة بعميل أولًا (من تنظيم المحادثة)، "
            "لأن تذكرة الدعم تُفتح باسم العميل.")
    ticket = ClientSupportTicket(
        company_id=conversation.company_id,
        customer_id=customer_id, created_by_id=actor_id,
        title=(title or
               f"طلب دعم من واتساب — {conversation.display_name}"
               )[:200],
        description=("حُوّلت من محادثة واتساب.\n\nملخص المحادثة:\n"
                     + conversation_summary(conversation)),
        status="OPEN", priority="MEDIUM",
        assigned_to_id=conversation.assigned_to_id,
        last_reply_by_client=True)
    db.session.add(ticket)
    db.session.flush()
    audit(conversation.company_id, "conv_to_support_ticket",
          actor_id=actor_id,
          detail=f"conv#{conversation.id} ticket#{ticket.id}")
    db.session.commit()
    return ticket


def convert_to_quote(conversation, actor_id, title=None):
    """Draft quote = draft invoice (existing save-as-quote shape)."""
    from datetime import date as _date
    from app.models import Invoice, InvoiceItem, InvoiceStatus
    from app.services.numbering import next_number
    customer_id = conversation.customer_id
    if not customer_id and conversation.lead is not None:
        customer_id = conversation.lead.converted_customer_id
    if not customer_id:
        raise WhatsAppError(
            "اربط المحادثة بعميل أولًا (من تنظيم المحادثة)، "
            "لأن عرض السعر يُصدر باسم العميل.")
    company = _company(conversation.company_id)
    invoice = Invoice(
        company_id=conversation.company_id,
        number=next_number(conversation.company_id, "INVOICE"),
        customer_id=customer_id, issue_date=_date.today(),
        due_date=_date.today() + timedelta(days=14),
        currency=company.base_currency if company else "SAR",
        status=InvoiceStatus.DRAFT, source="WHATSAPP",
        created_by_id=actor_id,
        notes="عرض سعر مُجهّز من محادثة واتساب — راجع البنود "
              "والأسعار قبل الإرسال.",
        internal_notes=("ملخص المحادثة:\n"
                        + conversation_summary(conversation)))
    db.session.add(invoice)
    db.session.flush()
    db.session.add(InvoiceItem(
        invoice_id=invoice.id, company_id=conversation.company_id,
        description=(title or
                     "طلب العميل من محادثة واتساب — حدّد البنود"
                     )[:255],
        quantity=1, unit_price=0, line_total=0))
    audit(conversation.company_id, "conv_to_quote",
          actor_id=actor_id,
          detail=f"conv#{conversation.id} invoice#{invoice.id}")
    db.session.commit()
    return invoice


# ─── Superadmin ─────────────────────────────────────────────────
def superadmin_automation_stats():
    """Rules / executions / failures across companies (no bodies)."""
    from app.models import (Company, WhatsAppAutomationExecution,
                            WhatsAppAutomationRule, WhatsAppFollowup)
    rules = WhatsAppAutomationRule.query.all()
    executions = WhatsAppAutomationExecution.query.order_by(
        WhatsAppAutomationExecution.id.desc()).limit(500).all()
    by_status = {}
    for execution in executions:
        by_status[execution.status] = \
            by_status.get(execution.status, 0) + 1
    failures = [e for e in executions
                if e.status in ("failed", "skipped")][:20]
    followups = {}
    for row in WhatsAppFollowup.query.all():
        followups[row.status] = followups.get(row.status, 0) + 1
    return {
        "rules_total": len(rules),
        "rules_enabled": sum(1 for r in rules if r.is_enabled),
        "rules_by_company": _count_by(rules, "company_id"),
        "executions_by_status": by_status,
        "recent_failures": failures,
        "followups_by_status": followups,
        "platform_disabled_companies": Company.query.filter_by(
            whatsapp_automation_superadmin_disabled=True).count(),
    }


def _count_by(rows, attr):
    out = {}
    for row in rows:
        key = getattr(row, attr)
        out[key] = out.get(key, 0) + 1
    return out
