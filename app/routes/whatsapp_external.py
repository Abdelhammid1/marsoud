"""MARSOUD-WHATSAPP-EXTERNAL-01 (Abdelhamid 2026-12-17) — batch 5
routes: external-systems settings (company), the external API
(scoped keys), and the embeddable widget (short-lived signed
token, framing restricted to registered domains).

Simple Arabic, one primary action per screen, advanced folded,
AJAX where it fits (normal forms still work). No new sidebar link
(CRM section at the 6 cap) — reached from the inbox header.
Settings need whatsapp.manage; the API authenticates by key only
(company comes from the key); the widget by its signed token only.
"""
from functools import wraps

from flask import (Blueprint, abort, flash, g, jsonify, make_response,
                   redirect, render_template, request, session,
                   url_for)
from flask_login import current_user, login_required

from app import db
from app.models import (Company, User, WhatsAppConversation,
                        WhatsAppExternalApiKey, WhatsAppExternalEvent,
                        WhatsAppExternalIdentity,
                        WhatsAppExternalSystem, WhatsAppIntegration,
                        WhatsAppMessage, user_companies)
from app.models.whatsapp import EXT_SCOPE_LABELS_AR
from app.services import whatsapp_external as ext
from app.services.permissions import require_permission
from app.services.whatsapp_foundation import WhatsAppError, audit
from app.services.whatsapp_inbox import window_state

bp = Blueprint("whatsapp_external", __name__, url_prefix="/whatsapp")
api_bp = Blueprint("whatsapp_external_api", __name__,
                   url_prefix="/api/whatsapp/external")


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


def _system_or_404(system_id):
    system = WhatsAppExternalSystem.query.filter_by(
        id=system_id, company_id=_cid()).first()
    if system is None:
        abort(404)
    return system


# ─── Company settings ───────────────────────────────────────────
@bp.route("/external")
@login_required
@require_permission("whatsapp.manage")
def external_settings():
    company = db.session.get(Company, _cid())
    systems = (WhatsAppExternalSystem.query.filter_by(
        company_id=_cid()).order_by(
            WhatsAppExternalSystem.id).all())
    keys = {}
    identities = {}
    for system in systems:
        keys[system.id] = (WhatsAppExternalApiKey.query.filter_by(
            system_id=system.id)
            .order_by(WhatsAppExternalApiKey.id.desc()).all())
        identities[system.id] = \
            WhatsAppExternalIdentity.query.filter_by(
                system_id=system.id).count()
    events = (WhatsAppExternalEvent.query.filter_by(
        company_id=_cid())
        .order_by(WhatsAppExternalEvent.id.desc()).limit(30).all())
    integrations = WhatsAppIntegration.for_company(_cid())
    # Secrets/keys are shown exactly once, right after creation.
    new_secret = session.pop("_wa_ext_new_secret", None)
    new_key = session.pop("_wa_ext_new_key", None)
    return render_template(
        "whatsapp/external.html", company=company, systems=systems,
        keys=keys, identities=identities, events=events,
        integrations=integrations, scopes=EXT_SCOPE_LABELS_AR,
        new_secret=new_secret, new_key=new_key,
        api_base=request.host_url.rstrip("/") +
        "/api/whatsapp/external",
        widget_base=request.host_url.rstrip("/") +
        "/whatsapp/widget")


@bp.route("/external/company-toggle", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def external_company_toggle():
    company = db.session.get(Company, _cid())
    company.whatsapp_external_enabled = not bool(
        company.whatsapp_external_enabled)
    audit(_cid(), "external_company_toggle",
          actor_id=current_user.id,
          detail="on" if company.whatsapp_external_enabled else "off")
    db.session.commit()
    return _ok("تكامل الأنظمة الخارجية "
               + ("يعمل الآن." if company.whatsapp_external_enabled
                  else "توقف — المفاتيح والأحداث والودجت متوقفة، "
                       "والصندوق اليدوي يعمل كالمعتاد."),
               url_for("whatsapp_external.external_settings"))


@bp.route("/external/systems", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def external_system_create():
    back = url_for("whatsapp_external.external_settings")
    try:
        system, secret = ext.create_system(
            _cid(), request.form.get("name"),
            source_key=request.form.get("source_key"),
            integration_id=request.form.get(
                "integration_id", type=int),
            webhook_url=request.form.get("webhook_url"),
            allowed_origins=request.form.get("allowed_origins"),
            rate_limit_per_minute=request.form.get(
                "rate_limit_per_minute", type=int) or 60,
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    session["_wa_ext_new_secret"] = {
        "system": system.name, "secret": secret}
    return _ok(f"تم تسجيل نظام «{system.name}». انسخ سر توقيع "
               "الأحداث الظاهر الآن — لن يظهر مرة أخرى.",
               back, {"system_id": system.id})


@bp.route("/external/systems/<int:system_id>/save", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def external_system_save(system_id):
    system = _system_or_404(system_id)
    back = url_for("whatsapp_external.external_settings")
    webhook_url = (request.form.get("webhook_url") or "").strip()
    if webhook_url and not webhook_url.startswith("https://"):
        return _fail("رابط استقبال الأحداث لازم يبدأ بـ https://.",
                     back)
    integration_id = request.form.get("integration_id", type=int)
    if integration_id:
        row = WhatsAppIntegration.query.filter_by(
            id=integration_id, company_id=_cid()).first()
        if row is None:
            return _fail("رقم الواتساب المختار لا يخص شركتك.", back)
        system.integration_id = row.id
    else:
        system.integration_id = None
    system.name = (request.form.get("name") or system.name) \
        .strip()[:120] or system.name
    system.webhook_url = webhook_url[:500] or None
    system.allowed_origins = (request.form.get("allowed_origins")
                              or "").strip() or None
    system.rate_limit_per_minute = max(1, min(600, request.form.get(
        "rate_limit_per_minute", type=int) or 60))
    system.is_enabled = bool(request.form.get("is_enabled"))
    db.session.commit()
    audit(_cid(), "external_system_save", actor_id=current_user.id,
          detail=system.source_key)
    db.session.commit()
    return _ok(f"تم حفظ إعدادات نظام «{system.name}».", back)


@bp.route("/external/systems/<int:system_id>/rotate-secret",
          methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def external_rotate_secret(system_id):
    system = _system_or_404(system_id)
    secret = ext.rotate_webhook_secret(system,
                                       actor_id=current_user.id)
    session["_wa_ext_new_secret"] = {"system": system.name,
                                     "secret": secret}
    return _ok("تم تدوير سر التوقيع. حدّثه في نظامك الخارجي — "
               "السر القديم لم يعد يعمل، والجديد ظاهر الآن مرة "
               "واحدة فقط.",
               url_for("whatsapp_external.external_settings"))


@bp.route("/external/systems/<int:system_id>/keys", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def external_key_create(system_id):
    system = _system_or_404(system_id)
    back = url_for("whatsapp_external.external_settings")
    try:
        row, raw = ext.create_api_key(
            system, request.form.get("name"),
            request.form.getlist("scopes"),
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    session["_wa_ext_new_key"] = {"system": system.name,
                                  "key": raw,
                                  "prefix": row.key_prefix}
    return _ok("تم إنشاء المفتاح. انسخه الآن — لن يظهر مرة أخرى.",
               back, {"key_prefix": row.key_prefix})


def _key_or_404(key_id):
    row = WhatsAppExternalApiKey.query.filter_by(
        id=key_id, company_id=_cid()).first()
    if row is None:
        abort(404)
    return row


@bp.route("/external/keys/<int:key_id>/rotate", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def external_key_rotate(key_id):
    row = _key_or_404(key_id)
    new_row, raw = ext.rotate_api_key(row,
                                      actor_id=current_user.id)
    session["_wa_ext_new_key"] = {"system": row.system.name,
                                  "key": raw,
                                  "prefix": new_row.key_prefix}
    return _ok("تم تدوير المفتاح — القديم توقف فورًا، والجديد "
               "ظاهر الآن مرة واحدة فقط. حدّثه في نظامك الخارجي.",
               url_for("whatsapp_external.external_settings"))


@bp.route("/external/keys/<int:key_id>/revoke", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def external_key_revoke(key_id):
    row = _key_or_404(key_id)
    ext.revoke_api_key(row, actor_id=current_user.id)
    return _ok(f"تم إلغاء المفتاح {row.key_prefix}… نهائيًا.",
               url_for("whatsapp_external.external_settings"))


@bp.route("/external/events/<int:event_id>/retry", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def external_event_retry(event_id):
    back = url_for("whatsapp_external.external_settings")
    try:
        status = ext.retry_event(event_id, _cid())
    except WhatsAppError as exc:
        return _fail(str(exc), back)
    return _ok("أُعيد إرسال الحدث ووصل لنظامك الخارجي."
               if status == "sent" else
               "حاولنا مجددًا ولم يصل بعد — راجع سجل الأحداث "
               "وتأكد أن نظامك يستقبل على الرابط المسجل.",
               back, {"status": status})


# ─── External API (scoped keys; company comes from the key) ─────
def _api_err(exc):
    status = getattr(exc, "status", 400)
    return jsonify({"ok": False,
                    "error": {"code": getattr(exc, "code", "error"),
                              "message": str(exc)}}), status


def api_scoped(scope, action):
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            auth = request.headers.get("Authorization", "")
            raw = auth[7:].strip() if auth.startswith("Bearer ") \
                else request.headers.get("X-Api-Key")
            system = key = None
            try:
                system, key = ext.authenticate_key(raw)
                ext.require_scope(key, scope)
                ext.check_rate_limit(system, key)
                g.ext_system, g.ext_key = system, key
                resp = fn(*args, **kwargs)
            except WhatsAppError as exc:
                db.session.rollback()
                if system is not None:
                    ext.log_api_call(system, key, action,
                                     getattr(exc, "status", 400),
                                     str(exc))
                return _api_err(exc)
            status = resp[1] if isinstance(resp, tuple) else \
                getattr(resp, "status_code", 200)
            ext.log_api_call(system, key, action, status)
            return resp
        return wrapper
    return deco


def _body():
    return request.get_json(silent=True) or {}


@api_bp.route("/conversations")
@api_scoped("whatsapp:read", "list_conversations")
def api_conversations():
    rows = ext.list_conversations(
        g.ext_system,
        limit=request.args.get("limit", type=int) or 50,
        external_customer_id=request.args.get(
            "external_customer_id"))
    return jsonify({"ok": True, "conversations": rows})


@api_bp.route("/conversations/<int:conversation_id>")
@api_scoped("whatsapp:read", "get_conversation")
def api_conversation(conversation_id):
    return jsonify({"ok": True, "conversation": ext.get_conversation(
        g.ext_system, conversation_id)})


@api_bp.route("/conversations", methods=["POST"])
@api_scoped("whatsapp:send", "start_conversation")
def api_start_conversation():
    body = _body()
    conv = ext.start_external_conversation(
        g.ext_system, phone=body.get("phone"),
        external_customer_id=body.get("external_customer_id"),
        display_name=body.get("name"), lead_id=body.get("lead_id"),
        customer_id=body.get("customer_id"))
    return jsonify({"ok": True,
                    "conversation": ext.conversation_json(conv)}), 201


@api_bp.route("/identity", methods=["POST"])
@api_scoped("whatsapp:send", "link_identity")
def api_link_identity():
    body = _body()
    identity = ext.link_identity(
        g.ext_system, body.get("external_customer_id"),
        phone=body.get("phone"), display_name=body.get("name"),
        lead_id=body.get("lead_id"),
        customer_id=body.get("customer_id"))
    return jsonify({"ok": True, "identity": {
        "external_customer_id": identity.external_customer_id,
        "lead_id": identity.lead_id,
        "customer_id": identity.customer_id,
        "conversation_id": identity.conversation_id,
        "wa_id": identity.wa_id}})


@api_bp.route("/conversations/<int:conversation_id>/messages",
              methods=["POST"])
@api_scoped("whatsapp:send", "send_message")
def api_send_message(conversation_id):
    body = _body()
    message = ext.send_external_text(
        g.ext_system, conversation_id, body.get("body") or "")
    return jsonify({"ok": True,
                    "message": ext.message_json(message)}), 201


@api_bp.route("/conversations/<int:conversation_id>/template",
              methods=["POST"])
@api_scoped("whatsapp:send", "send_template")
def api_send_template(conversation_id):
    body = _body()
    message = ext.send_external_template(
        g.ext_system, conversation_id,
        body.get("template_name") or body.get("template") or "",
        params=body.get("params") or [],
        language=body.get("language"))
    return jsonify({"ok": True,
                    "message": ext.message_json(message)}), 201


@api_bp.route("/widget-token", methods=["POST"])
@api_scoped("whatsapp:read", "widget_token")
def api_widget_token():
    """Mint a short-lived widget token for one employee. Replying
    inside the widget needs the key to also carry whatsapp:send."""
    body = _body()
    system = g.ext_system
    user = None
    if body.get("user_id"):
        user = db.session.get(User, body["user_id"])
    elif body.get("email"):
        user = User.query.filter_by(
            email=str(body["email"]).strip().lower()).first()
    member = False
    if user is not None and user.is_active:
        member = db.session.execute(
            user_companies.select().where(
                user_companies.c.user_id == user.id,
                user_companies.c.company_id == system.company_id)
        ).first() is not None
    if not member:
        raise ext.ExternalError(
            "الموظف غير موجود ضمن الشركة. أرسل user_id أو email "
            "لموظف في الشركة.", status=404, code="user_not_found")
    token, exp = ext.mint_widget_token(
        system, user, minutes=body.get("minutes") or 15,
        can_reply="whatsapp:send" in g.ext_key.scope_set)
    return jsonify({
        "ok": True, "token": token, "expires_at": exp,
        "widget_url": request.host_url.rstrip("/") +
        f"/whatsapp/widget?token={token}"})


# ─── Embeddable widget (signed token; framing restricted) ───────
def _widget_response(html, system=None, status=200):
    resp = make_response(html, status)
    ancestors = ext.frame_ancestors_value(system) if system \
        else "'self'"
    resp.headers["Content-Security-Policy"] = \
        f"frame-ancestors {ancestors}"
    resp.headers.pop("X-Frame-Options", None)
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _widget_auth():
    token = request.args.get("token") or \
        request.form.get("token") or ""
    system, user, claims = ext.verify_widget_token(token)
    return system, user, claims, token


@bp.route("/widget")
def widget_index():
    try:
        system, user, claims, token = _widget_auth()
    except WhatsAppError as exc:
        return _widget_response(render_template(
            "whatsapp/widget_error.html", message=str(exc)),
            status=getattr(exc, "status", 401))
    conversations = ext.widget_conversations(system)
    return _widget_response(render_template(
        "whatsapp/widget.html", system=system, user=user,
        claims=claims, token=token, conversations=conversations,
        conversation=None, messages=[]), system=system)


@bp.route("/widget/<int:conversation_id>")
def widget_conversation(conversation_id):
    try:
        system, user, claims, token = _widget_auth()
        conv = ext._own_conversation(system, conversation_id)
    except WhatsAppError as exc:
        return _widget_response(render_template(
            "whatsapp/widget_error.html", message=str(exc)),
            status=getattr(exc, "status", 401))
    messages = (WhatsAppMessage.query.filter_by(
        conversation_id=conv.id, company_id=system.company_id)
        .order_by(WhatsAppMessage.id.desc()).limit(80).all())
    if conv.unread_count:
        conv.unread_count = 0
        db.session.commit()
    return _widget_response(render_template(
        "whatsapp/widget.html", system=system, user=user,
        claims=claims, token=token,
        conversations=ext.widget_conversations(system),
        conversation=conv, messages=list(reversed(messages)),
        window=window_state(conv)), system=system)


@bp.route("/widget/<int:conversation_id>/reply", methods=["POST"])
def widget_reply(conversation_id):
    try:
        system, user, claims, token = _widget_auth()
    except WhatsAppError as exc:
        if _wants_json():
            return jsonify({"ok": False, "error": str(exc)}), \
                getattr(exc, "status", 401)
        return _widget_response(render_template(
            "whatsapp/widget_error.html", message=str(exc)),
            status=getattr(exc, "status", 401))
    back = url_for("whatsapp_external.widget_conversation",
                   conversation_id=conversation_id, token=token)
    try:
        message = ext.widget_reply(
            system, user, claims, conversation_id,
            request.form.get("body") or
            (_body().get("body") if request.is_json else ""))
    except WhatsAppError as exc:
        if _wants_json():
            resp = jsonify({"ok": False, "error": str(exc)})
            resp.status_code = getattr(exc, "status", 400)
            resp.headers["Content-Security-Policy"] = \
                "frame-ancestors " + ext.frame_ancestors_value(system)
            return resp
        flash(str(exc), "error")
        return redirect(back)
    audit(system.company_id, "external_widget_reply",
          actor_id=user.id, detail=f"conv:{conversation_id}")
    db.session.commit()
    if _wants_json():
        resp = jsonify({"ok": True,
                        "message": ext.message_json(message)})
        resp.headers["Content-Security-Policy"] = \
            "frame-ancestors " + ext.frame_ancestors_value(system)
        return resp
    return redirect(back)
