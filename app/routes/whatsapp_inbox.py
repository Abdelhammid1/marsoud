"""MARSOUD-WHATSAPP-INBOX-01 (Abdelhamid 2026-12-17) — batch 2:
WhatsApp inbox (/whatsapp/).

Conversation list (search + status/assignee/unread/tags/source
filters), thread with a visible 24-hour window countdown, manual
text reply inside the window only (server refuses outside it with
a human message + template suggestion), approved-template sending
outside it, private media, assignment/SLA/tags/internal notes/
quick replies, soft typing lock, manual lead/customer linking,
start-from-lead/customer, template management (sync/create/pack),
welcome/out-of-hours/test-mode settings, send queue + dead-letter
retry and webhook replay. Simple Arabic, one primary action per
screen, advanced folded, AJAX where it fits (normal forms still
work), mobile touch targets.
"""
import json

from flask import (Blueprint, abort, flash, g, jsonify, redirect,
                   render_template, request, send_file, url_for)
from flask_login import current_user, login_required
from sqlalchemy import or_

from app import db
from app.models import (Customer, Lead, User, WhatsAppConversation,
                        WhatsAppIntegration, WhatsAppInternalNote,
                        WhatsAppMessage, WhatsAppQuickReply,
                        WhatsAppSendQueue, WhatsAppTemplate,
                        WhatsAppWebhookEvent)
from app.services.permissions import has_permission, require_permission
from app.services.whatsapp_foundation import WhatsAppError
from app.services import whatsapp_inbox as inbox

bp = Blueprint("whatsapp_inbox", __name__, url_prefix="/whatsapp")


def _cid():
    return g.active_company.id


def _view_all():
    return has_permission("whatsapp.view_all")


def _conv_or_404(conv_id):
    conv = WhatsAppConversation.query.filter_by(
        id=conv_id, company_id=_cid()).first()
    if conv is None or not inbox.can_view(conv, current_user,
                                          _view_all()):
        abort(404)
    return conv


def _integration_for(conv=None):
    if conv is not None and conv.integration_id:
        row = WhatsAppIntegration.query.filter_by(
            id=conv.integration_id, company_id=_cid()).first()
        if row:
            return row
    return WhatsAppIntegration.default_for_company(_cid())


def _members():
    from app.models.user import user_companies
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == _cid())).fetchall()
    ids = [r.user_id for r in rows]
    if not ids:
        return []
    return (User.query.filter(User.id.in_(ids),
                              User.is_active.is_(True))
            .order_by(User.full_name).all())


def _wants_json():
    return request.headers.get("X-Requested-With") == "fetch" or \
        "application/json" in (request.headers.get("Accept") or "")


def _fail(message, conv=None, status=400):
    if _wants_json():
        return jsonify({"ok": False, "error": message}), status
    flash(message, "error")
    if conv is not None:
        return redirect(url_for("whatsapp_inbox.detail",
                                conv_id=conv.id))
    return redirect(url_for("whatsapp_inbox.index"))


def _sent(message, conv):
    if _wants_json():
        return jsonify({
            "ok": message.status != "failed",
            "status": message.status,
            "status_label": message.status_label_ar,
            "body": message.body, "id": message.id,
            "error": message.error_message
            if message.status == "failed" else None})
    if message.status == "sent":
        flash("تم إرسال الرسالة ✅", "success")
    elif message.status == "queued":
        flash("الرسالة في طابور الإرسال وستُحاول تلقائيًا — "
              "تابع حالتها في المحادثة.", "warning")
    else:
        flash("فشل الإرسال: " + (message.error_message
                                 or "حاول مجددًا."), "error")
    return redirect(url_for("whatsapp_inbox.detail",
                            conv_id=conv.id))


@bp.route("/")
@login_required
@require_permission("whatsapp.view")
def index():
    q = (request.args.get("q") or "").strip()
    status = request.args.get("status") or ""
    assignee = request.args.get("assignee") or ""
    unread = request.args.get("unread") == "1"
    tag = (request.args.get("tag") or "").strip()
    source = (request.args.get("source") or "").strip()
    query = inbox.visible_conversations(_cid(), current_user,
                                        _view_all())
    if status in ("open", "pending", "resolved"):
        query = query.filter(
            WhatsAppConversation.status == status)
    if assignee.isdigit():
        query = query.filter(
            WhatsAppConversation.assigned_to_id == int(assignee))
    elif assignee == "none":
        query = query.filter(
            WhatsAppConversation.assigned_to_id.is_(None))
    if unread:
        query = query.filter(WhatsAppConversation.unread_count > 0)
    if tag:
        query = query.filter(
            WhatsAppConversation.tags_json.ilike(f'%"{tag}"%'))
    if source:
        query = query.filter(
            WhatsAppConversation.source_label == source)
    if q:
        like = f"%{q}%"
        query = query.outerjoin(
            Lead, WhatsAppConversation.lead_id == Lead.id
        ).outerjoin(
            Customer, WhatsAppConversation.customer_id == Customer.id
        ).filter(or_(
            WhatsAppConversation.wa_id.ilike(like),
            WhatsAppConversation.profile_name.ilike(like),
            Lead.client_name.ilike(like),
            Customer.name.ilike(like),
            WhatsAppConversation.id.in_(
                db.session.query(WhatsAppMessage.conversation_id)
                .filter(WhatsAppMessage.company_id == _cid(),
                        WhatsAppMessage.body.ilike(like)))))
    conversations = (query.order_by(
        WhatsAppConversation.last_message_at.desc().nullslast(),
        WhatsAppConversation.id.desc()).limit(200).all())
    sources = [r[0] for r in db.session.query(
        WhatsAppConversation.source_label).filter(
        WhatsAppConversation.company_id == _cid(),
        WhatsAppConversation.source_label.isnot(None))
        .distinct().all()]
    all_tags = sorted({t for c in conversations for t in c.tags})
    integrations = WhatsAppIntegration.for_company(_cid())
    return render_template(
        "whatsapp/index.html", conversations=conversations,
        members=_members(), sources=sources, all_tags=all_tags,
        integrations=integrations, window_state=inbox.window_state,
        filters={"q": q, "status": status, "assignee": assignee,
                 "unread": unread, "tag": tag, "source": source},
        can_manage=has_permission("whatsapp.manage"))


@bp.route("/<int:conv_id>")
@login_required
@require_permission("whatsapp.view")
def detail(conv_id):
    conv = _conv_or_404(conv_id)
    if conv.unread_count:
        conv.unread_count = 0
        db.session.commit()
    messages = (WhatsAppMessage.query.filter_by(
        company_id=_cid(), conversation_id=conv.id)
        .order_by(WhatsAppMessage.id).limit(500).all())
    notes = (WhatsAppInternalNote.query.filter_by(
        company_id=_cid(), conversation_id=conv.id)
        .order_by(WhatsAppInternalNote.id.desc()).all())
    templates = (WhatsAppTemplate.query.filter_by(
        company_id=_cid(), status="APPROVED")
        .order_by(WhatsAppTemplate.name).all())
    quick_replies = (WhatsAppQuickReply.query.filter_by(
        company_id=_cid()).order_by(WhatsAppQuickReply.title).all())
    leads = (Lead.query.filter_by(company_id=_cid())
             .filter(Lead.deleted_at.is_(None))
             .order_by(Lead.id.desc()).limit(100).all())
    customers = (Customer.query.filter_by(company_id=_cid())
                 .order_by(Customer.id.desc()).limit(100).all())
    from datetime import datetime
    typing_holder = None
    if conv.lock_user_id and conv.lock_user_id != current_user.id \
            and conv.lock_until and conv.lock_until > datetime.utcnow():
        typing_holder = db.session.get(User, conv.lock_user_id)
    # MARSOUD-WHATSAPP-AUTOMATION-01 (batch 3): follow-ups, invoices
    # for in-conversation payment, button-action ledger.
    from app.models import (Invoice, WhatsAppButtonAction,
                            WhatsAppFollowup)
    followups = (WhatsAppFollowup.query.filter_by(
        company_id=_cid(), conversation_id=conv.id)
        .order_by(WhatsAppFollowup.scheduled_at.desc())
        .limit(20).all())
    invoices = []
    if conv.customer_id:
        invoices = (Invoice.query.filter_by(
            company_id=_cid(), customer_id=conv.customer_id)
            .order_by(Invoice.id.desc()).limit(20).all())
    button_actions = (WhatsAppButtonAction.query.filter_by(
        company_id=_cid(), conversation_id=conv.id)
        .order_by(WhatsAppButtonAction.id.desc()).limit(20).all())
    # MARSOUD-WHATSAPP-AI-01 (batch 4): pending drafts + AI state.
    from app.models import WhatsAppAiDraft
    ai_drafts = (WhatsAppAiDraft.query.filter_by(
        company_id=_cid(), conversation_id=conv.id)
        .order_by(WhatsAppAiDraft.id.desc()).limit(10).all())
    # MARSOUD-WHATSAPP-REPORTS-01 (batch 6): catalog + flows.
    from app.models import WhatsAppFlow
    from app.services.whatsapp_reports import catalog_products
    wa_flows = (WhatsAppFlow.query.filter_by(company_id=_cid())
                .order_by(WhatsAppFlow.id.desc()).all())
    return render_template(
        "whatsapp/detail.html", conv=conv, messages=messages,
        followups=followups, invoices=invoices,
        button_actions=button_actions, ai_drafts=ai_drafts,
        wa_catalog=catalog_products(_cid()), wa_flows=wa_flows,
        ai_integration=_integration_for(conv),
        notes=notes, templates=templates,
        quick_replies=quick_replies, members=_members(),
        leads=leads, customers=customers,
        window=inbox.window_state(conv),
        typing_holder=typing_holder,
        media_token=inbox.make_media_token,
        suggested_tags=g.active_company.whatsapp_suggested_tags(),
        can_reply=has_permission("whatsapp.reply"),
        can_manage=has_permission("whatsapp.manage"))


@bp.route("/<int:conv_id>/reply", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def reply(conv_id):
    conv = _conv_or_404(conv_id)
    try:
        message = inbox.send_text(
            conv, _integration_for(conv),
            request.form.get("body") or "",
            actor_id=current_user.id,
            force=request.form.get("force") == "1")
    except WhatsAppError as exc:
        return _fail(str(exc), conv)
    inbox.release_typing(conv, current_user.id)
    return _sent(message, conv)


@bp.route("/<int:conv_id>/send-template", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def send_template(conv_id):
    conv = _conv_or_404(conv_id)
    template = WhatsAppTemplate.query.filter_by(
        id=request.form.get("template_id", type=int),
        company_id=_cid()).first()
    if template is None:
        return _fail("اختر قالبًا معتمدًا أولًا.", conv)
    params = [request.form.get(f"param_{i}") or ""
              for i in range(1, len(template.variables()) + 1)]
    try:
        message = inbox.send_template(
            conv, _integration_for(conv), template, params=params,
            actor_id=current_user.id,
            force=request.form.get("force") == "1")
    except WhatsAppError as exc:
        return _fail(str(exc), conv)
    return _sent(message, conv)


@bp.route("/<int:conv_id>/send-media", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def send_media(conv_id):
    conv = _conv_or_404(conv_id)
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return _fail("اختر ملفًا أولًا (صورة أو PDF أو صوت).", conv)
    try:
        message = inbox.send_media(
            conv, _integration_for(conv), upload.read(),
            upload.filename, upload.mimetype,
            caption=(request.form.get("caption") or "").strip()
            or None, actor_id=current_user.id,
            force=request.form.get("force") == "1")
    except WhatsAppError as exc:
        return _fail(str(exc), conv)
    return _sent(message, conv)


@bp.route("/<int:conv_id>/media/<int:message_id>")
@login_required
@require_permission("whatsapp.view")
def media_download(conv_id, message_id):
    conv = _conv_or_404(conv_id)
    message = WhatsAppMessage.query.filter_by(
        id=message_id, company_id=_cid(),
        conversation_id=conv.id).first()
    if message is None:
        abort(404)
    if not inbox.verify_media_token(request.args.get("t"),
                                    message.id):
        abort(403)  # expiring signed link required
    if not message.media_path and message.media_id:
        try:
            inbox.download_inbound_media(
                message, _integration_for(conv))
        except WhatsAppError as exc:
            flash(str(exc), "error")
            return redirect(url_for("whatsapp_inbox.detail",
                                    conv_id=conv.id))
    path = inbox.media_abs_path(message.media_path)
    if not path:
        abort(404)
    return send_file(path, mimetype=message.media_mime,
                     as_attachment=False,
                     download_name=message.media_filename
                     or "whatsapp-media")


@bp.route("/<int:conv_id>/assign", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def assign(conv_id):
    conv = _conv_or_404(conv_id)
    raw = request.form.get("assigned_to_id") or ""
    try:
        inbox.assign_conversation(
            conv, int(raw) if raw.isdigit() else None,
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), conv)
    flash("تم تحديث المسؤول عن المحادثة.", "success")
    return redirect(url_for("whatsapp_inbox.detail",
                            conv_id=conv.id))


@bp.route("/<int:conv_id>/status", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def set_status(conv_id):
    conv = _conv_or_404(conv_id)
    status = request.form.get("status") or ""
    if status not in ("open", "pending", "resolved"):
        return _fail("حالة غير معروفة.", conv)
    conv.status = status
    # MARSOUD-WHATSAPP-REPORTS-01 (batch 6): close timestamp +
    # post-close CSAT buttons when the company opted in.
    from datetime import datetime as _dt
    conv.closed_at = _dt.utcnow() if status == "resolved" else None
    db.session.commit()
    if status == "resolved":
        from app.services.whatsapp_reports import (
            maybe_send_csat_on_close)
        maybe_send_csat_on_close(conv, actor_id=current_user.id)
    flash(f"المحادثة الآن: {conv.status_label_ar}.", "success")
    return redirect(url_for("whatsapp_inbox.detail",
                            conv_id=conv.id))


@bp.route("/<int:conv_id>/tags", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def set_tags(conv_id):
    conv = _conv_or_404(conv_id)
    raw = request.form.get("tags") or ""
    conv.tags = [t for t in
                 (p.strip() for p in raw.replace("،", ",").split(","))
                 if t]
    db.session.commit()
    flash("تم حفظ الوسوم.", "success")
    return redirect(url_for("whatsapp_inbox.detail",
                            conv_id=conv.id))


@bp.route("/<int:conv_id>/notes", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def add_note(conv_id):
    conv = _conv_or_404(conv_id)
    body = (request.form.get("body") or "").strip()
    if not body:
        return _fail("اكتب الملاحظة أولًا.", conv)
    db.session.add(WhatsAppInternalNote(
        company_id=_cid(), conversation_id=conv.id, body=body,
        author_id=current_user.id))
    db.session.commit()
    flash("تمت إضافة ملاحظة داخلية (لا تصل للعميل).", "success")
    return redirect(url_for("whatsapp_inbox.detail",
                            conv_id=conv.id))


@bp.route("/<int:conv_id>/link", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def link(conv_id):
    conv = _conv_or_404(conv_id)
    lead_id = request.form.get("lead_id", type=int)
    customer_id = request.form.get("customer_id", type=int)
    if lead_id:
        lead = Lead.query.filter_by(id=lead_id,
                                    company_id=_cid()).first()
        if lead is None:
            return _fail("العميل المحتمل غير موجود في شركتك.", conv)
        conv.lead_id = lead.id
    if customer_id:
        customer = Customer.query.filter_by(
            id=customer_id, company_id=_cid()).first()
        if customer is None:
            return _fail("العميل غير موجود في شركتك.", conv)
        conv.customer_id = customer.id
    db.session.commit()
    flash("تم ربط المحادثة.", "success")
    return redirect(url_for("whatsapp_inbox.detail",
                            conv_id=conv.id))


@bp.route("/<int:conv_id>/typing", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def typing(conv_id):
    conv = _conv_or_404(conv_id)
    holder_id = inbox.set_typing(conv, current_user.id)
    holder = db.session.get(User, holder_id) if holder_id else None
    return jsonify({"ok": holder is None,
                    "holder": holder.full_name if holder else None})


@bp.route("/start/lead/<int:lead_id>", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def start_lead(lead_id):
    lead = Lead.query.filter_by(id=lead_id,
                                company_id=_cid()).first()
    if lead is None:
        abort(404)
    integration = _integration_for()
    if integration is None:
        flash("اربط رقم واتساب شركتك أولًا من إعدادات واتساب.",
              "error")
        return redirect(url_for("settings_whatsapp.index"))
    try:
        conv = inbox.start_conversation(
            _cid(), integration, lead.phone, lead=lead,
            actor_id=current_user.id)
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("leads.detail", lead_id=lead.id))
    return redirect(url_for("whatsapp_inbox.detail",
                            conv_id=conv.id))


@bp.route("/start/customer/<int:customer_id>", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def start_customer(customer_id):
    customer = Customer.query.filter_by(
        id=customer_id, company_id=_cid()).first()
    if customer is None:
        abort(404)
    integration = _integration_for()
    if integration is None:
        flash("اربط رقم واتساب شركتك أولًا من إعدادات واتساب.",
              "error")
        return redirect(url_for("settings_whatsapp.index"))
    try:
        conv = inbox.start_conversation(
            _cid(), integration, customer.phone, customer=customer,
            actor_id=current_user.id)
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("customers.view",
                                customer_id=customer.id))
    return redirect(url_for("whatsapp_inbox.detail",
                            conv_id=conv.id))


# ─── Templates ──────────────────────────────────────────────────
@bp.route("/templates")
@login_required
@require_permission("whatsapp.manage")
def templates():
    rows = (WhatsAppTemplate.query.filter_by(company_id=_cid())
            .order_by(WhatsAppTemplate.name).all())
    from app.services.whatsapp_starter import starter_status
    return render_template(
        "whatsapp/templates.html", templates=rows,
        integrations=WhatsAppIntegration.for_company(_cid()),
        pack=inbox.ARABIC_TEMPLATE_PACK,
        starter=starter_status(_cid()))


def _buttons_from_form(form):
    buttons = []
    for i in range(1, 5):
        text = (form.get(f"button_text_{i}") or "").strip()
        if not text:
            continue
        buttons.append({
            "type": form.get(f"button_type_{i}") or "quick_reply",
            "text": text,
            "url": (form.get(f"button_url_{i}") or "").strip(),
            "phone": (form.get(f"button_phone_{i}") or "").strip()})
    return buttons


@bp.route("/templates/create", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def template_create():
    integration = WhatsAppIntegration.query.filter_by(
        id=request.form.get("integration_id", type=int),
        company_id=_cid()).first() or _integration_for()
    if integration is None:
        flash("اربط رقم واتساب أولًا.", "error")
        return redirect(url_for("settings_whatsapp.index"))
    labels = [request.form.get(f"variable_label_{i}") or ""
              for i in range(1, 7)]
    try:
        template = inbox.create_template(
            _cid(), integration,
            request.form.get("name") or "",
            request.form.get("body") or "",
            language=(request.form.get("language") or "ar").strip(),
            category=request.form.get("category") or "UTILITY",
            header=(request.form.get("header") or "").strip() or None,
            footer=(request.form.get("footer") or "").strip() or None,
            buttons=_buttons_from_form(request.form),
            variable_labels=labels, actor_id=current_user.id,
            submit=request.form.get("submit") == "1")
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("whatsapp_inbox.templates"))
    flash(f"القالب «{template.name}»: {template.status_label_ar}.",
          "success")
    return redirect(url_for("whatsapp_inbox.templates"))


@bp.route("/templates/sync", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def template_sync():
    integration = _integration_for()
    if integration is None:
        flash("اربط رقم واتساب أولًا.", "error")
        return redirect(url_for("settings_whatsapp.index"))
    try:
        count = inbox.sync_templates(integration)
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("whatsapp_inbox.templates"))
    flash(f"تمت مزامنة {count} قالبًا من Meta بحالات اعتمادها.",
          "success")
    return redirect(url_for("whatsapp_inbox.templates"))


# MARSOUD-WHATSAPP-STARTER-01 — «إضافة الأساسيات الجاهزة»: seeds
# draft templates + quick replies + disabled example rules +
# welcome routing + starter knowledge + tags. Sends nothing and
# submits nothing to Meta; idempotent on re-click.
@bp.route("/starter-pack", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def starter_pack():
    from app.services.whatsapp_starter import install_starter_pack
    try:
        summary = install_starter_pack(
            _cid(), integration=_integration_for(),
            actor_id=current_user.id)
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("whatsapp_inbox.templates"))
    added = (len(summary["templates_created"])
             + summary["quick_replies_created"]
             + summary["rules_created"]
             + summary["knowledge_created"]
             + len(summary["tags_added"]))
    if added:
        flash("تمت إضافة الأساسيات الجاهزة ✅ قوالب مسودة "
              f"{len(summary['templates_created'])}، ردود جاهزة "
              f"{summary['quick_replies_created']}، قواعد أمثلة "
              f"معطلة {summary['rules_created']}، أسئلة معرفة "
              f"{summary['knowledge_created']}. لم يُرسل أي شيء "
              "ولم يُقدَّم أي قالب لاعتماد Meta — راجع كل قالب "
              "وقدّمه بنفسك عندما تجهز.", "success")
    else:
        flash("الأساسيات الجاهزة موجودة عندك أصلًا — لم نضف "
              "أي شيء مكرر، ولم يُرسل أو يُقدَّم أي شيء.",
              "success")
    return redirect(url_for("whatsapp_inbox.templates"))


@bp.route("/templates/pack", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def template_pack():
    integration = _integration_for()
    if integration is None:
        flash("اربط رقم واتساب أولًا.", "error")
        return redirect(url_for("settings_whatsapp.index"))
    try:
        created = inbox.install_arabic_pack(
            _cid(), integration, actor_id=current_user.id)
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("whatsapp_inbox.templates"))
    flash(f"تم تقديم {len(created)} قوالب عربية جاهزة لاعتماد "
          "Meta — تابع حالتها هنا بعد المزامنة.", "success")
    return redirect(url_for("whatsapp_inbox.templates"))


@bp.route("/templates/<int:template_id>/submit", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def template_submit(template_id):
    template = WhatsAppTemplate.query.filter_by(
        id=template_id, company_id=_cid()).first()
    if template is None:
        abort(404)
    integration = WhatsAppIntegration.query.filter_by(
        id=template.integration_id, company_id=_cid()).first() \
        or _integration_for()
    try:
        inbox.submit_template(template, integration)
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("whatsapp_inbox.templates"))
    flash(f"القالب «{template.name}»: {template.status_label_ar}.",
          "success")
    return redirect(url_for("whatsapp_inbox.templates"))


# ─── Inbox settings: welcome / OOO / SLA / test / quick replies ─
@bp.route("/settings", methods=["GET", "POST"])
@login_required
@require_permission("whatsapp.manage")
def settings():
    integration = _integration_for()
    if integration is None:
        flash("اربط رقم واتساب شركتك أولًا.", "error")
        return redirect(url_for("settings_whatsapp.index"))
    if request.method == "POST":
        form = request.form
        integration.welcome_enabled = \
            form.get("welcome_enabled") == "1"
        integration.welcome_text = \
            (form.get("welcome_text") or "").strip() or None
        departments = []
        for line in (form.get("departments") or "").splitlines():
            title = line.strip()
            if title:
                departments.append({"id": title, "title": title})
        integration.departments_json = json.dumps(
            departments, ensure_ascii=False)
        integration.ooo_enabled = form.get("ooo_enabled") == "1"
        integration.ooo_text = \
            (form.get("ooo_text") or "").strip() or None
        integration.work_start = \
            (form.get("work_start") or "09:00").strip()[:5]
        integration.work_end = \
            (form.get("work_end") or "18:00").strip()[:5]
        try:
            integration.sla_first_response_minutes = min(
                10080, max(5, int(
                    form.get("sla_minutes") or 60)))
        except ValueError:
            integration.sla_first_response_minutes = 60
        integration.test_mode = form.get("test_mode") == "1"
        integration.test_phone = \
            (form.get("test_phone") or "").strip()[:32] or None
        db.session.commit()
        flash("تم حفظ إعدادات الصندوق.", "success")
        return redirect(url_for("whatsapp_inbox.settings"))
    from app.services.whatsapp_starter import starter_status
    return render_template(
        "whatsapp/settings.html", integration=integration,
        starter=starter_status(_cid()),
        departments=inbox.departments_of(integration),
        quick_replies=(WhatsAppQuickReply.query.filter_by(
            company_id=_cid())
            .order_by(WhatsAppQuickReply.title).all()))


@bp.route("/settings/quick-replies", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def quick_reply_create():
    title = (request.form.get("title") or "").strip()
    body = (request.form.get("body") or "").strip()
    if not title or not body:
        flash("اكتب عنوان الرد الجاهز ونصه.", "error")
        return redirect(url_for("whatsapp_inbox.settings"))
    db.session.add(WhatsAppQuickReply(
        company_id=_cid(), title=title[:120], body=body,
        department=(request.form.get("department") or "").strip()
        or None, created_by_id=current_user.id))
    db.session.commit()
    flash("تمت إضافة الرد الجاهز.", "success")
    return redirect(url_for("whatsapp_inbox.settings"))


@bp.route("/settings/quick-replies/<int:reply_id>/delete",
          methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def quick_reply_delete(reply_id):
    row = WhatsAppQuickReply.query.filter_by(
        id=reply_id, company_id=_cid()).first()
    if row is None:
        abort(404)
    db.session.delete(row)
    db.session.commit()
    flash("تم حذف الرد الجاهز.", "success")
    return redirect(url_for("whatsapp_inbox.settings"))


@bp.route("/test-send", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def test_send():
    integration = _integration_for()
    if integration is None:
        flash("اربط رقم واتساب أولًا.", "error")
        return redirect(url_for("settings_whatsapp.index"))
    try:
        message = inbox.send_test_message(
            integration, actor_id=current_user.id)
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("whatsapp_inbox.settings"))
    if message.status == "sent":
        flash("أُرسلت الرسالة التجريبية لرقم اختبار شركتك فقط ✅",
              "success")
    else:
        flash("الرسالة التجريبية: " + message.status_label_ar
              + (f" — {message.error_message}"
                 if message.error_message else ""), "warning")
    return redirect(url_for("whatsapp_inbox.settings"))


# ─── Queue / dead-letter / webhook replay ───────────────────────
@bp.route("/queue")
@login_required
@require_permission("whatsapp.manage")
def queue():
    rows = (WhatsAppSendQueue.query.filter_by(company_id=_cid())
            .order_by(WhatsAppSendQueue.id.desc()).limit(100).all())
    events = (WhatsAppWebhookEvent.query.filter_by(
        company_id=_cid())
        .order_by(WhatsAppWebhookEvent.id.desc()).limit(50).all())
    return render_template("whatsapp/queue.html", rows=rows,
                           events=events)


@bp.route("/queue/<int:queue_id>/retry", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def queue_retry(queue_id):
    try:
        result = inbox.retry_dead_letter(queue_id, _cid())
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("whatsapp_inbox.queue"))
    flash("إعادة المحاولة: " + {
        "sent": "تم الإرسال ✅", "queued": "ما زالت في الطابور، "
        "ستُحاول مجددًا تلقائيًا.",
        "dead": "فشلت مجددًا وبقيت في قائمة الفشل."}.get(
            result, result), "success" if result == "sent"
        else "warning")
    return redirect(url_for("whatsapp_inbox.queue"))


@bp.route("/webhook-events/<int:event_id>/replay",
          methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def webhook_replay(event_id):
    try:
        stats = inbox.replay_webhook_event(event_id, _cid())
    except WhatsAppError as exc:
        flash(str(exc), "error")
        return redirect(url_for("whatsapp_inbox.queue"))
    flash(f"أُعيد تشغيل الحدث بأمان (رسائل جديدة: "
          f"{stats.get('messages', 0)}، مكررة تم تجاهلها: "
          f"{stats.get('duplicates', 0)}).", "success")
    return redirect(url_for("whatsapp_inbox.queue"))
