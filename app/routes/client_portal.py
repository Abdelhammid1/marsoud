"""MARSOUD-CLIENT-PORTAL-UNIFIED-01 (Abdelhamid 2026-12-17) — the
unified client portal at /portal/: one account home for a company's
customer (projects, contracts + acceptance, invoices/quotes PDF with
payment state and NO online payment, acceptance minutes, shared
files, client support), under the company's identity.

Moved here from routes/opsflow_extras.py (which only had projects)
so the portal is one module; endpoint names stay portal.* and the
authenticated document download from MARSOUD-TESTS-PORTAL-SEC-01 is
preserved verbatim in behaviour. The contract guest token
(/contracts/portal/<token>) remains a limited single-contract door.

Every read goes through services/client_portal.py, which scopes by
company_id + customer_id. A section the company turned off, or a
portal switched off entirely, never serves data.
"""
from pathlib import Path

from flask import (
    Blueprint, Response, abort, current_app, flash, g, jsonify,
    redirect, render_template, request, send_file, url_for,
)
from flask_login import current_user, login_required

from app import db
from app.models import (
    ClientFeedback, Company, Customer, Document, DocumentVisibility,
    Project,
)
from app.services import client_portal as svc
from app.services import contracts as contract_svc
from app.services.opsflow_extras import (
    FeedbackError, documents_for, submit_client_feedback,
)
from app.services.permissions import get_user_role

portal_bp = Blueprint("portal", __name__)


def _client_or_403():
    """Active client tied to a Customer: linked_customer_id AND the
    `client` role IN that customer's company AND (when set) the
    session's active company is that same company
    (MARSOUD-TESTS-PORTAL-SEC-01)."""
    if not current_user.is_authenticated:
        abort(401)
    if not current_user.linked_customer_id:
        abort(403)
    cust = db.session.get(Customer, current_user.linked_customer_id)
    if not cust:
        abort(403)
    if get_user_role(current_user.id, cust.company_id) != "client":
        abort(403)
    active = g.get("active_company")
    if active is not None and active.id != cust.company_id:
        abort(403)
    return cust


def _company(customer):
    return db.session.get(Company, customer.company_id)


def _ctx(customer, **extra):
    company = _company(customer)
    base = {
        "customer": customer, "company": company,
        "enabled_sections": svc.portal_sections(company),
        "section_labels": svc.SECTION_LABELS_AR,
        "money_ar": contract_svc.money_ar,
        "date_ar": contract_svc.date_ar,
    }
    base.update(extra)
    return base


def _gate(customer, section=None):
    """None when the page may render; otherwise a response. Portal
    off = friendly closed page on the home, redirect home elsewhere.
    Section off = back home with a human explanation."""
    company = _company(customer)
    if not svc.portal_enabled(company):
        if request.endpoint == "portal.index":
            return render_template("portal/disabled.html",
                                   **_ctx(customer))
        flash("بوابة العميل متوقفة حاليًا من الشركة. "
              "تواصل مع فريق الشركة مباشرة إن احتجت شيئًا.", "warning")
        return redirect(url_for("portal.index"))
    if section and not svc.section_enabled(company, section):
        flash(f"قسم «{svc.SECTION_LABELS_AR[section]}» غير مفعّل "
              "في بوابتك حاليًا. تواصل مع فريق الشركة إن احتجته.",
              "warning")
        return redirect(url_for("portal.index"))
    return None


def _wants_json():
    return (request.headers.get("X-Requested-With") == "fetch"
            or request.accept_mimetypes.best == "application/json")


# ─── Home ────────────────────────────────────────────────────────────
@portal_bp.route("/")
@login_required
def index():
    cust = _client_or_403()
    closed = _gate(cust)
    if closed is not None:
        return closed
    summary = svc.home_summary(cust, _company(cust))
    return render_template(
        "portal/index.html",
        **_ctx(cust, summary=summary, projects=summary["projects"],
               invoice_labels=svc.INVOICE_STATUS_LABELS_AR,
               invoice_badge=svc.INVOICE_STATUS_BADGE))


# ─── Projects ────────────────────────────────────────────────────────
@portal_bp.route("/projects")
@login_required
def projects():
    cust = _client_or_403()
    closed = _gate(cust, "projects")
    if closed is not None:
        return closed
    q = (request.args.get("q") or "").strip()
    return render_template(
        "portal/projects.html",
        **_ctx(cust, projects=svc.customer_projects(cust, q), q=q))


def _project_or_404(customer, project_id):
    p = db.session.get(Project, project_id)
    if not p or p.customer_id != customer.id \
            or p.company_id != customer.company_id:
        abort(404)
    return p


@portal_bp.route("/projects/<hid:project_id>")
@login_required
def project_detail(project_id):
    cust = _client_or_403()
    closed = _gate(cust, "projects")
    if closed is not None:
        return closed
    p = _project_or_404(cust, project_id)
    p.recompute_progress()
    db.session.commit()
    current_milestone = next(
        (m for m in p.milestones if not m.is_done), None)
    project_docs = documents_for("PROJECT", p.id,
                                 only_client_visible=True)
    existing_feedback = ClientFeedback.query.filter_by(
        project_id=p.id, customer_id=cust.id,
    ).order_by(ClientFeedback.submitted_at.desc()).all()
    from app.models import ProjectStatus
    can_submit_feedback = (
        p.status in (ProjectStatus.DELIVERED,
                     ProjectStatus.CLIENT_FEEDBACK)
        and not any(fb.approved for fb in existing_feedback))
    return render_template(
        "portal/project.html",
        **_ctx(cust, project=p, current_milestone=current_milestone,
               documents=project_docs, feedback_rows=existing_feedback,
               can_submit_feedback=can_submit_feedback))


@portal_bp.route(
    "/projects/<hid:project_id>/documents/<hid:document_id>")
@login_required
def document_download(project_id, document_id):
    """Authenticated download (MARSOUD-TESTS-PORTAL-SEC-01): client
    role in the customer's company, project owned by that customer
    AND company, document on that project with visibility=CLIENT.
    Never the raw /static/docs path."""
    cust = _client_or_403()
    company = _company(cust)
    if not svc.portal_enabled(company) or not (
            svc.section_enabled(company, "projects")
            or svc.section_enabled(company, "files")):
        abort(404)
    p = _project_or_404(cust, project_id)
    doc = db.session.get(Document, document_id)
    if (not doc or doc.company_id != cust.company_id
            or doc.source_type != "PROJECT" or doc.source_id != p.id
            or doc.visibility != DocumentVisibility.CLIENT.value):
        abort(404)
    rel = (doc.file_path or "").lstrip("/")
    if not rel.startswith("static/"):
        abort(404)
    disk = (Path(current_app.root_path) / rel).resolve()
    static_root = (Path(current_app.root_path) / "static").resolve()
    try:
        disk.relative_to(static_root)
    except ValueError:
        abort(404)
    if not disk.exists():
        abort(404)
    resp = send_file(
        str(disk), mimetype=doc.mimetype or "application/octet-stream",
        as_attachment=True, download_name=doc.name or disk.name)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@portal_bp.route("/projects/<hid:project_id>/feedback", methods=["POST"])
@login_required
def submit_feedback(project_id):
    cust = _client_or_403()
    closed = _gate(cust, "projects")
    if closed is not None:
        return closed
    p = _project_or_404(cust, project_id)
    try:
        rating = int(request.form.get("rating", 0))
        submit_client_feedback(
            p, customer_id=cust.id, rating=rating,
            comment=request.form.get("comment"),
            submitted_by_user_id=current_user.id)
        flash("شكرًا — وصلت ملاحظاتك لفريق المشروع.", "success")
    except (FeedbackError, ValueError) as e:
        flash(str(e), "error")
    return redirect(url_for("portal.project_detail", project_id=p.id))


# ─── Contracts (+ acceptance, minutes) ───────────────────────────────
@portal_bp.route("/contracts")
@login_required
def contracts():
    cust = _client_or_403()
    closed = _gate(cust, "contracts")
    if closed is not None:
        return closed
    q = (request.args.get("q") or "").strip()
    rows = []
    for c in svc.customer_contracts(cust, q):
        pct, _done, _total = contract_svc.contract_progress(c)
        rows.append({"contract": c, "pct": pct,
                     "responsibility": contract_svc.responsibility(c)})
    return render_template(
        "portal/contracts.html",
        **_ctx(cust, rows=rows, q=q,
               minutes=svc.customer_minutes(cust)))


@portal_bp.route("/contracts/<hid:contract_id>")
@login_required
def contract_detail(contract_id):
    cust = _client_or_403()
    closed = _gate(cust, "contracts")
    if closed is not None:
        return closed
    c = svc.contract_for_customer(cust, contract_id)
    if c is None:
        abort(404)
    pct, _done, _total = contract_svc.contract_progress(c)
    return render_template(
        "portal/contract_detail.html",
        **_ctx(cust, contract=c, overall_pct=pct,
               responsibility=contract_svc.responsibility(c),
               progress={s.id: contract_svc.sprint_progress(s)
                         for s in c.sprints},
               sprint_name=contract_svc.sprint_name,
               payment_sprints={p.id: contract_svc.payment_sprints(p)
                                for p in c.payments},
               minutes=svc.customer_minutes(cust, c.id)))


@portal_bp.route(
    "/contracts/<hid:contract_id>/sprints/<hid:sprint_id>/reply",
    methods=["POST"])
@login_required
def contract_reply(contract_id, sprint_id):
    """Accept a delivery or send notes — the same capability the
    guest token had, now on the account for every contract."""
    cust = _client_or_403()
    closed = _gate(cust, "contracts")
    if closed is not None:
        return closed
    c = svc.contract_for_customer(cust, contract_id)
    if c is None:
        abort(404)
    from app.models import ContractSprint
    s = ContractSprint.query.filter_by(
        id=sprint_id, contract_id=c.id, company_id=c.company_id).first()
    if s is None:
        abort(404)
    reply_type = request.form.get("reply_type") or "issues"
    if reply_type == "issues" and not (
            request.form.get("issues_text") or "").strip():
        msg = ("اكتب ملاحظاتك أولًا حتى يعرف الفريق ما المطلوب "
               "تعديله، ثم أرسلها.")
        if _wants_json():
            return jsonify(ok=False, message=msg), 422
        flash(msg, "error")
        return redirect(url_for("portal.contract_detail",
                                contract_id=c.id))
    try:
        contract_svc.record_client_reply(
            c, s, reply_type,
            issues_text=(request.form.get("issues_text") or None),
            classification="defect", fix_days=0, accepted_by="portal")
        db.session.commit()
        msg = ("تم قبول التسليم، شكرًا لكم. ستجد محضر القبول في "
               "قسم العقود." if reply_type == "accepted"
               else "وصلت ملاحظاتك للفريق، وسيعمل عليها ثم يعيد "
                    "التسليم لمراجعتك.")
        if _wants_json():
            return jsonify(ok=True, message=msg)
        flash(msg, "success")
    except contract_svc.ContractError as e:
        db.session.rollback()
        if _wants_json():
            return jsonify(ok=False, message=str(e)), 422
        flash(str(e), "error")
    return redirect(url_for("portal.contract_detail", contract_id=c.id))


@portal_bp.route(
    "/contracts/<hid:contract_id>/minutes/<hid:minute_id>.pdf")
@login_required
def minute_pdf(contract_id, minute_id):
    cust = _client_or_403()
    company = _company(cust)
    if not svc.portal_enabled(company) or not svc.section_enabled(
            company, "contracts"):
        abort(404)
    minute = svc.minute_for_customer(cust, contract_id, minute_id)
    if minute is None:
        abort(404)
    pdf = contract_svc.minute_pdf(minute)
    if pdf is not None and hasattr(pdf, "getvalue"):
        pdf = pdf.getvalue()
    if not pdf:
        abort(503, description="تعذر تجهيز ملف المحضر الآن. "
                               "حاول مرة أخرى بعد قليل.")
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition":
            f"attachment; filename=acceptance-minute-{minute.number}.pdf"})


# ─── Invoices + quotes (read-only, no online payment) ───────────────
@portal_bp.route("/invoices")
@login_required
def invoices():
    cust = _client_or_403()
    company = _company(cust)
    tab = request.args.get("tab") or "invoices"
    if tab not in ("invoices", "quotes"):
        tab = "invoices"
    closed = _gate(cust, tab)
    if closed is not None:
        return closed
    q = (request.args.get("q") or "").strip()
    status = (request.args.get("status") or "").strip()
    rows = (svc.customer_invoices(cust, q, status)
            if tab == "invoices" else svc.customer_quotes(cust, q))
    return render_template(
        "portal/invoices.html",
        **_ctx(cust, rows=rows, tab=tab, q=q, status=status,
               invoice_labels=svc.INVOICE_STATUS_LABELS_AR,
               invoice_badge=svc.INVOICE_STATUS_BADGE,
               quotes_enabled=svc.section_enabled(company, "quotes"),
               invoices_enabled=svc.section_enabled(company, "invoices")))


@portal_bp.route("/invoices/<hid:invoice_id>")
@login_required
def invoice_detail(invoice_id):
    cust = _client_or_403()
    inv = svc.invoice_for_customer(cust, invoice_id)
    if inv is None:
        abort(404)
    closed = _gate(cust, "quotes" if svc.invoice_is_quote(inv)
                   else "invoices")
    if closed is not None:
        return closed
    return render_template(
        "portal/invoice_detail.html",
        **_ctx(cust, invoice=inv, is_quote=svc.invoice_is_quote(inv),
               invoice_labels=svc.INVOICE_STATUS_LABELS_AR,
               invoice_badge=svc.INVOICE_STATUS_BADGE))


@portal_bp.route("/invoices/<hid:invoice_id>.pdf")
@login_required
def invoice_pdf(invoice_id):
    cust = _client_or_403()
    company = _company(cust)
    inv = svc.invoice_for_customer(cust, invoice_id)
    if inv is None or not svc.portal_enabled(company) or not (
            svc.section_enabled(
                company, "quotes" if svc.invoice_is_quote(inv)
                else "invoices")):
        abort(404)
    from app.services.export import export_invoice_pdf
    pdf = export_invoice_pdf(inv)
    if pdf is not None and hasattr(pdf, "getvalue"):
        pdf = pdf.getvalue()
    if not pdf:
        abort(503, description="تعذر تجهيز ملف الفاتورة الآن. "
                               "حاول مرة أخرى بعد قليل.")
    kind = "quote" if svc.invoice_is_quote(inv) else "invoice"
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition":
            f"attachment; filename={kind}-{inv.number}.pdf"})


# ─── Files ───────────────────────────────────────────────────────────
@portal_bp.route("/files")
@login_required
def files():
    cust = _client_or_403()
    closed = _gate(cust, "files")
    if closed is not None:
        return closed
    q = (request.args.get("q") or "").strip()
    return render_template(
        "portal/files.html",
        **_ctx(cust, rows=svc.customer_files(cust, q), q=q))


# ─── Client support ──────────────────────────────────────────────────
@portal_bp.route("/support")
@login_required
def support():
    cust = _client_or_403()
    closed = _gate(cust, "support")
    if closed is not None:
        return closed
    status = request.args.get("status") or "open"
    if status not in ("open", "closed", "all"):
        status = "open"
    return render_template(
        "portal/support.html",
        **_ctx(cust, tickets=svc.customer_tickets(
            cust, "" if status == "all" else status), status=status))


@portal_bp.route("/support/new", methods=["GET", "POST"])
@login_required
def support_new():
    cust = _client_or_403()
    closed = _gate(cust, "support")
    if closed is not None:
        return closed
    if request.method == "POST":
        try:
            ticket = svc.create_ticket(
                cust, current_user, request.form.get("title"),
                request.form.get("description"),
                request.form.get("priority") or "MEDIUM")
        except svc.PortalError as e:
            flash(str(e), "error")
            return render_template(
                "portal/support_new.html",
                **_ctx(cust, form=request.form)), 422
        flash("وصل طلبك لفريق الشركة، وسيرد عليك هنا في البوابة.",
              "success")
        return redirect(url_for("portal.support_detail",
                                ticket_id=ticket.id))
    return render_template("portal/support_new.html",
                           **_ctx(cust, form={}))


@portal_bp.route("/support/<hid:ticket_id>")
@login_required
def support_detail(ticket_id):
    cust = _client_or_403()
    closed = _gate(cust, "support")
    if closed is not None:
        return closed
    ticket = svc.ticket_for_customer(cust, ticket_id)
    if ticket is None:
        abort(404)
    comments = [c for c in ticket.comments if not c.is_internal]
    return render_template(
        "portal/support_detail.html",
        **_ctx(cust, ticket=ticket, comments=comments))


@portal_bp.route("/support/<hid:ticket_id>/reply", methods=["POST"])
@login_required
def support_reply(ticket_id):
    cust = _client_or_403()
    closed = _gate(cust, "support")
    if closed is not None:
        return closed
    ticket = svc.ticket_for_customer(cust, ticket_id)
    if ticket is None:
        abort(404)
    try:
        row = svc.reply_ticket(
            ticket, current_user, request.form.get("content"),
            from_client=True)
    except svc.PortalError as e:
        if _wants_json():
            return jsonify(ok=False, message=str(e)), 422
        flash(str(e), "error")
        return redirect(url_for("portal.support_detail",
                                ticket_id=ticket.id))
    if _wants_json():
        return jsonify(
            ok=True, message="وصل ردّك لفريق الشركة.",
            comment={"content": row.content,
                     "author": current_user.full_name,
                     "created_at": row.created_at.strftime(
                         "%Y-%m-%d %H:%M")})
    flash("وصل ردّك لفريق الشركة.", "success")
    return redirect(url_for("portal.support_detail",
                            ticket_id=ticket.id))


@portal_bp.route("/support/<hid:ticket_id>/status", methods=["POST"])
@login_required
def support_status(ticket_id):
    cust = _client_or_403()
    closed = _gate(cust, "support")
    if closed is not None:
        return closed
    ticket = svc.ticket_for_customer(cust, ticket_id)
    if ticket is None:
        abort(404)
    try:
        svc.set_ticket_status(
            ticket, request.form.get("status") or "", by_client=True)
        flash("تم تحديث حالة الطلب.", "success")
    except svc.PortalError as e:
        flash(str(e), "error")
    return redirect(url_for("portal.support_detail",
                            ticket_id=ticket.id))
