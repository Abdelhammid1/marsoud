"""MARSOUD-WHATSAPP-AUTOMATION-01 (Abdelhamid 2026-12-17) — batch 3
routes: automation rules + scheduled follow-ups screen, schedule
from conversation/lead, invoice-PDF payment send, convert
conversation to support ticket / quote.

Simple Arabic, one primary action per screen, advanced folded,
AJAX where it fits (normal forms still work), human errors.
No new sidebar link (CRM section already at 6) — reached from the
inbox header.
"""
import json
import uuid
from datetime import datetime, timedelta

from flask import (Blueprint, abort, flash, g, jsonify, redirect,
                   render_template, request, url_for)
from flask_login import current_user, login_required

from app import db
from app.models import (Customer, Invoice, Lead, WhatsAppAutomationExecution,
                        WhatsAppAutomationRule, WhatsAppConversation,
                        WhatsAppFollowup, WhatsAppIntegration,
                        WhatsAppTemplate)
from app.models.whatsapp import EVENT_DESCRIPTIONS_AR, EVENT_LABELS_AR
from app.services import whatsapp_automation as auto
from app.services import whatsapp_inbox as inbox
from app.services.permissions import has_permission, require_permission
from app.services.whatsapp_foundation import WhatsAppError

bp = Blueprint("whatsapp_automation", __name__, url_prefix="/whatsapp")


def _cid():
    return g.active_company.id


def _company():
    return g.active_company


def _wants_json():
    return request.headers.get("X-Requested-With") == "fetch" or \
        "application/json" in (request.headers.get("Accept") or "")


def _fail(message, redirect_to, status=400):
    if _wants_json():
        return jsonify({"ok": False, "error": message}), status
    flash(message, "error")
    return redirect(redirect_to)


def _ok(message, redirect_to, extra=None):
    if _wants_json():
        payload = {"ok": True, "message": message}
        payload.update(extra or {})
        return jsonify(payload)
    flash(message, "success")
    return redirect(redirect_to)


def _conv_or_404(conv_id):
    conv = WhatsAppConversation.query.filter_by(
        id=conv_id, company_id=_cid()).first()
    if conv is None or not inbox.can_view(
            conv, current_user, has_permission("whatsapp.view_all")):
        abort(404)
    return conv


def _integration_for(conv=None):
    if conv is not None and conv.integration_id:
        row = WhatsAppIntegration.query.filter_by(
            id=conv.integration_id, company_id=_cid()).first()
        if row:
            return row
    return WhatsAppIntegration.default_for_company(_cid())


def _approved_templates():
    return (WhatsAppTemplate.query.filter_by(
        company_id=_cid(), status="APPROVED")
        .order_by(WhatsAppTemplate.name).all())


def _parse_when(raw, fallback_hours=24):
    raw = (raw or "").strip()
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return datetime.utcnow() + timedelta(hours=fallback_hours)


# ─── Automation screen: rules + follow-ups + executions ─────────
@bp.route("/automation")
@login_required
@require_permission("whatsapp.manage")
def automation():
    rules = (WhatsAppAutomationRule.query.filter_by(company_id=_cid())
             .order_by(WhatsAppAutomationRule.id.desc()).all())
    followups = (WhatsAppFollowup.query.filter_by(company_id=_cid())
                 .order_by(WhatsAppFollowup.scheduled_at.desc())
                 .limit(100).all())
    executions = (WhatsAppAutomationExecution.query.filter_by(
        company_id=_cid())
        .order_by(WhatsAppAutomationExecution.id.desc())
        .limit(50).all())
    return render_template(
        "whatsapp/automation.html", rules=rules,
        followups=followups, executions=executions,
        templates=_approved_templates(),
        all_templates=(WhatsAppTemplate.query.filter_by(
            company_id=_cid())
            .order_by(WhatsAppTemplate.name).all()),
        events=EVENT_LABELS_AR,
        event_descriptions=EVENT_DESCRIPTIONS_AR,
        placeholders=auto.PLACEHOLDERS_AR, company=_company())


@bp.route("/automation/rules/create", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def rule_create():
    form = request.form
    event_type = form.get("event_type") or ""
    template = WhatsAppTemplate.query.filter_by(
        id=form.get("template_id", type=int),
        company_id=_cid()).first()
    back = url_for("whatsapp_automation.automation")
    if event_type not in EVENT_LABELS_AR:
        return _fail("اختر الحدث الذي يشغّل القاعدة.", back)
    if template is None:
        return _fail(
            "اختر قالبًا معتمدًا يُرسل عند حدوث الحدث. لو لسه مفيش "
            "قوالب معتمدة، اضغط «إضافة الأساسيات الجاهزة» في "
            "شاشة القوالب أولًا، وراجع قالبًا وقدّمه للاعتماد.", back)
    if (template.status or "").upper() != "APPROVED":
        return _fail(
            "القالب ده لسه مش معتمد من Meta، فلا يمكن ربطه "
            f"بقاعدة. حالته: {template.status_label_ar}.", back)
    try:
        delay_value = max(0, int(form.get("delay_value") or 0))
    except ValueError:
        delay_value = 0
    delay_minutes = delay_value * (
        1440 if form.get("delay_unit") == "days" else
        60 if form.get("delay_unit") == "hours" else 1)
    condition = {}
    for key in ("min_amount", "max_amount", "days_before",
                "hours_before"):
        value = (form.get(key) or "").strip()
        if value:
            condition[key] = value
    if (form.get("source") or "").strip():
        condition["source"] = form["source"].strip()
    params = [line.strip() for line in
              (form.get("params") or "").splitlines() if line.strip()]
    name = (form.get("name") or "").strip() or \
        f"{EVENT_LABELS_AR[event_type]} ← {template.name}"
    rule = WhatsAppAutomationRule(
        company_id=_cid(), name=name[:150], event_type=event_type,
        template_id=template.id,
        integration_id=template.integration_id,
        delay_minutes=delay_minutes,
        condition_json=json.dumps(condition, ensure_ascii=False),
        params_json=json.dumps(params, ensure_ascii=False),
        respect_work_hours=form.get("respect_work_hours") == "1",
        is_enabled=True, created_by_id=current_user.id)
    db.session.add(rule)
    db.session.commit()
    return _ok(
        f"تم إنشاء القاعدة «{rule.name}» — ستعمل تلقائيًا عند "
        "حدوث الحدث، وتقدر توقفها في أي وقت من هنا.", back,
        {"id": rule.id})


@bp.route("/automation/rules/<int:rule_id>/toggle",
          methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def rule_toggle(rule_id):
    rule = WhatsAppAutomationRule.query.filter_by(
        id=rule_id, company_id=_cid()).first()
    if rule is None:
        abort(404)
    rule.is_enabled = not rule.is_enabled
    db.session.commit()
    return _ok(
        f"القاعدة «{rule.name}» الآن "
        + ("تعمل." if rule.is_enabled else "موقوفة."),
        url_for("whatsapp_automation.automation"))


@bp.route("/automation/rules/<int:rule_id>/delete",
          methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def rule_delete(rule_id):
    rule = WhatsAppAutomationRule.query.filter_by(
        id=rule_id, company_id=_cid()).first()
    if rule is None:
        abort(404)
    # Keep the execution ledger; just unlink + cancel pending sends.
    WhatsAppAutomationExecution.query.filter_by(
        company_id=_cid(), rule_id=rule.id).update(
        {"rule_id": None}, synchronize_session=False)
    for row in WhatsAppFollowup.query.filter_by(
            company_id=_cid(), rule_id=rule.id,
            status="scheduled").all():
        auto.cancel_followup(row, reason="manual",
                             actor_id=current_user.id)
    WhatsAppFollowup.query.filter_by(
        company_id=_cid(), rule_id=rule.id).update(
        {"rule_id": None}, synchronize_session=False)
    db.session.delete(rule)
    db.session.commit()
    return _ok("تم حذف القاعدة وإلغاء متابعاتها المجدولة.",
               url_for("whatsapp_automation.automation"))


@bp.route("/automation/settings", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def automation_settings():
    company = _company()
    form = request.form
    company.whatsapp_automation_enabled = \
        form.get("automation_enabled") == "1"
    try:
        company.whatsapp_auto_daily_limit = min(
            10000, max(1, int(form.get("daily_limit") or 100)))
    except ValueError:
        company.whatsapp_auto_daily_limit = 100
    link = (form.get("payment_link_url") or "").strip()
    if link and not link.startswith(("https://", "http://")):
        return _fail(
            "رابط الدفع لازم يبدأ بـ https:// — الصق رابط بوابة "
            "الدفع الحالية عندك كما هو.",
            url_for("whatsapp_automation.automation"))
    company.whatsapp_payment_link_url = link[:500] or None
    template_id = form.get("payment_template_id", type=int)
    if template_id:
        template = WhatsAppTemplate.query.filter_by(
            id=template_id, company_id=_cid()).first()
        company.whatsapp_payment_template_id = \
            template.id if template else None
    else:
        company.whatsapp_payment_template_id = None
    db.session.commit()
    return _ok("تم حفظ إعدادات الأتمتة.",
               url_for("whatsapp_automation.automation"))


# ─── Scheduled follow-ups ───────────────────────────────────────
@bp.route("/automation/followups/<int:followup_id>/cancel",
          methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def followup_cancel(followup_id):
    row = WhatsAppFollowup.query.filter_by(
        id=followup_id, company_id=_cid()).first()
    if row is None:
        abort(404)
    auto.cancel_followup(row, reason="manual",
                         actor_id=current_user.id)
    db.session.commit()
    back = request.form.get("back") or \
        url_for("whatsapp_automation.automation")
    if not back.startswith("/whatsapp") and \
            not back.startswith("/leads"):
        back = url_for("whatsapp_automation.automation")
    return _ok("تم إلغاء المتابعة المجدولة.", back)


def _schedule_from_form(back, conversation=None, lead=None,
                        customer=None):
    template = WhatsAppTemplate.query.filter_by(
        id=request.form.get("template_id", type=int),
        company_id=_cid()).first()
    if template is None:
        return _fail("اختر قالبًا معتمدًا للمتابعة.", back)
    params = [request.form.get(f"param_{i}") or ""
              for i in range(1, len(template.variables()) + 1)]
    params = [p for p in params if p.strip()] or None
    try:
        row, _created = auto.schedule_followup(
            _cid(), template,
            _parse_when(request.form.get("scheduled_at")),
            dedupe_key=f"manual:{uuid.uuid4().hex}",
            conversation=conversation, lead=lead, customer=customer,
            params=params, integration=_integration_for(conversation),
            source="manual", actor_id=current_user.id,
            respect_work_hours=request.form.get(
                "respect_work_hours") != "0")
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    db.session.commit()
    return _ok(
        "تمت جدولة المتابعة — ستُرسل في موعدها، وتُلغى تلقائيًا "
        "لو ردّ العميل قبلها.", back, {"id": row.id})


@bp.route("/<int:conv_id>/followup", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def conversation_followup(conv_id):
    conv = _conv_or_404(conv_id)
    return _schedule_from_form(
        url_for("whatsapp_inbox.detail", conv_id=conv.id),
        conversation=conv)


@bp.route("/lead/<int:lead_id>/followup", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def lead_followup(lead_id):
    lead = Lead.query.filter_by(id=lead_id,
                                company_id=_cid()).first()
    if lead is None:
        abort(404)
    return _schedule_from_form(
        url_for("leads.detail", lead_id=lead.id), lead=lead)


@bp.route("/customer/<int:customer_id>/followup", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def customer_followup(customer_id):
    customer = Customer.query.filter_by(
        id=customer_id, company_id=_cid()).first()
    if customer is None:
        abort(404)
    return _schedule_from_form(
        url_for("customers.view", customer_id=customer.id),
        customer=customer)


# ─── In-conversation payment + conversion ───────────────────────
@bp.route("/<int:conv_id>/send-invoice", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def send_invoice(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    invoice = Invoice.query.filter_by(
        id=request.form.get("invoice_id", type=int),
        company_id=_cid()).first()
    if invoice is None:
        return _fail("اختر فاتورة العميل أولًا.", back)
    try:
        message, link = auto.send_invoice_pdf(
            conv, _integration_for(conv), invoice,
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    text = "تم إرسال فاتورة PDF في المحادثة."
    if link:
        text += " ورابط الدفع مرفق معها."
    return _ok(text, back, {"id": message.id,
                            "status": message.status})


@bp.route("/<int:conv_id>/convert-support", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def convert_support(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        ticket = auto.convert_to_support_ticket(
            conv, current_user.id,
            title=(request.form.get("title") or "").strip() or None)
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    return _ok(
        f"تم فتح تذكرة دعم للعميل بملخص المحادثة (#{ticket.id}).",
        back, {"id": ticket.id})


@bp.route("/<int:conv_id>/convert-quote", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def convert_quote(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        invoice = auto.convert_to_quote(
            conv, current_user.id,
            title=(request.form.get("title") or "").strip() or None)
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    return _ok(
        f"تم تجهيز عرض سعر مسودة ({invoice.number}) بملخص "
        "المحادثة — راجع البنود والأسعار قبل إرساله.", back,
        {"id": invoice.id})
