"""MARSOUD-P125 + MARSOUD-WHATSAPP-FOUNDATION-01 (Abdelhamid
2026-12-17) — WhatsApp setup wizard (/settings/whatsapp).

Step-by-step, plain Arabic: 1) connect a number (Meta ids + token +
app secret, entered here by the company — never in chat, stored
encrypted, shown masked only), 2) copy the webhook URL + verify
token into Meta, 3) receiving choices (auto-create lead, assignee,
retention) with advanced settings folded. Several numbers/WABAs per
company; secrets can be rotated/deleted; blocked numbers managed.
Gate: whatsapp.manage (was a hand-rolled role check).
"""
from flask import (Blueprint, abort, flash, g, redirect,
                   render_template, request, url_for)
from flask_login import current_user, login_required

from app import db
from app.models import WhatsAppBlockedNumber, WhatsAppIntegration
from app.services.permissions import require_permission
from app.services.whatsapp_foundation import (
    WhatsAppError, audit, block_number, fetch_number_quality,
    unblock_number)
from app.services.whatsapp_sync import send_cloud_template

bp = Blueprint("settings_whatsapp", __name__,
               url_prefix="/settings/whatsapp")


def _company_id():
    return g.active_company.id


def _integration_or_404(integration_id):
    row = WhatsAppIntegration.query.filter_by(
        id=integration_id, company_id=_company_id()).first()
    if row is None:
        abort(404)
    return row


def _members(company_id):
    from app.models import User
    from app.models.user import user_companies
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == company_id)).fetchall()
    ids = [r.user_id for r in rows]
    if not ids:
        return []
    return (User.query.filter(User.id.in_(ids),
                              User.is_active.is_(True))
            .order_by(User.full_name).all())


def _apply_form(cfg, form):
    cfg.label = (form.get("label") or "").strip()[:80] or None
    cc = "".join(ch for ch in (form.get("default_country_code")
                               or "966") if ch.isdigit())
    cfg.default_country_code = (cc or "966")[:6]
    cfg.invoice_footer_note = (
        form.get("invoice_footer_note") or "").strip()[:300] or None
    cfg.is_cloud_enabled = form.get("is_cloud_enabled") == "1"
    cfg.phone_number_id = (
        form.get("phone_number_id") or "").strip()[:64] or None
    cfg.display_phone_number = (
        form.get("display_phone_number") or "").strip()[:32] or None
    cfg.waba_id = (form.get("waba_id") or "").strip()[:64] or None
    cfg.source_system = (
        form.get("source_system") or "marsoud").strip()[:40] \
        or "marsoud"
    tok = (form.get("access_token") or "").strip()
    if tok and tok != "********":
        cfg.set_access_token(tok)
    secret = (form.get("app_secret") or "").strip()
    if secret and secret != "********":
        cfg.set_app_secret(secret)
    tpl = (form.get("booking_template_name") or "").strip()[:120]
    if tpl:
        cfg.booking_template_name = tpl
    cfg.booking_template_lang = (
        form.get("booking_template_lang") or "ar").strip()[:16] or "ar"
    cfg.auto_create_lead = form.get("auto_create_lead") == "1"
    raw_assignee = form.get("default_assignee_id") or ""
    cfg.default_assignee_id = (int(raw_assignee)
                               if raw_assignee.isdigit() else None)
    try:
        cfg.retention_months = min(120, max(
            1, int(form.get("retention_months") or 24)))
    except ValueError:
        cfg.retention_months = 24
    try:
        cfg.max_per_minute = min(600, max(
            1, int(form.get("max_per_minute") or 10)))
    except ValueError:
        cfg.max_per_minute = 10
    raw_daily = (form.get("daily_limit") or "").strip()
    cfg.daily_limit = int(raw_daily) if raw_daily.isdigit() \
        and int(raw_daily) > 0 else None


@bp.route("/", methods=["GET", "POST"])
@login_required
@require_permission("whatsapp.manage")
def index():
    cid = _company_id()
    if request.method == "POST":
        # Create a new number connection (wizard step 1).
        cfg = WhatsAppIntegration(
            company_id=cid,
            is_default=not WhatsAppIntegration.query.filter_by(
                company_id=cid).first())
        cfg.ensure_webhook_identity()
        _apply_form(cfg, request.form)
        db.session.add(cfg)
        db.session.flush()
        audit(cid, "integration_create", integration_id=cfg.id,
              actor_id=current_user.id, detail=cfg.display_label)
        db.session.commit()
        flash("تمت إضافة الرقم. الخطوة التالية: انسخ رابط الاستقبال "
              "ورمز التحقق إلى إعدادات Meta كما هو موضح أسفل الرقم.",
              "success")
        return redirect(url_for("settings_whatsapp.index",
                                _anchor=f"number-{cfg.id}"))
    integrations = WhatsAppIntegration.for_company(cid)
    for cfg in integrations:
        if cfg.ensure_webhook_identity():
            db.session.commit()
    blocked = (WhatsAppBlockedNumber.query.filter_by(company_id=cid)
               .order_by(WhatsAppBlockedNumber.id.desc()).all())
    return render_template(
        "settings/whatsapp.html", integrations=integrations,
        blocked=blocked, members=_members(cid),
        superadmin_disabled=bool(
            g.active_company.whatsapp_superadmin_disabled))


@bp.route("/<int:integration_id>/save", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def save(integration_id):
    cfg = _integration_or_404(integration_id)
    _apply_form(cfg, request.form)
    if request.form.get("is_default") == "1":
        for other in WhatsAppIntegration.for_company(cfg.company_id):
            other.is_default = other.id == cfg.id
    audit(cfg.company_id, "integration_update",
          integration_id=cfg.id, actor_id=current_user.id,
          detail=cfg.display_label)
    db.session.commit()
    flash("تم حفظ إعدادات الرقم.", "success")
    return redirect(url_for("settings_whatsapp.index",
                            _anchor=f"number-{cfg.id}"))


@bp.route("/<int:integration_id>/rotate", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def rotate(integration_id):
    """Rotate webhook secret / verify token, or delete a stored
    Meta secret. Dangerous-ish: the form asks for confirmation."""
    cfg = _integration_or_404(integration_id)
    what = request.form.get("what") or ""
    if request.form.get("confirm") != "1":
        flash("فعّل مربع التأكيد أولًا حتى لا ينقطع الاستقبال "
              "بالخطأ.", "error")
        return redirect(url_for("settings_whatsapp.index",
                                _anchor=f"number-{cfg.id}"))
    messages = {
        "webhook_secret": "تم تغيير رابط الاستقبال. حدّث الرابط في "
                          "Meta الآن حتى لا تتوقف الرسائل.",
        "verify_token": "تم تغيير رمز التحقق. حدّثه في Meta عند "
                        "إعادة التحقق من الرابط.",
        "access_token": "تم حذف التوكن المحفوظ. لن يُرسل شيء حتى "
                        "تدخل توكنًا جديدًا.",
        "app_secret": "تم حذف سر التطبيق. لن تُقبل أي رسالة واردة "
                      "حتى تدخله من جديد.",
    }
    if what == "webhook_secret":
        cfg.rotate_webhook_secret()
    elif what == "verify_token":
        cfg.rotate_verify_token()
    elif what == "access_token":
        cfg.set_access_token(None)
    elif what == "app_secret":
        cfg.set_app_secret(None)
    else:
        abort(400)
    audit(cfg.company_id, f"rotate_{what}", integration_id=cfg.id,
          actor_id=current_user.id)
    db.session.commit()
    flash(messages[what], "success")
    return redirect(url_for("settings_whatsapp.index",
                            _anchor=f"number-{cfg.id}"))


@bp.route("/<int:integration_id>/delete", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def delete(integration_id):
    cfg = _integration_or_404(integration_id)
    if request.form.get("confirm") != "1":
        flash("فعّل مربع التأكيد لحذف الرقم.", "error")
        return redirect(url_for("settings_whatsapp.index"))
    from app.models import WhatsAppConversation
    if WhatsAppConversation.query.filter_by(
            integration_id=cfg.id).first():
        flash("هذا الرقم له محادثات محفوظة، فلا يمكن حذفه. أوقف "
              "تفعيله بدلًا من ذلك حتى تبقى المحادثات.", "error")
        return redirect(url_for("settings_whatsapp.index",
                                _anchor=f"number-{cfg.id}"))
    audit(cfg.company_id, "integration_delete",
          integration_id=cfg.id, actor_id=current_user.id,
          detail=cfg.display_label)
    db.session.delete(cfg)
    db.session.commit()
    flash("تم حذف الرقم.", "success")
    return redirect(url_for("settings_whatsapp.index"))


@bp.route("/<int:integration_id>/quality", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def refresh_quality(integration_id):
    cfg = _integration_or_404(integration_id)
    try:
        fetch_number_quality(cfg)
        flash(f"حالة الرقم الآن: الجودة {cfg.quality_label_ar}، "
              f"حد الإرسال {cfg.limit_label_ar}.", "success")
    except WhatsAppError as exc:
        flash(str(exc), "error")
    return redirect(url_for("settings_whatsapp.index",
                            _anchor=f"number-{cfg.id}"))


@bp.route("/<int:integration_id>/test", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def test_send(integration_id=None):
    cid = _company_id()
    phone = (request.form.get("test_phone") or "").strip()
    if not phone:
        flash("اكتب رقم موبايل لتصله رسالة الاختبار.", "error")
        return redirect(url_for("settings_whatsapp.index"))
    cfg = _integration_or_404(integration_id) if integration_id \
        else WhatsAppIntegration.get_or_create(cid)
    res = send_cloud_template(
        cid, phone, cfg.booking_template_name,
        lang_code=cfg.booking_template_lang,
        body_params=["عميل تجريبي", "اليوم 05:00 م"],
        integration=cfg)
    if res.get("ok"):
        flash("تم إرسال رسالة الاختبار بنجاح.", "success")
    else:
        flash("لم يتم الإرسال: "
              + _human_send_error(res), "error")
    return redirect(url_for("settings_whatsapp.index",
                            _anchor=f"number-{cfg.id}"))



def _human_send_error(res):
    reasons = {
        "cloud_api_disabled": "الرقم غير مفعّل أو بيانات Meta ناقصة.",
        "invalid_phone": "رقم الموبايل غير صحيح.",
        "duplicate_guard": "أُرسل لهذا الرقم قبل قليل؛ انتظر دقائق "
                           "ثم حاول مجددًا (حماية من الحظر).",
        "rate_limit_guard": "وصلت لحد الإرسال في الدقيقة؛ انتظر "
                            "قليلًا ثم حاول مجددًا.",
        "daily_limit_guard": "وصلت لحد الإرسال اليومي المضبوط "
                             "للرقم.",
        "opted_out": "هذا العميل طلب إيقاف الرسائل، فلا يمكن "
                     "الإرسال له.",
        "blocked_number": "هذا الرقم محظور في إعداداتك.",
        "superadmin_disabled": "واتساب موقوف لشركتك من إدارة "
                               "المنصة حاليًا.",
    }
    return reasons.get(res.get("skipped") or "",
                       res.get("error") or "حدث خطأ غير متوقع.")


@bp.route("/blocked/add", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def blocked_add():
    cid = _company_id()
    wa_id = "".join(ch for ch in (request.form.get("wa_id") or "")
                    if ch.isdigit())
    if len(wa_id) < 8:
        flash("اكتب رقمًا صحيحًا بمفتاح الدولة، مثال 9665xxxxxxxx.",
              "error")
        return redirect(url_for("settings_whatsapp.index",
                                _anchor="blocked"))
    block_number(cid, wa_id,
                 reason=(request.form.get("reason") or "").strip(),
                 source="manual", actor_id=current_user.id)
    db.session.commit()
    flash("تم حظر الرقم؛ لن ينشئ عميلًا محتملًا ولن تصلك تنبيهات "
          "عنه.", "success")
    return redirect(url_for("settings_whatsapp.index",
                            _anchor="blocked"))


@bp.route("/blocked/remove", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def blocked_remove():
    cid = _company_id()
    wa_id = "".join(ch for ch in (request.form.get("wa_id") or "")
                    if ch.isdigit())
    unblock_number(cid, wa_id, actor_id=current_user.id)
    db.session.commit()
    flash("تم فك حظر الرقم.", "success")
    return redirect(url_for("settings_whatsapp.index",
                            _anchor="blocked"))
