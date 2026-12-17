"""MARSOUD-CLIENT-PORTAL-UNIFIED-01 (Abdelhamid 2026-12-17) — the
unified client portal: one account home (/portal/) for a company's
customer — projects + authenticated documents, all their contracts
(sprints, acceptance items, accept/comment), issued invoices with
payment state (PDF, NO online payment), acceptance minutes, price
quotes, shared files, and client support tickets — under the
company's identity, with a company on/off + section settings and a
superadmin kill switch.

Isolation rule for EVERY query here: company_id = the customer's
company AND customer_id = the linked customer. Nothing is fetched by
id alone. The contract guest token stays a limited single-contract
door (routes/contracts.py); this module is the account door.
"""
from datetime import datetime

from app import db
from app.models import (
    AcceptanceMinute, ClientSupportComment, ClientSupportTicket,
    Company, Contract, ContractPayment, ContractStatus, Customer,
    Document, DocumentVisibility, Invitation, Invoice, InvoiceStatus,
    NotificationKind, Project, User,
)
from app.models.client_portal import (
    CLIENT_TICKET_CLOSED, CLIENT_TICKET_IN_PROGRESS, CLIENT_TICKET_OPEN,
    CLIENT_TICKET_PRIORITIES, CLIENT_TICKET_RESOLVED,
    CLIENT_TICKET_WAITING,
)
from app.models.user import user_companies
from app.services.permissions import generate_invite_token, get_user_role


class PortalError(Exception):
    """Human Arabic message, safe to flash as-is."""


# ─── Sections + switches ─────────────────────────────────────────────
SECTIONS = (
    ("projects", "المشاريع", "مشاريع العميل ومراحلها واعتماد التسليم"),
    ("contracts", "العقود", "عقود العميل وسبرنتاتها وبنود القبول ومحاضر القبول"),
    ("invoices", "الفواتير", "الفواتير الصادرة وحالة سدادها ونسخها PDF"),
    ("quotes", "عروض الأسعار", "عروض الأسعار المُعدّة للعميل ونسخها PDF"),
    ("files", "الملفات", "الملفات المشاركة مع العميل على مشاريعه"),
    ("support", "الدعم", "طلبات دعم العميل لدى شركتك وردود فريقك"),
)
SECTION_KEYS = tuple(k for k, _, _ in SECTIONS)
SECTION_LABELS_AR = {k: label for k, label, _ in SECTIONS}


def portal_sections(company):
    """Enabled section keys for a company (empty/NULL stored = all)."""
    raw = (getattr(company, "client_portal_sections", None) or "").strip()
    if not raw:
        return set(SECTION_KEYS)
    return {k.strip() for k in raw.split(",") if k.strip() in SECTION_KEYS}


def section_enabled(company, key):
    return key in portal_sections(company)


def portal_enabled(company):
    """Account portal AND guest contract links share one switch pair:
    company off or superadmin-disabled = the whole client surface is
    closed. The company cannot override the superadmin switch."""
    if company is None:
        return False
    if getattr(company, "client_portal_superadmin_disabled", False):
        return False
    return bool(getattr(company, "client_portal_enabled", True))


def save_portal_settings(company, enabled, section_keys):
    company.client_portal_enabled = bool(enabled)
    picked = [k for k in SECTION_KEYS if k in set(section_keys or [])]
    company.client_portal_sections = ",".join(picked)
    db.session.commit()
    return picked


# ─── Scoped reads (company + customer, always) ──────────────────────
def customer_projects(customer, q=""):
    query = Project.query.filter_by(
        customer_id=customer.id, company_id=customer.company_id)
    if q:
        query = query.filter(Project.name.ilike(f"%{q}%"))
    return query.order_by(Project.created_at.desc()).all()


def customer_contracts(customer, q=""):
    """All the customer's contracts except internal drafts — a DRAFT
    contract is still being prepared and is not the client's yet."""
    query = Contract.query.filter_by(
        customer_id=customer.id, company_id=customer.company_id).filter(
        Contract.deleted_at.is_(None),
        Contract.status != ContractStatus.DRAFT)
    if q:
        query = query.filter(Contract.title.ilike(f"%{q}%"))
    return query.order_by(Contract.created_at.desc()).all()


def contract_for_customer(customer, contract_id):
    return Contract.query.filter_by(
        id=contract_id, customer_id=customer.id,
        company_id=customer.company_id).filter(
        Contract.deleted_at.is_(None),
        Contract.status != ContractStatus.DRAFT).first()


def customer_minutes(customer, contract_id=None):
    query = (AcceptanceMinute.query
             .join(Contract, AcceptanceMinute.contract_id == Contract.id)
             .filter(AcceptanceMinute.company_id == customer.company_id,
                     Contract.customer_id == customer.id,
                     Contract.company_id == customer.company_id,
                     Contract.deleted_at.is_(None)))
    if contract_id:
        query = query.filter(AcceptanceMinute.contract_id == contract_id)
    return query.order_by(AcceptanceMinute.accepted_at.desc()).all()


def minute_for_customer(customer, contract_id, minute_id):
    return (AcceptanceMinute.query
            .join(Contract, AcceptanceMinute.contract_id == Contract.id)
            .filter(AcceptanceMinute.id == minute_id,
                    AcceptanceMinute.contract_id == contract_id,
                    AcceptanceMinute.company_id == customer.company_id,
                    Contract.customer_id == customer.id,
                    Contract.company_id == customer.company_id).first())


# Issued = actually sent to the client. DRAFT is a quote (below);
# VOIDED/CANCELLED never happened from the client's side.
ISSUED_INVOICE_STATUSES = (
    InvoiceStatus.SENT, InvoiceStatus.PARTIALLY_PAID, InvoiceStatus.PAID,
    InvoiceStatus.OVERDUE, InvoiceStatus.REFUNDED,
    InvoiceStatus.PARTIALLY_REFUNDED, InvoiceStatus.WRITTEN_OFF,
)

INVOICE_STATUS_LABELS_AR = {
    "SENT": "صادرة — بانتظار السداد",
    "PARTIALLY_PAID": "مسددة جزئيًا",
    "PAID": "مسددة بالكامل",
    "OVERDUE": "متأخرة عن موعد السداد",
    "REFUNDED": "مستردة",
    "PARTIALLY_REFUNDED": "مستردة جزئيًا",
    "WRITTEN_OFF": "مُعفاة من السداد",
    "DRAFT": "عرض سعر",
}
INVOICE_STATUS_BADGE = {
    "SENT": "badge-sent", "PARTIALLY_PAID": "badge-partial",
    "PAID": "badge-paid", "OVERDUE": "badge-overdue",
    "REFUNDED": "badge-refunded", "PARTIALLY_REFUNDED": "badge-refunded",
    "WRITTEN_OFF": "badge-cancelled", "DRAFT": "badge-draft",
}


def _contract_linked_invoice_ids(customer):
    """Invoice ids generated from contract payments. A DRAFT among
    them is an internal draft awaiting accounting approval — never a
    price quote, never shown to the client."""
    rows = (db.session.query(ContractPayment.invoice_id)
            .join(Contract, ContractPayment.contract_id == Contract.id)
            .filter(Contract.customer_id == customer.id,
                    Contract.company_id == customer.company_id,
                    ContractPayment.invoice_id.isnot(None)).all())
    return {r[0] for r in rows}


def customer_invoices(customer, q="", status=""):
    query = Invoice.query.filter_by(
        customer_id=customer.id, company_id=customer.company_id).filter(
        Invoice.status.in_(ISSUED_INVOICE_STATUSES))
    if status:
        try:
            query = query.filter(
                Invoice.status == InvoiceStatus(status))
        except ValueError:
            pass
    if q:
        query = query.filter(Invoice.number.ilike(f"%{q}%"))
    return query.order_by(Invoice.issue_date.desc(),
                          Invoice.id.desc()).all()


def customer_quotes(customer, q=""):
    """Price quotes = DRAFT invoices authored as quotes (the tenant
    copy already calls DRAFT «عرض سعر»), minus contract-payment
    drafts which are internal."""
    linked = _contract_linked_invoice_ids(customer)
    query = Invoice.query.filter_by(
        customer_id=customer.id, company_id=customer.company_id,
        status=InvoiceStatus.DRAFT)
    if linked:
        query = query.filter(~Invoice.id.in_(linked))
    if q:
        query = query.filter(Invoice.number.ilike(f"%{q}%"))
    return query.order_by(Invoice.issue_date.desc(),
                          Invoice.id.desc()).all()


def invoice_for_customer(customer, invoice_id):
    """One invoice the client may open/download: issued, or a quote.
    Anything else (another customer's, another company's, a contract
    draft, voided/cancelled) is indistinguishable from missing."""
    inv = Invoice.query.filter_by(
        id=invoice_id, customer_id=customer.id,
        company_id=customer.company_id).first()
    if inv is None:
        return None
    if inv.status in ISSUED_INVOICE_STATUSES:
        return inv
    if (inv.status == InvoiceStatus.DRAFT
            and inv.id not in _contract_linked_invoice_ids(customer)):
        return inv
    return None


def invoice_is_quote(invoice):
    return invoice.status == InvoiceStatus.DRAFT


def customer_files(customer, q=""):
    """CLIENT-visible documents across the customer's projects, each
    with its project so the download route can re-prove ownership."""
    project_ids = [p.id for p in customer_projects(customer)]
    if not project_ids:
        return []
    query = Document.query.filter_by(
        company_id=customer.company_id, source_type="PROJECT",
        visibility=DocumentVisibility.CLIENT.value).filter(
        Document.source_id.in_(project_ids))
    if q:
        query = query.filter(Document.name.ilike(f"%{q}%"))
    docs = query.order_by(Document.created_at.desc()).all()
    projects = {p.id: p for p in customer_projects(customer)}
    return [{"doc": d, "project": projects.get(d.source_id)}
            for d in docs if projects.get(d.source_id)]


def home_summary(customer, company):
    """Counts + the few rows the unified home shows. Sections the
    company turned off contribute nothing."""
    sections = portal_sections(company)
    out = {"sections": sections}
    out["projects"] = (customer_projects(customer)
                       if "projects" in sections else [])
    out["contracts"] = (customer_contracts(customer)
                        if "contracts" in sections else [])
    invoices = (customer_invoices(customer)
                if "invoices" in sections else [])
    out["invoices"] = invoices
    out["open_invoices"] = [i for i in invoices if i.balance > 0.005
                            and i.status in (InvoiceStatus.SENT,
                                             InvoiceStatus.PARTIALLY_PAID,
                                             InvoiceStatus.OVERDUE)]
    out["quotes"] = (customer_quotes(customer)
                     if "quotes" in sections else [])
    out["files"] = (customer_files(customer)
                    if "files" in sections else [])
    tickets = (customer_tickets(customer)
               if "support" in sections else [])
    out["tickets"] = tickets
    out["open_tickets"] = [t for t in tickets if t.is_open]
    # Sprints waiting on the client's review — the one action the
    # home must surface first.
    from app.models import SprintStatus
    out["waiting_reviews"] = [
        (c, s) for c in out["contracts"] for s in c.sprints
        if s.status == SprintStatus.IN_REVIEW]
    return out


# ─── Invite / link / unlink (from the customer page) ────────────────
def portal_users(customer):
    return (User.query.filter_by(linked_customer_id=customer.id)
            .order_by(User.created_at).all())


def pending_invites(customer):
    return (Invitation.query.filter_by(
        customer_id=customer.id, company_id=customer.company_id)
        .filter(Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                Invitation.expires_at > datetime.utcnow())
        .order_by(Invitation.created_at.desc()).all())


def create_portal_invite(customer, email, invited_by_id):
    """Create a client-portal invitation for a customer.

    Refuses, with a human reason, when the email already belongs to:
    a member of this company (staff must not become a client account),
    an account linked to another customer, or an account already
    linked to THIS customer (they already have access). Returns
    (invitation, raw_token). Caller sends the email / shows the link.
    """
    email = (email or "").strip().lower()
    if not email or "@" not in email or "." not in email.split("@")[-1]:
        raise PortalError(
            "اكتب بريدًا إلكترونيًا صحيحًا للعميل، مثل name@company.com، "
            "ثم أعد المحاولة.")
    existing = User.query.filter_by(email=email).first()
    if existing is not None:
        if existing.linked_customer_id == customer.id:
            raise PortalError(
                "هذا البريد لديه حساب بوابة مرتبط بهذا العميل بالفعل — "
                "يمكنه الدخول مباشرة، لا حاجة لدعوة جديدة.")
        if existing.linked_customer_id:
            raise PortalError(
                "هذا البريد مرتبط بحساب عميل آخر، فلا يمكن ربطه بهذا "
                "العميل أيضًا. استخدم بريدًا مختلفًا لهذا العميل.")
        if get_user_role(existing.id, customer.company_id):
            raise PortalError(
                "هذا البريد يخص عضوًا في فريق شركتك، وحساب العميل يجب "
                "أن يكون منفصلًا عن حسابات الفريق. استخدم بريد العميل "
                "نفسه.")
    dup = (Invitation.query.filter_by(
        customer_id=customer.id, company_id=customer.company_id,
        email=email)
        .filter(Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                Invitation.expires_at > datetime.utcnow()).first())
    if dup is not None:
        raise PortalError(
            "توجد دعوة سارية لهذا البريد بالفعل. انسخ رابطها من القائمة "
            "أو ألغِها أولًا ثم أنشئ دعوة جديدة.")
    token = generate_invite_token({
        "email": email, "company_id": customer.company_id,
        "role": "client", "customer_id": customer.id,
    })
    inv = Invitation(
        company_id=customer.company_id, customer_id=customer.id,
        email=email, role="client", token=token,
        invited_by_id=invited_by_id)
    db.session.add(inv)
    db.session.commit()
    return inv, token


def revoke_invite(customer, invitation_id):
    inv = Invitation.query.filter_by(
        id=invitation_id, customer_id=customer.id,
        company_id=customer.company_id).first()
    if inv is None or inv.accepted_at or inv.revoked_at:
        raise PortalError("هذه الدعوة غير موجودة أو لم تعد سارية.")
    inv.revoked_at = datetime.utcnow()
    db.session.commit()
    return inv


def unlink_portal_user(customer, user_id):
    """Remove a portal account's access to this customer: clear the
    link and drop the client membership in this company. The account
    itself (and any other company membership) is untouched."""
    user = User.query.filter_by(
        id=user_id, linked_customer_id=customer.id).first()
    if user is None:
        raise PortalError("هذا الحساب غير مرتبط بهذا العميل.")
    user.linked_customer_id = None
    if get_user_role(user.id, customer.company_id) == "client":
        db.session.execute(user_companies.delete().where(
            (user_companies.c.user_id == user.id)
            & (user_companies.c.company_id == customer.company_id)))
    db.session.commit()
    return user


def accept_portal_invite(user, invitation):
    """Wire an accepted client invitation: link + client role only.
    Raises PortalError instead of ever overwriting an existing link
    or demoting a staff member."""
    customer = db.session.get(Customer, invitation.customer_id)
    if customer is None or customer.company_id != invitation.company_id:
        raise PortalError(
            "هذه الدعوة لم تعد صالحة. اطلب من الشركة إرسال دعوة جديدة.")
    if user.linked_customer_id and user.linked_customer_id != customer.id:
        raise PortalError(
            "حسابك مرتبط بعميل آخر، فلا يمكن ربطه بهذا العميل أيضًا. "
            "تواصل مع الشركة لحل ذلك.")
    role = get_user_role(user.id, customer.company_id)
    if role and role != "client":
        raise PortalError(
            "حسابك عضو في فريق هذه الشركة، فلا يمكن تحويله لحساب عميل. "
            "تواصل مع الشركة لحل ذلك.")
    from app.services.roles import set_membership_role
    user.linked_customer_id = customer.id
    set_membership_role(user.id, customer.company_id, "client",
                        allow_downgrade=False, commit=False)
    return customer


# ─── Client support (customer ↔ company, never Marsoud's desk) ─────
def customer_tickets(customer, status=""):
    query = ClientSupportTicket.query.filter_by(
        customer_id=customer.id, company_id=customer.company_id)
    if status == "open":
        query = query.filter(ClientSupportTicket.status.notin_(
            (CLIENT_TICKET_RESOLVED, CLIENT_TICKET_CLOSED)))
    elif status == "closed":
        query = query.filter(ClientSupportTicket.status.in_(
            (CLIENT_TICKET_RESOLVED, CLIENT_TICKET_CLOSED)))
    return query.order_by(
        ClientSupportTicket.updated_at.desc()).all()


def ticket_for_customer(customer, ticket_id):
    return ClientSupportTicket.query.filter_by(
        id=ticket_id, customer_id=customer.id,
        company_id=customer.company_id).first()


def _staff_recipient_ids(company_id):
    rows = db.session.execute(
        user_companies.select().where(
            (user_companies.c.company_id == company_id)
            & (user_companies.c.role.in_(
                ("owner", "admin", "project_manager"))))).fetchall()
    return [r.user_id for r in rows]


def _notify_staff(ticket, title):
    try:
        from app.services.opsflow_extras import notify_users
        from flask import url_for
        notify_users(
            _staff_recipient_ids(ticket.company_id),
            company_id=ticket.company_id,
            kind=NotificationKind.CLIENT_SUPPORT.value,
            title=title, body=ticket.title,
            link_url=url_for("customers.client_support_detail",
                             ticket_id=ticket.id))
    except Exception:  # noqa: BLE001 — bell must not break the ticket
        db.session.rollback()


def _notify_client(ticket, title):
    try:
        from app.services.opsflow_extras import notify
        from flask import url_for
        notify(ticket.created_by_id, company_id=ticket.company_id,
               kind=NotificationKind.CLIENT_SUPPORT.value,
               title=title, body=ticket.title,
               link_url=url_for("portal.support_detail",
                                ticket_id=ticket.id))
    except Exception:  # noqa: BLE001
        db.session.rollback()


def create_ticket(customer, user, title, description, priority="MEDIUM"):
    title = (title or "").strip()
    if not title:
        raise PortalError(
            "اكتب عنوانًا قصيرًا يصف المشكلة، ثم أرسل الطلب.")
    if priority not in CLIENT_TICKET_PRIORITIES:
        priority = "MEDIUM"
    ticket = ClientSupportTicket(
        company_id=customer.company_id, customer_id=customer.id,
        created_by_id=user.id, title=title[:200],
        description=(description or "").strip() or None,
        priority=priority, status=CLIENT_TICKET_OPEN,
        last_reply_at=datetime.utcnow(), last_reply_by_client=True)
    db.session.add(ticket)
    db.session.commit()
    _notify_staff(ticket, f"طلب دعم جديد من {customer.name}")
    return ticket


def reply_ticket(ticket, user, content, *, from_client, is_internal=False):
    content = (content or "").strip()
    if not content:
        raise PortalError("اكتب رسالتك أولًا، ثم اضغط إرسال.")
    row = ClientSupportComment(
        ticket_id=ticket.id, company_id=ticket.company_id,
        customer_id=ticket.customer_id, user_id=user.id,
        content=content, from_client=from_client,
        is_internal=bool(is_internal) and not from_client)
    db.session.add(row)
    ticket.updated_at = datetime.utcnow()
    ticket.last_reply_at = datetime.utcnow()
    ticket.last_reply_by_client = from_client
    if from_client and ticket.status in (CLIENT_TICKET_WAITING,
                                         CLIENT_TICKET_RESOLVED):
        ticket.status = CLIENT_TICKET_IN_PROGRESS
        ticket.resolved_at = None
    if not from_client and not row.is_internal \
            and ticket.status == CLIENT_TICKET_OPEN:
        ticket.status = CLIENT_TICKET_IN_PROGRESS
    db.session.commit()
    if from_client:
        _notify_staff(ticket, f"رد جديد من {ticket.customer.name} "
                              "على طلب الدعم")
    elif not row.is_internal:
        _notify_client(ticket, "رد جديد على طلب الدعم الخاص بك")
    return row


def set_ticket_status(ticket, status, *, by_client=False):
    allowed = (CLIENT_TICKET_OPEN, CLIENT_TICKET_IN_PROGRESS,
               CLIENT_TICKET_WAITING, CLIENT_TICKET_RESOLVED,
               CLIENT_TICKET_CLOSED)
    if status not in allowed:
        raise PortalError("اختر حالة صحيحة للطلب.")
    if by_client and status not in (CLIENT_TICKET_CLOSED,
                                    CLIENT_TICKET_OPEN):
        raise PortalError("يمكنك إغلاق الطلب أو إعادة فتحه فقط.")
    ticket.status = status
    ticket.updated_at = datetime.utcnow()
    ticket.resolved_at = (datetime.utcnow()
                          if status == CLIENT_TICKET_RESOLVED else None)
    db.session.commit()
    if not by_client:
        _notify_client(
            ticket, f"تحديث على طلب الدعم: {ticket.status_label_ar}")
    return ticket


# ─── Superadmin layer ────────────────────────────────────────────────
def superadmin_overview():
    rows = []
    for company in Company.query.order_by(Company.name).all():
        linked = (db.session.query(User.id)
                  .join(Customer, User.linked_customer_id == Customer.id)
                  .filter(Customer.company_id == company.id).count())
        pending = (Invitation.query.filter_by(company_id=company.id)
                   .filter(Invitation.customer_id.isnot(None),
                           Invitation.accepted_at.is_(None),
                           Invitation.revoked_at.is_(None),
                           Invitation.expires_at > datetime.utcnow())
                   .count())
        open_tickets = (ClientSupportTicket.query.filter_by(
            company_id=company.id).filter(
            ClientSupportTicket.status.notin_(
                (CLIENT_TICKET_RESOLVED, CLIENT_TICKET_CLOSED))).count())
        rows.append({
            "company": company,
            "enabled": portal_enabled(company),
            "company_enabled": bool(company.client_portal_enabled),
            "superadmin_disabled": bool(
                company.client_portal_superadmin_disabled),
            "sections": sorted(portal_sections(company)),
            "linked_users": linked,
            "pending_invites": pending,
            "open_tickets": open_tickets,
        })
    return rows
