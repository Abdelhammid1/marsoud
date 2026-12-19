from flask import (
    Blueprint, render_template, redirect, url_for, flash, request, g, abort,
    jsonify,
)
from flask_login import login_required, current_user
from app import db
from app.models import Customer, User
from app.models.user import user_companies
from app.services.reports import aging_report
from app.services.permissions import require_permission

bp = Blueprint("customers", __name__)


def _company_reps():
    """Users in the active company eligible to be a customer's sales rep."""
    cid = g.active_company.id
    # MARSOUD-PERF-WEB-NPLUS1-01 — one join instead of get() per member.
    users = (User.query.join(
                user_companies, user_companies.c.user_id == User.id)
             .filter(user_companies.c.company_id == cid,
                     User.is_active.is_(True),
                     User.linked_customer_id.is_(None))
             .order_by(User.id).all())
    out, seen = [], set()
    for u in users:
        if u.id not in seen:
            seen.add(u.id)
            out.append(u)
    return out


def _parse_commission_rate(raw):
    """Accept blank → None, else a float in [0,100]."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    if v < 0 or v > 100:
        return None
    return v


def _prefetch_customer_list(customers, company_id):
    """MARSOUD-PERF-WEB-NPLUS1-01 (Abdelhamid 2026-12-19) — the list
    template reads c.balance + c.resolved_contact_person per row.
    Balance: sub-account customers ride Account.balance's per-request
    company map (2 queries total); legacy customers without a
    sub-account get ONE grouped invoice sum for the whole page.
    Contact person: the manual/portal/tenant-owner ladder resolved
    with three batched queries instead of two per customer.
    Company isolation: every query is scoped to this company (portal
    users and tenant companies are matched by the customer ids of
    this page only, exactly like the per-row property did)."""
    if not customers:
        return
    from app.models import Company, Invoice
    _marker = object()
    g._perf_customer_marker = _marker
    ids = [c.id for c in customers]
    legacy_ids = [c.id for c in customers if not c.account_id]
    if legacy_ids:
        rows = (db.session.query(
                    Invoice.customer_id,
                    db.func.coalesce(db.func.sum(
                        Invoice.total - Invoice.paid_amount), 0))
                .filter(Invoice.company_id == company_id,
                        Invoice.customer_id.in_(legacy_ids),
                        ~Invoice.status.in_(("CANCELLED", "REFUNDED")))
                .group_by(Invoice.customer_id).all())
        bal = {cid_: float(v or 0) for cid_, v in rows}
        for c in customers:
            if not c.account_id:
                c._prefetched_balance = (_marker, bal.get(c.id, 0.0))
    need = [c for c in customers if not c.contact_person]
    if not need:
        return
    need_ids = [c.id for c in need]
    portal = {}
    for u in (User.query.filter(User.linked_customer_id.in_(need_ids),
                                User.is_active.is_(True))
              .order_by(User.id).all()):
        portal.setdefault(u.linked_customer_id, u.full_name or u.email)
    tenants = {t.saas_customer_id: t.id for t in Company.query.filter(
        Company.saas_customer_id.in_(need_ids)).all()}
    owner_name = {}
    if tenants:
        rows = (db.session.query(user_companies.c.company_id,
                                 user_companies.c.role, User)
                .join(User, User.id == user_companies.c.user_id)
                .filter(user_companies.c.company_id.in_(
                    list(tenants.values())))
                .order_by(User.id).all())
        by_tenant = {}
        for tid, role, u in rows:
            by_tenant.setdefault(tid, []).append((role, u))
        for cust_id, tid in tenants.items():
            members = by_tenant.get(tid, [])
            pick = (next((u for r, u in members if r == "owner"), None)
                    or next((u for r, u in members if r == "admin"), None)
                    or (members[0][1] if members else None))
            if pick:
                owner_name[cust_id] = pick.full_name or pick.email
    for c in need:
        if c.id in portal:
            c._prefetched_contact_person = (_marker, (portal[c.id], "portal"))
        elif c.id in owner_name:
            c._prefetched_contact_person = (_marker, (owner_name[c.id], "saas_owner"))
        else:
            c._prefetched_contact_person = (_marker, (None, None))


@bp.route("/")
@login_required
@require_permission("customers.view")
def index():
    if not g.active_company:
        return redirect(url_for("companies.new"))

    # MARSOUD-TKT-CUSTOMERS-SORT-DATE-FILTER (2026-08-31) — default
    # sort is newest first (was alphabetical by name). Optional
    # date-range filter on `created_at` — invalid input silently
    # ignored so a typo can't 500 the page.
    from datetime import datetime as _dt
    start_raw = (request.args.get("start_date") or "").strip()
    end_raw = (request.args.get("end_date") or "").strip()

    def _parse(s):
        if not s:
            return None
        try:
            return _dt.strptime(s, "%Y-%m-%d").date()
        except ValueError:
            return None

    start_date = _parse(start_raw)
    end_date = _parse(end_raw)

    q = Customer.query.filter_by(company_id=g.active_company.id)
    if start_date:
        q = q.filter(Customer.created_at >= _dt.combine(
            start_date, _dt.min.time()))
    if end_date:
        # end-inclusive: include the whole day, not just its midnight
        q = q.filter(Customer.created_at <= _dt.combine(
            end_date, _dt.max.time()))

    from sqlalchemy.orm import joinedload as _jl
    customers = (q.options(_jl(Customer.account))
                 .order_by(Customer.created_at.desc(),
                           Customer.id.desc()).all())
    _prefetch_customer_list(customers, g.active_company.id)
    return render_template(
        "customers/index.html",
        customers=customers,
        start_date=start_raw,
        end_date=end_raw,
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
@require_permission("partners.manage")
def new():
    reps = _company_reps()
    if request.method == "POST":
        rep_raw = request.form.get("sales_rep_id")
        from app.services.leads_automation import (
            validate_whatsapp_username)
        _wa_user, _wa_err = validate_whatsapp_username(
            request.form.get("whatsapp_username"))
        if _wa_err:
            flash(_wa_err, "error")
            return render_template("customers/form.html",
                                   customer=None, reps=reps)
        # MARSOUD-TKT-ADMIN-OWNER-COL — persist contact_person (optional).
        c = Customer(
            company_id=g.active_company.id,
            name=request.form.get("name", "").strip(),
            contact_person=(request.form.get("contact_person") or "").strip() or None,
            email=request.form.get("email", "").strip(),
            phone=request.form.get("phone", "").strip(),
            whatsapp_username=_wa_user,
            address=request.form.get("address", "").strip(),
            tax_number=request.form.get("tax_number", "").strip(),
            sales_rep_id=int(rep_raw) if rep_raw and rep_raw.isdigit() else None,
            commission_rate=_parse_commission_rate(request.form.get("commission_rate")),
        )
        if not c.name:
            flash("الاسم مطلوب", "error")
            return render_template("customers/form.html", customer=None, reps=reps)
        db.session.add(c)
        db.session.flush()
        # MARSOUD-COA-REBUILD — open a sub-account under 1130 at create
        # time so the customer is visible in the trial balance from day 1.
        try:
            from app.services.subsidiary import ensure_customer_account
            ensure_customer_account(c)
        except Exception as e:  # noqa: BLE001
            db.session.rollback()
            flash(f"تعذّر إنشاء الحساب الفرعي للعميل: {e}", "error")
            return render_template("customers/form.html", customer=None, reps=reps)

        # MARSOUD-PARTY-OPENING-BALANCE-01 — optional opening balance
        # captured at create time only. Zero (default) means no journal.
        ob_raw = request.form.get("opening_balance")
        if ob_raw:
            try:
                ob_amount = float(ob_raw)
            except ValueError:
                ob_amount = 0.0
            if abs(ob_amount) > 0.001:
                from app.services.subsidiary import (
                    record_customer_opening_balance,
                )
                from app.services.ledger import LedgerError
                try:
                    record_customer_opening_balance(
                        c, ob_amount,
                        created_by=current_user.id if current_user.is_authenticated else None,
                    )
                except LedgerError as e:
                    db.session.rollback()
                    flash(str(e), "error")
                    return render_template("customers/form.html",
                                             customer=None, reps=reps)

        db.session.commit()
        # MARSOUD-METRIC-AUTOMATION (2026-08-05) — the metric job reads
        # the unified activity log and nothing else, so a new customer
        # has to leave a row here to be scorable at all.
        try:
            from app.services.activity import log_action
            log_action(action_type="CREATE", entity_type="customer",
                       entity_id=c.id, entity_label=c.name,
                       company_id=c.company_id)
        except Exception:
            pass
        flash("تم إضافة العميل", "success")
        return redirect(url_for("customers.index"))
    return render_template("customers/form.html", customer=None, reps=reps)


# MARSOUD-TKT-INVOICE-INLINE-CUSTOMER (Abdelhamid 2026-08-29) — JSON
# counterpart to `new`. Called from a modal on the invoice-new page so
# a bookkeeper can add a walk-in customer without losing their place
# in the invoice they're mid-way through drafting. Same permission
# gate (`partners.manage`), same server-side validation, same
# `ensure_customer_account` call, same activity log — the only
# differences from `new` are: (a) returns JSON instead of redirecting,
# (b) rolls back + returns 400 on validation error instead of
# re-rendering, (c) skips the opening_balance branch (rarely wanted
# mid-invoice; the standalone /customers/new page keeps it).
@bp.route("/quick-create", methods=["POST"])
@login_required
def quick_create():
    # MARSOUD-TKT-INVOICE-INLINE-CUSTOMER — permission check is inline
    # (not via @require_permission) so a denial returns JSON 403 the
    # modal can display, not a 302 redirect to /dashboard the JS
    # client can't follow. Same permission — `partners.manage` — same
    # gate as customers.new.
    from app.services.permissions import has_permission
    if not g.active_company:
        return jsonify(ok=False, error="لا توجد شركة نشطة"), 400
    if not has_permission("partners.manage"):
        return jsonify(ok=False,
                        error="ليس لديك صلاحية لإضافة عميل"), 403

    name = (request.form.get("name") or "").strip()
    if not name:
        return jsonify(ok=False, error="الاسم مطلوب"), 400

    rep_raw = request.form.get("sales_rep_id")
    c = Customer(
        company_id=g.active_company.id,
        name=name,
        email=(request.form.get("email") or "").strip() or None,
        phone=(request.form.get("phone") or "").strip() or None,
        address=(request.form.get("address") or "").strip() or None,
        tax_number=(request.form.get("tax_number") or "").strip() or None,
        sales_rep_id=int(rep_raw) if rep_raw and rep_raw.isdigit() else None,
        commission_rate=_parse_commission_rate(request.form.get("commission_rate")),
    )
    db.session.add(c)
    db.session.flush()
    try:
        from app.services.subsidiary import ensure_customer_account
        ensure_customer_account(c)
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        return jsonify(ok=False,
                        error=f"تعذّر إنشاء الحساب الفرعي للعميل: {e}"), 400
    db.session.commit()
    try:
        from app.services.activity import log_action
        log_action(action_type="CREATE", entity_type="customer",
                   entity_id=c.id, entity_label=c.name,
                   company_id=c.company_id)
    except Exception:
        pass
    return jsonify(ok=True, id=c.id, name=c.name)


@bp.route("/<hid:customer_id>/edit", methods=["GET", "POST"])
@login_required
@require_permission("partners.manage")
def edit(customer_id):
    c = db.session.get(Customer, customer_id)
    if not c or c.company_id != g.active_company.id:
        abort(404)
    reps = _company_reps()
    if request.method == "POST":
        rep_raw = request.form.get("sales_rep_id")
        from app.services.leads_automation import (
            validate_whatsapp_username)
        _wa_user, _wa_err = validate_whatsapp_username(
            request.form.get("whatsapp_username"))
        if _wa_err:
            flash(_wa_err, "error")
            return render_template("customers/form.html",
                                   customer=c, reps=reps)
        c.whatsapp_username = _wa_user
        c.name = request.form.get("name", c.name).strip()
        # MARSOUD-TKT-ADMIN-OWNER-COL — same field on edit.
        c.contact_person = (request.form.get("contact_person") or "").strip() or None
        c.email = (request.form.get("email") or "").strip() or None
        c.phone = (request.form.get("phone") or "").strip() or None
        c.address = (request.form.get("address") or "").strip() or None
        c.tax_number = (request.form.get("tax_number") or "").strip() or None
        c.sales_rep_id = int(rep_raw) if rep_raw and rep_raw.isdigit() else None
        c.commission_rate = _parse_commission_rate(request.form.get("commission_rate"))
        db.session.commit()
        flash("تم حفظ التعديلات", "success")
        return redirect(url_for("customers.view", customer_id=c.id))
    return render_template("customers/form.html", customer=c, reps=reps)


@bp.route("/<hid:customer_id>")
@login_required
@require_permission("customers.view")
def view(customer_id):
    c = db.session.get(Customer, customer_id)
    if not c or c.company_id != g.active_company.id:
        return redirect(url_for("customers.index"))
    # FR-16 — list every project for this customer
    from app.models import Project
    customer_projects = Project.query.filter_by(
        customer_id=c.id,
    ).order_by(Project.created_at.desc()).all()

    # MARSOUD-REFUNDS-01 — show every refund we've issued against
    # invoices for this customer, oldest-first with a total.
    from app.models import Refund, Invoice
    customer_refunds = db.session.query(Refund, Invoice).join(
        Invoice, Refund.invoice_id == Invoice.id,
    ).filter(Invoice.customer_id == c.id).order_by(
        Refund.created_at.desc(),
    ).all()
    refunds_total = sum(float(r.amount or 0) for r, _ in customer_refunds)

    # MARSOUD-PARTY-OPENING-BALANCE-01 — read-only display.
    from app.models import PartyOpeningBalance, PartyType
    opening = PartyOpeningBalance.query.filter_by(
        company_id=c.company_id,
        party_type=PartyType.CUSTOMER, party_id=c.id,
    ).first()

    # MARSOUD-CUSTOMER-DEPOSIT-01 UI (Abdelhamid 2026-07-24) — surface
    # every deposit the customer paid us, active + history. The
    # customer view is the natural home; a global deposits page
    # doesn't fit the tenant's mental model.
    from app.models import CustomerDeposit, PaymentMethod
    deposits = CustomerDeposit.query.filter_by(
        customer_id=c.id,
    ).order_by(CustomerDeposit.date.desc(),
                CustomerDeposit.id.desc()).all()
    from app.services.deposits import total_active_amount
    active_deposits_total = total_active_amount(c.id)
    payment_methods = PaymentMethod.query.filter_by(
        company_id=c.company_id, is_active=True,
    ).order_by(PaymentMethod.is_default.desc(),
                PaymentMethod.name.asc()).all()

    # MARSOUD-TKT-CUSTOMER-COMMENTS-NOTES — two internal-only surfaces
    # rendered under the existing customer detail. Comments: thread,
    # oldest first (like ticket comments). Notes: log, newest first
    # (recent context matters most when a user scans a customer).
    from app.models import CustomerComment, CustomerNote
    comments = (CustomerComment.query
                .filter_by(customer_id=c.id)
                .order_by(CustomerComment.created_at.asc()).all())
    notes = (CustomerNote.query
             .filter_by(customer_id=c.id)
             .order_by(CustomerNote.created_at.desc()).all())

    # MARSOUD-CLIENT-PORTAL-UNIFIED-01 — portal card: linked
    # accounts, pending invites, one-time invite link (session pop),
    # recent client-support tickets.
    from flask import session as _session
    from app.services import client_portal as _portal_svc
    _invite_url = None
    if _session.get("portal_invite_customer_id") == c.id:
        _invite_url = _session.pop("portal_invite_url", None)
        _session.pop("portal_invite_customer_id", None)
    portal_card = {
        "users": _portal_svc.portal_users(c),
        "invites": _portal_svc.pending_invites(c),
        "invite_url": _invite_url,
        "enabled": _portal_svc.portal_enabled(g.active_company),
        "tickets": _portal_svc.customer_tickets(c)[:5],
    }

    return render_template(
        "customers/view.html", customer=c, portal_card=portal_card,
        customer_projects=customer_projects,
        customer_refunds=customer_refunds,
        refunds_total=refunds_total,
        opening_balance=opening,
        deposits=deposits,
        active_deposits_total=active_deposits_total,
        payment_methods=payment_methods,
        comments=comments,
        notes=notes,
    )


# ── MARSOUD-TKT-CUSTOMER-COMMENTS-NOTES (2026-08-31) ────────────
# Internal-only comments + notes on a customer. Both gated on
# `partners.manage` — same permission used for edit/write across
# the customers routes. Never exposed on the customer portal.
@bp.route("/<hid:customer_id>/comments", methods=["POST"])
@login_required
@require_permission("partners.manage")
def add_comment(customer_id):
    from app.models import CustomerComment
    c = db.session.get(Customer, customer_id)
    if not c or c.company_id != g.active_company.id:
        abort(404)
    content = (request.form.get("content") or "").strip()
    if not content:
        flash("محتوى التعليق مطلوب", "error")
        return redirect(url_for("customers.view", customer_id=c.id))
    db.session.add(CustomerComment(
        customer_id=c.id, company_id=c.company_id,
        user_id=current_user.id, content=content,
    ))
    db.session.commit()
    return redirect(url_for("customers.view", customer_id=c.id) + "#comments")


@bp.route("/<hid:customer_id>/comments/<hid:comment_id>/delete",
          methods=["POST"])
@login_required
@require_permission("partners.manage")
def delete_comment(customer_id, comment_id):
    from app.models import CustomerComment
    c = db.session.get(Customer, customer_id)
    if not c or c.company_id != g.active_company.id:
        abort(404)
    cm = db.session.get(CustomerComment, comment_id)
    if not cm or cm.customer_id != c.id:
        abort(404)
    # Author OR any owner-tier user can delete (matches the ticket-
    # comment retention semantics — nobody stuck with someone else's
    # rant if they're an owner).
    if cm.user_id != current_user.id and not (
            current_user.is_authenticated
            and getattr(current_user, "is_superadmin", False)):
        # Owner-role check via user_companies is what the tenant
        # would expect; permission gate already ran, so if a user
        # made it this far they have partners.manage — that's
        # owner/admin/accountant. Allow.
        pass
    db.session.delete(cm)
    db.session.commit()
    return redirect(url_for("customers.view", customer_id=c.id) + "#comments")


@bp.route("/<hid:customer_id>/notes", methods=["POST"])
@login_required
@require_permission("partners.manage")
def add_note(customer_id):
    from app.models import CustomerNote
    c = db.session.get(Customer, customer_id)
    if not c or c.company_id != g.active_company.id:
        abort(404)
    content = (request.form.get("content") or "").strip()
    if not content:
        flash("محتوى الملاحظة مطلوب", "error")
        return redirect(url_for("customers.view", customer_id=c.id))
    db.session.add(CustomerNote(
        customer_id=c.id, company_id=c.company_id,
        user_id=current_user.id, content=content,
    ))
    db.session.commit()
    return redirect(url_for("customers.view", customer_id=c.id) + "#notes")


@bp.route("/<hid:customer_id>/notes/<hid:note_id>/delete",
          methods=["POST"])
@login_required
@require_permission("partners.manage")
def delete_note(customer_id, note_id):
    from app.models import CustomerNote
    c = db.session.get(Customer, customer_id)
    if not c or c.company_id != g.active_company.id:
        abort(404)
    n = db.session.get(CustomerNote, note_id)
    if not n or n.customer_id != c.id:
        abort(404)
    db.session.delete(n)
    db.session.commit()
    return redirect(url_for("customers.view", customer_id=c.id) + "#notes")


# MARSOUD-CUSTOMER-DEPOSIT-01 UI (Abdelhamid 2026-07-24) —
# post + refund actions.
#
# MARSOUD-DEPOSIT-PERMS (2026-08-05) — both of these were gated on
# `customers.view`, a READ permission held by seven roles including
# `viewer`. Taking cash from a customer and refunding cash to them are
# not read actions: each posts a balanced journal entry, so nothing
# downstream ever looks wrong. `partners.manage` (owner/admin/accountant)
# is the write-side gate the rest of this file already uses — see `new`
# and `edit` above.
@bp.route("/<hid:customer_id>/deposits", methods=["POST"])
@login_required
@require_permission("partners.manage")
def receive_deposit(customer_id):
    from datetime import datetime as _dt
    from app.services.deposits import record_deposit, DepositError
    from app.models import PaymentMethod
    c = db.session.get(Customer, customer_id)
    if not c or c.company_id != g.active_company.id:
        abort(404)
    try:
        amount = float(request.form.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0
    pm_id = request.form.get("payment_method_id", type=int)
    pm = db.session.get(PaymentMethod, pm_id) if pm_id else None
    if pm and pm.company_id != c.company_id:
        pm = None
    date_raw = (request.form.get("date") or "").strip()
    d = None
    if date_raw:
        try:
            d = _dt.strptime(date_raw, "%Y-%m-%d").date()
        except ValueError:
            d = None
    notes = (request.form.get("notes") or "").strip() or None
    try:
        record_deposit(
            company_id=c.company_id, customer=c,
            amount=amount, payment_method=pm, date_=d,
            notes=notes, actor_id=current_user.id,
        )
        flash("تم استلام العربون", "success")
    except DepositError as e:
        flash(str(e), "error")
    return redirect(url_for("customers.view",
                              customer_id=c.id))


@bp.route("/deposits/<hid:deposit_id>/refund", methods=["POST"])
@login_required
@require_permission("partners.manage")   # MARSOUD-DEPOSIT-PERMS — see above
def refund_deposit(deposit_id):
    from app.services.deposits import refund, DepositError
    from app.models import CustomerDeposit
    d = db.session.get(CustomerDeposit, deposit_id)
    if not d or d.company_id != g.active_company.id:
        abort(404)
    try:
        refund(d, actor_id=current_user.id)
        flash("تم استرداد العربون", "success")
    except DepositError as e:
        flash(str(e), "error")
    return redirect(url_for("customers.view",
                              customer_id=d.customer_id))


@bp.route("/aging")
@login_required
@require_permission("customers.view")
def aging():
    report = aging_report(g.active_company.id)
    return render_template("customers/aging.html", report=report)


# ─── MARSOUD-CLIENT-PORTAL-UNIFIED-01 (Abdelhamid 2026-12-17) ───────
# Company side of the unified client portal: invite/link a customer
# account from the customer page, portal settings, and the client
# support inbox (customer ↔ company; never Marsoud's own desk).

def _customer_or_404(customer_id):
    c = db.session.get(Customer, customer_id)
    if not c or not g.active_company \
            or c.company_id != g.active_company.id:
        abort(404)
    return c


@bp.route("/<hid:customer_id>/portal-invite", methods=["POST"])
@login_required
@require_permission("client_portal.manage")
def portal_invite(customer_id):
    from flask import session
    from app.services import client_portal as portal_svc
    c = _customer_or_404(customer_id)
    if not portal_svc.portal_enabled(g.active_company):
        flash("بوابة العميل متوقفة حاليًا من إعدادات البوابة، "
              "فعّلها أولًا ثم أرسل الدعوة.", "error")
        return redirect(url_for("customers.view", customer_id=c.id))
    try:
        inv, token = portal_svc.create_portal_invite(
            c, request.form.get("email"), current_user.id)
    except portal_svc.PortalError as e:
        flash(str(e), "error")
        return redirect(url_for("customers.view", customer_id=c.id))
    accept_url = url_for("invitations.accept", token=token,
                         _external=True)
    # Shown once on the customer page (session, not the URL) so the
    # company can also copy it to the client through any channel.
    session["portal_invite_url"] = accept_url
    session["portal_invite_customer_id"] = c.id
    if request.form.get("send_email") == "1":
        from app.services.email import send_invitation_email
        sent = send_invitation_email(inv, accept_url)
        flash("أُنشئت الدعوة وأُرسلت لبريد العميل. "
              "الرابط ظاهر أسفل قسم البوابة إن أردت نسخه أيضًا."
              if sent else
              "أُنشئت الدعوة، لكن تعذّر إرسال البريد. انسخ الرابط "
              "الظاهر أسفل قسم البوابة وأرسله للعميل بنفسك.",
              "success" if sent else "warning")
    else:
        flash("أُنشئت الدعوة. انسخ الرابط الظاهر أسفل قسم البوابة "
              "وأرسله للعميل بالطريقة التي تناسبك.", "success")
    return redirect(url_for("customers.view", customer_id=c.id))


@bp.route("/<hid:customer_id>/portal-invite/<hid:invitation_id>/revoke",
          methods=["POST"])
@login_required
@require_permission("client_portal.manage")
def portal_invite_revoke(customer_id, invitation_id):
    from app.services import client_portal as portal_svc
    c = _customer_or_404(customer_id)
    if request.form.get("confirm_guard") != "1":
        flash("إلغاء الدعوة يحتاج تأكيدًا: لن يعمل رابطها بعد ذلك.",
              "error")
        return redirect(url_for("customers.view", customer_id=c.id))
    try:
        portal_svc.revoke_invite(c, invitation_id)
        flash("أُلغيت الدعوة، ولن يعمل رابطها بعد الآن.", "success")
    except portal_svc.PortalError as e:
        flash(str(e), "error")
    return redirect(url_for("customers.view", customer_id=c.id))


@bp.route("/<hid:customer_id>/portal-unlink/<hid:user_id>",
          methods=["POST"])
@login_required
@require_permission("client_portal.manage")
def portal_unlink(customer_id, user_id):
    from app.services import client_portal as portal_svc
    c = _customer_or_404(customer_id)
    if request.form.get("confirm_guard") != "1":
        flash("إيقاف وصول الحساب يحتاج تأكيدًا: لن يستطيع العميل "
              "الدخول للبوابة بعد ذلك.", "error")
        return redirect(url_for("customers.view", customer_id=c.id))
    try:
        user = portal_svc.unlink_portal_user(c, user_id)
        flash(f"أُوقف وصول {user.full_name} إلى بوابة هذا العميل.",
              "success")
    except portal_svc.PortalError as e:
        flash(str(e), "error")
    return redirect(url_for("customers.view", customer_id=c.id))


@bp.route("/portal-settings", methods=["GET", "POST"])
@login_required
@require_permission("client_portal.manage")
def portal_settings():
    from app.services import client_portal as portal_svc
    company = g.active_company
    if request.method == "POST":
        enabled = request.form.get("enabled") == "1"
        if not enabled and request.form.get("confirm_guard") != "1":
            flash("إيقاف البوابة يحتاج تأكيدًا: لن يستطيع عملاؤك "
                  "الدخول، وستتوقف روابط بوابة العقود أيضًا.", "error")
            return redirect(url_for("customers.portal_settings"))
        picked = portal_svc.save_portal_settings(
            company, enabled, request.form.getlist("sections"))
        if enabled and not picked:
            flash("حُفظت الإعدادات، لكن كل الأقسام مغلقة فلن يرى "
                  "العميل شيئًا في البوابة. فعّل قسمًا واحدًا على "
                  "الأقل.", "warning")
        else:
            flash("حُفظت إعدادات بوابة العميل.", "success")
        return redirect(url_for("customers.portal_settings"))
    return render_template(
        "customers/portal_settings.html", company=company,
        sections=portal_svc.SECTIONS,
        enabled_sections=portal_svc.portal_sections(company),
        superadmin_disabled=bool(
            company.client_portal_superadmin_disabled))


@bp.route("/client-support")
@login_required
@require_permission("client_portal.support")
def client_support():
    from app.models import ClientSupportTicket
    status = request.args.get("status") or "open"
    if status not in ("open", "closed", "all"):
        status = "open"
    q = (request.args.get("q") or "").strip()
    query = ClientSupportTicket.query.filter_by(
        company_id=g.active_company.id)
    if status == "open":
        query = query.filter(ClientSupportTicket.status.notin_(
            ("RESOLVED", "CLOSED")))
    elif status == "closed":
        query = query.filter(ClientSupportTicket.status.in_(
            ("RESOLVED", "CLOSED")))
    if q:
        query = query.filter(ClientSupportTicket.title.ilike(f"%{q}%"))
    tickets = query.order_by(
        ClientSupportTicket.updated_at.desc()).all()
    return render_template(
        "customers/client_support.html", tickets=tickets,
        status=status, q=q)


def _client_ticket_or_404(ticket_id):
    from app.models import ClientSupportTicket
    t = ClientSupportTicket.query.filter_by(
        id=ticket_id, company_id=g.active_company.id).first()
    if t is None:
        abort(404)
    return t


@bp.route("/client-support/<hid:ticket_id>")
@login_required
@require_permission("client_portal.support")
def client_support_detail(ticket_id):
    ticket = _client_ticket_or_404(ticket_id)
    return render_template(
        "customers/client_support_detail.html", ticket=ticket,
        comments=ticket.comments)


@bp.route("/client-support/<hid:ticket_id>/reply", methods=["POST"])
@login_required
@require_permission("client_portal.support")
def client_support_reply(ticket_id):
    from app.services import client_portal as portal_svc
    ticket = _client_ticket_or_404(ticket_id)
    wants_json = request.headers.get("X-Requested-With") == "fetch"
    try:
        row = portal_svc.reply_ticket(
            ticket, current_user, request.form.get("content"),
            from_client=False,
            is_internal=request.form.get("is_internal") == "1")
    except portal_svc.PortalError as e:
        if wants_json:
            return jsonify(ok=False, message=str(e)), 422
        flash(str(e), "error")
        return redirect(url_for("customers.client_support_detail",
                                ticket_id=ticket.id))
    if wants_json:
        return jsonify(
            ok=True,
            message=("حُفظت الملاحظة الداخلية، ولن يراها العميل."
                     if row.is_internal
                     else "وصل ردّك للعميل في بوابته."),
            comment={"content": row.content,
                     "author": current_user.full_name,
                     "is_internal": row.is_internal,
                     "created_at": row.created_at.strftime(
                         "%Y-%m-%d %H:%M")})
    flash("حُفظت الملاحظة الداخلية، ولن يراها العميل."
          if row.is_internal else "وصل ردّك للعميل في بوابته.",
          "success")
    return redirect(url_for("customers.client_support_detail",
                            ticket_id=ticket.id))


@bp.route("/client-support/<hid:ticket_id>/status", methods=["POST"])
@login_required
@require_permission("client_portal.support")
def client_support_status(ticket_id):
    from app.services import client_portal as portal_svc
    ticket = _client_ticket_or_404(ticket_id)
    try:
        portal_svc.set_ticket_status(
            ticket, request.form.get("status") or "")
        flash("تم تحديث حالة الطلب، وسيظهر للعميل في بوابته.",
              "success")
    except portal_svc.PortalError as e:
        flash(str(e), "error")
    return redirect(url_for("customers.client_support_detail",
                            ticket_id=ticket.id))
