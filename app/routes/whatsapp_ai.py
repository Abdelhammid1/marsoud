"""MARSOUD-WHATSAPP-AI-01 (Abdelhamid 2026-12-17) — batch 4
routes: smart-reply settings + knowledge base, draft approval in
the conversation, instant pause/resume, on-demand translation.

Simple Arabic, one primary action per screen, advanced folded,
AJAX where it fits (normal forms still work). No new sidebar
link (CRM section at the 6 cap) — reached from the inbox header.
Drafts are approved by staff with whatsapp.reply; settings and
knowledge need whatsapp.manage.
"""
from flask import (Blueprint, abort, flash, g, jsonify, redirect,
                   render_template, request, url_for)
from flask_login import current_user, login_required

from app import db
from app.models import (WhatsAppAiDraft, WhatsAppAiKnowledge,
                        WhatsAppConversation, WhatsAppIntegration,
                        WhatsAppMessage)
from app.models.whatsapp_integration import AI_MODE_LABELS_AR
from app.services import whatsapp_ai as ai
from app.services import whatsapp_inbox as inbox
from app.services.permissions import has_permission, require_permission
from app.services.whatsapp_foundation import WhatsAppError, audit

bp = Blueprint("whatsapp_ai", __name__, url_prefix="/whatsapp")


def _cid():
    return g.active_company.id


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


def _integration(integration_id=None, conv=None):
    if integration_id:
        row = WhatsAppIntegration.query.filter_by(
            id=integration_id, company_id=_cid()).first()
        if row:
            return row
    if conv is not None and conv.integration_id:
        row = WhatsAppIntegration.query.filter_by(
            id=conv.integration_id, company_id=_cid()).first()
        if row:
            return row
    return WhatsAppIntegration.default_for_company(_cid())


def _int(form, name, default, low, high):
    try:
        return min(high, max(low, int(form.get(name) or default)))
    except ValueError:
        return default


# ─── Settings + knowledge base ──────────────────────────────────
@bp.route("/ai")
@login_required
@require_permission("whatsapp.manage")
def ai_settings():
    integration = _integration(
        request.args.get("integration_id", type=int))
    if integration is None:
        flash("اربط رقم واتساب شركتك أولًا من إعدادات واتساب.",
              "error")
        return redirect(url_for("settings_whatsapp.index"))
    knowledge = (WhatsAppAiKnowledge.query.filter_by(
        company_id=_cid())
        .order_by(WhatsAppAiKnowledge.id.desc()).all())
    drafts = (WhatsAppAiDraft.query.filter_by(
        company_id=_cid(), status="draft")
        .order_by(WhatsAppAiDraft.id.desc()).limit(20).all())
    return render_template(
        "whatsapp/ai.html", company=g.active_company,
        integration=integration,
        integrations=WhatsAppIntegration.for_company(_cid()),
        knowledge=knowledge, drafts=drafts, modes=AI_MODE_LABELS_AR)


@bp.route("/ai/settings", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def ai_settings_save():
    integration = _integration(
        request.form.get("integration_id", type=int))
    if integration is None:
        return _fail("اربط رقم واتساب أولًا.",
                     url_for("settings_whatsapp.index"))
    form = request.form
    company = g.active_company
    company.whatsapp_ai_enabled = \
        form.get("company_ai_enabled") == "1"
    integration.ai_enabled = form.get("ai_enabled") == "1"
    mode = form.get("ai_mode") or "draft"
    integration.ai_mode = mode if mode in AI_MODE_LABELS_AR \
        else "draft"
    integration.ai_instructions = \
        (form.get("ai_instructions") or "").strip()[:8000] or None
    integration.ai_tone = \
        (form.get("ai_tone") or "").strip()[:200] or None
    integration.ai_handoff_keywords = \
        (form.get("ai_handoff_keywords") or "").strip()[:2000] or None
    integration.ai_handoff_on_final_price = \
        form.get("ai_handoff_on_final_price") == "1"
    integration.ai_handoff_on_complaint = \
        form.get("ai_handoff_on_complaint") == "1"
    integration.ai_escalate_angry = \
        form.get("ai_escalate_angry") == "1"
    integration.ai_update_lead_stage = \
        form.get("ai_update_lead_stage") == "1"
    integration.ai_respect_work_hours = \
        form.get("ai_respect_work_hours") == "1"
    integration.ai_work_start = \
        (form.get("ai_work_start") or "").strip()[:5] or None
    integration.ai_work_end = \
        (form.get("ai_work_end") or "").strip()[:5] or None
    integration.ai_max_per_conversation = _int(
        form, "ai_max_per_conversation", 20, 1, 500)
    integration.ai_max_per_day = _int(
        form, "ai_max_per_day", 100, 1, 10000)
    audit(_cid(), "ai_settings_saved", integration_id=integration.id,
          actor_id=current_user.id,
          detail=f"company_on={company.whatsapp_ai_enabled} "
                 f"number_on={integration.ai_enabled} "
                 f"mode={integration.ai_mode}")
    db.session.commit()
    return _ok("تم حفظ إعدادات الرد الذكي ✅",
               url_for("whatsapp_ai.ai_settings",
                       integration_id=integration.id))


@bp.route("/ai/knowledge", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def knowledge_create():
    title = (request.form.get("title") or "").strip()
    body = (request.form.get("body") or "").strip()
    back = url_for("whatsapp_ai.ai_settings")
    if not title or not body:
        return _fail("اكتب عنوان المعلومة ونصها أولًا.", back)
    scope = request.form.get("scope") or "company"
    integration = _integration(
        request.form.get("integration_id", type=int))
    row = WhatsAppAiKnowledge(
        company_id=_cid(), title=title[:200], body=body[:8000],
        integration_id=(integration.id
                        if scope == "number" and integration
                        else None),
        source_system=((request.form.get("source_system") or "")
                       .strip()[:40]
                       or (integration.source_system
                           if integration else "marsoud")),
        created_by_id=current_user.id)
    db.session.add(row)
    audit(_cid(), "ai_knowledge_added", actor_id=current_user.id,
          detail=title[:120])
    db.session.commit()
    return _ok("أُضيفت المعلومة لقاعدة معرفة الرد الذكي ✅", back,
               {"id": row.id})


# MARSOUD-WHATSAPP-STARTER-01 — starter knowledge is seeded
# disabled with placeholders; editing is how the company makes it
# theirs before switching it on.
@bp.route("/ai/knowledge/<int:row_id>/edit", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def knowledge_edit(row_id):
    row = WhatsAppAiKnowledge.query.filter_by(
        id=row_id, company_id=_cid()).first()
    if row is None:
        abort(404)
    title = (request.form.get("title") or "").strip()
    body = (request.form.get("body") or "").strip()
    back = url_for("whatsapp_ai.ai_settings")
    if not title or not body:
        return _fail("اكتب عنوان المعلومة ونصها أولًا.", back)
    row.title = title[:200]
    row.body = body[:8000]
    audit(_cid(), "ai_knowledge_edited", actor_id=current_user.id,
          detail=row.title[:120])
    db.session.commit()
    return _ok("تم حفظ تعديل المعلومة ✅ فعّلها بزر «تشغيل» "
               "عندما تجهز.", back, {"id": row.id})


@bp.route("/ai/knowledge/<int:row_id>/toggle", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def knowledge_toggle(row_id):
    row = WhatsAppAiKnowledge.query.filter_by(
        id=row_id, company_id=_cid()).first()
    if row is None:
        abort(404)
    row.is_enabled = not row.is_enabled
    db.session.commit()
    return _ok("المعلومة الآن: "
               + ("تعمل" if row.is_enabled else "موقوفة"),
               url_for("whatsapp_ai.ai_settings"),
               {"is_enabled": row.is_enabled})


@bp.route("/ai/knowledge/<int:row_id>/delete", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def knowledge_delete(row_id):
    row = WhatsAppAiKnowledge.query.filter_by(
        id=row_id, company_id=_cid()).first()
    if row is None:
        abort(404)
    db.session.delete(row)
    audit(_cid(), "ai_knowledge_deleted", actor_id=current_user.id,
          detail=row.title[:120])
    db.session.commit()
    return _ok("حُذفت المعلومة من قاعدة المعرفة.",
               url_for("whatsapp_ai.ai_settings"))


# ─── Drafts + instant switches inside the conversation ──────────
def _draft_or_404(draft_id):
    draft = WhatsAppAiDraft.query.filter_by(
        id=draft_id, company_id=_cid()).first()
    if draft is None:
        abort(404)
    _conv_or_404(draft.conversation_id)  # visibility (assignee/all)
    return draft


@bp.route("/<int:conv_id>/ai/drafts/<int:draft_id>/approve",
          methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def draft_approve(conv_id, draft_id):
    conv = _conv_or_404(conv_id)
    draft = _draft_or_404(draft_id)
    if draft.conversation_id != conv.id:
        abort(404)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        ai.approve_draft(
            draft, _integration(conv=conv),
            actor_id=current_user.id,
            body=(request.form.get("body") or "").strip() or None)
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    return _ok("تم إرسال الرد الذكي بعد اعتمادك ✅", back,
               {"id": draft.id, "status": draft.status})


@bp.route("/<int:conv_id>/ai/drafts/<int:draft_id>/reject",
          methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def draft_reject(conv_id, draft_id):
    conv = _conv_or_404(conv_id)
    draft = _draft_or_404(draft_id)
    if draft.conversation_id != conv.id:
        abort(404)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        ai.reject_draft(draft, actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    return _ok("رُفضت المسودة — لن تصل للعميل. رد بنفسك متى شئت.",
               back, {"id": draft.id, "status": draft.status})


@bp.route("/<int:conv_id>/ai/toggle", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def conversation_toggle(conv_id):
    """Instant pause/resume for THIS conversation."""
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    if conv.ai_state == "on":
        ai.pause_conversation(conv, actor_id=current_user.id)
        message = "أُوقف الرد الذكي في هذه المحادثة فورًا ⏸️"
    else:
        ai.resume_conversation(conv, actor_id=current_user.id)
        message = "عاد الرد الذكي للعمل في هذه المحادثة ▶️"
    return _ok(message, back, {"ai_state": conv.ai_state})


@bp.route("/<int:conv_id>/ai/translate/<int:message_id>",
          methods=["POST"])
@login_required
@require_permission("whatsapp.view")
def translate(conv_id, message_id):
    conv = _conv_or_404(conv_id)
    message = WhatsAppMessage.query.filter_by(
        id=message_id, company_id=_cid(),
        conversation_id=conv.id).first()
    if message is None:
        abort(404)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        translated = ai.translate_message(
            message, conv, _integration(conv=conv), g.active_company,
            target=(request.form.get("target") or "ar")[:8])
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    except Exception:
        return _fail("تعذّرت الترجمة الآن — حاول مجددًا بعد لحظة.",
                     back)
    return _ok("تمت الترجمة ✅", back, {"translation": translated})
