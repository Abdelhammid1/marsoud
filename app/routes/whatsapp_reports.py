"""MARSOUD-WHATSAPP-REPORTS-01 (Abdelhamid 2026-12-17) — batch 6
routes: company reports + completion screen (/whatsapp/reports)
and conversation actions (catalog, draft order, Flow, CSAT,
identity, customer data export/delete).

Simple Arabic, one primary action per screen, advanced folded,
AJAX where it fits (normal forms still work). No new sidebar link
(CRM section at the 6 cap) — reached from the inbox header.
Reports/broadcast/flows need whatsapp.manage; conversation
actions need whatsapp.reply + visibility of that conversation.
"""
import json

from flask import (Blueprint, abort, flash, g, jsonify, redirect,
                   render_template, request, send_file, url_for)
from flask_login import current_user, login_required

from app import db
from app.models import (Company, WhatsAppBroadcast,
                        WhatsAppCatalogOrder, WhatsAppConversation,
                        WhatsAppFlow, WhatsAppTemplate)
from app.services import whatsapp_reports as svc
from app.services.permissions import has_permission, require_permission
from app.services.whatsapp_foundation import WhatsAppError, audit
from app.services.whatsapp_inbox import can_view

bp = Blueprint("whatsapp_reports", __name__, url_prefix="/whatsapp")


def _cid():
    return g.active_company.id


def _wants_json():
    return request.headers.get("X-Requested-With") == "fetch" or \
        "application/json" in (request.headers.get("Accept") or "")


def _fail(message, back=None, status=400):
    if _wants_json():
        return jsonify({"ok": False, "error": message}), status
    flash(message, "error")
    return redirect(back or url_for("whatsapp_reports.reports"))


def _ok(message, back=None, extra=None):
    if _wants_json():
        payload = {"ok": True, "message": message}
        payload.update(extra or {})
        return jsonify(payload)
    flash(message, "success")
    return redirect(back or url_for("whatsapp_reports.reports"))


def _conv_or_404(conv_id):
    conv = WhatsAppConversation.query.filter_by(
        id=conv_id, company_id=_cid()).first()
    if conv is None or not can_view(
            conv, current_user, has_permission("whatsapp.view_all")):
        abort(404)
    return conv


def _days():
    try:
        return max(1, min(365, int(request.args.get("days") or 30)))
    except ValueError:
        return 30


# ─── Reports screen ─────────────────────────────────────────────
@bp.route("/reports")
@login_required
@require_permission("whatsapp.manage")
def reports():
    company = db.session.get(Company, _cid())
    report = svc.company_report(_cid(), days=_days())
    templates = (WhatsAppTemplate.query.filter_by(
        company_id=_cid(), status="APPROVED")
        .order_by(WhatsAppTemplate.name).all())
    broadcasts = []
    for broadcast in report["broadcasts"]:
        broadcasts.append({
            "broadcast": broadcast,
            "stats": svc.broadcast_stats(broadcast)})
    flows = (WhatsAppFlow.query.filter_by(company_id=_cid())
             .order_by(WhatsAppFlow.id.desc()).all())
    orders = (WhatsAppCatalogOrder.query.filter_by(
        company_id=_cid())
        .order_by(WhatsAppCatalogOrder.id.desc()).limit(20).all())
    return render_template(
        "whatsapp/reports.html", company=company, report=report,
        templates=templates, broadcasts=broadcasts, flows=flows,
        orders=orders, catalog=svc.catalog_products(_cid()),
        identities=svc.identity_profiles(_cid()),
        cost_categories=svc.COST_CATEGORY_LABELS_AR)


@bp.route("/reports/export.xlsx")
@login_required
@require_permission("whatsapp.manage")
def export_excel():
    report = svc.company_report(_cid(), days=_days())
    audit(_cid(), "report_exported", actor_id=current_user.id,
          detail=f"excel days={report['days']}")
    db.session.commit()
    return send_file(
        svc.export_report_excel(report),
        as_attachment=True,
        download_name="whatsapp-report.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument"
                 ".spreadsheetml.sheet")


@bp.route("/reports/export.pdf")
@login_required
@require_permission("whatsapp.manage")
def export_pdf():
    report = svc.company_report(_cid(), days=_days())
    audit(_cid(), "report_exported", actor_id=current_user.id,
          detail=f"pdf days={report['days']}")
    db.session.commit()
    return send_file(svc.export_report_pdf(report),
                     as_attachment=True,
                     download_name="whatsapp-report.pdf",
                     mimetype="application/pdf")


@bp.route("/reports/cost-rates", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def cost_rates():
    rates = {category: request.form.get(f"rate_{category}")
             for category in svc.COST_CATEGORIES
             if request.form.get(f"rate_{category}") not in
             (None, "")}
    try:
        svc.set_cost_rates(_cid(), rates,
                               actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc))
    return _ok("اتحفظت أسعار التكلفة التقديرية — التقارير هتحسب "
               "بها من دلوقتي (تقدير، مش فاتورة Meta).")


@bp.route("/reports/csat-toggle", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def csat_toggle():
    company = db.session.get(Company, _cid())
    company.whatsapp_csat_enabled = not bool(
        company.whatsapp_csat_enabled)
    audit(_cid(), "csat_company_toggle", actor_id=current_user.id,
          detail="on" if company.whatsapp_csat_enabled else "off")
    db.session.commit()
    return _ok("تقييم الرضا بعد الإغلاق "
               + ("يعمل الآن — هيُرسل للعميل بأزرار عند إغلاق "
                  "محادثته داخل مهلة الـ24 ساعة."
                  if company.whatsapp_csat_enabled else
                  "توقف — لن يُرسل أي تقييم جديد."))


@bp.route("/reports/broadcast-toggle", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def broadcast_toggle():
    company = db.session.get(Company, _cid())
    company.whatsapp_broadcast_enabled = not bool(
        company.whatsapp_broadcast_enabled)
    audit(_cid(), "broadcast_company_toggle",
          actor_id=current_user.id,
          detail="on" if company.whatsapp_broadcast_enabled
          else "off")
    db.session.commit()
    return _ok("البث الآمن "
               + ("يعمل الآن لقائمة الموافقة فقط."
                  if company.whatsapp_broadcast_enabled else
                  "توقف — الحملات الجارية هتقف، والصندوق اليدوي "
                  "يعمل كالمعتاد."))


# ─── Broadcast ──────────────────────────────────────────────────
@bp.route("/reports/broadcasts", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def broadcast_create():
    def _template(field):
        raw = request.form.get(field, type=int)
        if not raw:
            return None
        return WhatsAppTemplate.query.filter_by(
            id=raw, company_id=_cid()).first()
    template_a = _template("template_a_id")
    if template_a is None:
        return _fail("اختر قالبًا معتمدًا للحملة أولًا.")
    params = [p.strip() for p in
              (request.form.get("params") or "").split(",")
              if p.strip()]
    try:
        broadcast = svc.create_broadcast(
            _cid(), request.form.get("name"), template_a,
            template_b=_template("template_b_id"), params=params,
            segment_tag=(request.form.get("segment_tag")
                         or "").strip() or None,
            segment_department=(
                request.form.get("segment_department")
                or "").strip() or None,
            segment_source=(request.form.get("segment_source")
                            or "").strip() or None,
            batch_size=request.form.get("batch_size", type=int)
            or 20,
            daily_cap=request.form.get("daily_cap", type=int)
            or 100,
            stop_rate_pct=request.form.get("stop_rate_pct",
                                           type=int) or 5,
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc))
    stats = svc.broadcast_stats(broadcast)
    return _ok(f"اتجهّزت الحملة مسودة لقائمة موافقة "
               f"({stats['total']} عميل). راجعها وبعدين أكّد "
               "البدء بسبب موثق.",
               extra={"broadcast_id": broadcast.id,
                      "recipients": stats["total"]})


@bp.route("/reports/broadcasts/<int:broadcast_id>/start",
          methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def broadcast_start(broadcast_id):
    broadcast = WhatsAppBroadcast.query.filter_by(
        id=broadcast_id, company_id=_cid()).first()
    if broadcast is None:
        abort(404)
    try:
        result = svc.start_broadcast(
            broadcast,
            confirm=request.form.get("confirm") == "1",
            reason=request.form.get("reason"),
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc))
    return _ok(f"بدأت الحملة: أُرسلت أول دفعة "
               f"({result.get('sent', 0)}) وباقي "
               f"{result.get('pending', 0)} على دفعات صغيرة، "
               "وهتقف تلقائيًا لو زادت الشكاوى/الإيقاف.",
               extra=result)


@bp.route("/reports/broadcasts/<int:broadcast_id>/stop",
          methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def broadcast_stop(broadcast_id):
    broadcast = WhatsAppBroadcast.query.filter_by(
        id=broadcast_id, company_id=_cid()).first()
    if broadcast is None:
        abort(404)
    svc.stop_broadcast(
        broadcast,
        request.form.get("reason") or "أوقفها موظف يدويًا",
        actor_id=current_user.id)
    return _ok("وقفت الحملة — لن يُرسل منها شيء آخر.")


# ─── Flows ──────────────────────────────────────────────────────
@bp.route("/reports/flows", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def flow_create():
    fields = []
    for line in (request.form.get("fields") or "").splitlines():
        label = line.strip()
        if label:
            fields.append({"name": label[:40], "label": label[:80],
                           "type": "text", "required": True})
    definition = {
        "body_text": (request.form.get("body_text")
                      or "").strip() or None,
        "cta_text": (request.form.get("cta_text")
                     or "").strip() or "ابدأ",
        "screens": [{"id": "START",
                     "title": (request.form.get("name")
                               or "نموذج")[:60],
                     "fields": fields}],
    }
    try:
        flow = svc.create_flow(
            _cid(), request.form.get("name"),
            kind=request.form.get("kind") or "booking",
            definition=definition,
            meta_flow_id=request.form.get("meta_flow_id"),
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc))
    return _ok(f"اتحفظ النموذج «{flow.name}» — حالته: "
               f"{flow.status_label_ar}.",
               extra={"flow_id": flow.id, "status": flow.status})


# ─── Conversation actions ───────────────────────────────────────
@bp.route("/<int:conv_id>/catalog/send", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def catalog_send(conv_id):
    conv = _conv_or_404(conv_id)
    product_ids = [int(p) for p in
                   request.form.getlist("product_ids")
                   if p.isdigit()]
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        message = svc.send_catalog(
            conv, product_ids=product_ids or None,
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back=back)
    return _ok("أُرسل الكتالوج للعميل — اختياره هيعمل طلب مسودة "
               "عندك للمراجعة.", back=back,
               extra={"message_id": message.id,
                      "status": message.status})


@bp.route("/<int:conv_id>/catalog/order", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def catalog_order(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    items = []
    for raw in request.form.getlist("items"):
        # "product_id:qty"
        if ":" in raw:
            pid, qty = raw.split(":", 1)
            if pid.isdigit():
                items.append((int(pid), qty))
    if not items and request.form.get("product_id", type=int):
        items = [(request.form.get("product_id", type=int),
                  request.form.get("qty") or 1)]
    try:
        order = svc.create_draft_order(
            conv, items, actor_id=current_user.id,
            note=request.form.get("note"))
    except WhatsAppError as exc:
        return _fail(str(exc), back=back)
    return _ok(f"اتجهّز طلب مسودة #{order.id} بإجمالي "
               f"{order.total} {order.currency} — راجعه من شاشة "
               "التقارير وحوّله لفاتورة مسودة بتأكيد.",
               back=back, extra={"order_id": order.id})


@bp.route("/reports/orders/<int:order_id>/convert",
          methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def order_convert(order_id):
    order = WhatsAppCatalogOrder.query.filter_by(
        id=order_id, company_id=_cid()).first()
    if order is None:
        abort(404)
    try:
        invoice = svc.convert_order_to_invoice(
            order, confirm=request.form.get("confirm") == "1",
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc))
    return _ok(f"اتجهّزت فاتورة مسودة {invoice.number} من الطلب — "
               "راجعها قبل الإرسال أو الترحيل.",
               extra={"invoice_id": invoice.id,
                      "invoice_number": invoice.number})


@bp.route("/<int:conv_id>/flow/send", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def flow_send(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    flow = WhatsAppFlow.query.filter_by(
        id=request.form.get("flow_id", type=int),
        company_id=_cid()).first()
    if flow is None:
        return _fail("اختر نموذجًا من نماذج شركتك أولًا.",
                     back=back)
    try:
        message = svc.send_flow(conv, flow,
                                    actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back=back)
    return _ok(f"أُرسل نموذج «{flow.name}» للعميل داخل واتساب.",
               back=back, extra={"message_id": message.id})


@bp.route("/<int:conv_id>/csat/send", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def csat_send(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        survey = svc.send_csat(conv,
                                   actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back=back)
    return _ok("أُرسل تقييم الرضا للعميل بأزرار (ممتاز/جيد/يحتاج "
               "تحسين).", back=back,
               extra={"survey_id": survey.id})


@bp.route("/<int:conv_id>/identity/unify", methods=["POST"])
@login_required
@require_permission("whatsapp.reply")
def identity_unify(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    profile = svc.unify_conversation_identity(conv)
    return _ok(f"اتربطت المحادثة بملف الهوية الموحد "
               f"«{profile.name_label}» (رقم/يوزر نيم/أنظمة "
               "خارجية في ملف واحد).", back=back,
               extra={"profile_id": profile.id})


@bp.route("/<int:conv_id>/data/export", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def data_export(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        data = svc.export_customer_data(
            conv, request.form.get("reason"),
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back=back)
    import io
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    return send_file(
        io.BytesIO(payload.encode("utf-8")), as_attachment=True,
        download_name=f"whatsapp-customer-{conv.id}.json",
        mimetype="application/json")


@bp.route("/<int:conv_id>/data/delete", methods=["POST"])
@login_required
@require_permission("whatsapp.manage")
def data_delete(conv_id):
    conv = _conv_or_404(conv_id)
    back = url_for("whatsapp_inbox.detail", conv_id=conv.id)
    try:
        counts = svc.delete_customer_data(
            conv, confirm=request.form.get("confirm") == "1",
            reason=request.form.get("reason"),
            actor_id=current_user.id)
    except WhatsAppError as exc:
        return _fail(str(exc), back=back)
    return _ok("اتحذفت بيانات العميل من واتساب واتجهّلت المحادثة، "
               "واتوثّق الحذف وسببه في سجل التدقيق.",
               back=back, extra={"deleted": counts})
