"""MARSOUD-CLIENT-PORTAL-UNIFIED-01 (Abdelhamid 2026-12-17) — client
support tickets: a company's OWN customers asking THAT company for
help, inside the unified client portal (/portal/support).

Deliberately separate from app/models/support.py: that desk is the
tenant company asking Marsoud (Manasty) for help, filtered by company
only. These rows carry customer_id and are filtered by
company_id + customer_id on every read, so a client can never see
another customer's ticket or the tenant's Marsoud tickets.
"""
from datetime import datetime
from app import db

CLIENT_TICKET_OPEN = "OPEN"
CLIENT_TICKET_IN_PROGRESS = "IN_PROGRESS"
CLIENT_TICKET_WAITING = "WAITING_ON_CLIENT"
CLIENT_TICKET_RESOLVED = "RESOLVED"
CLIENT_TICKET_CLOSED = "CLOSED"
ALL_CLIENT_TICKET_STATUSES = (
    CLIENT_TICKET_OPEN, CLIENT_TICKET_IN_PROGRESS, CLIENT_TICKET_WAITING,
    CLIENT_TICKET_RESOLVED, CLIENT_TICKET_CLOSED,
)
CLIENT_TICKET_STATUS_LABELS_AR = {
    CLIENT_TICKET_OPEN: "مفتوحة",
    CLIENT_TICKET_IN_PROGRESS: "قيد المعالجة",
    CLIENT_TICKET_WAITING: "بانتظار ردّك",
    CLIENT_TICKET_RESOLVED: "تم الحل",
    CLIENT_TICKET_CLOSED: "مغلقة",
}
# Same wording from the company's side of the desk.
CLIENT_TICKET_STATUS_LABELS_STAFF_AR = {
    CLIENT_TICKET_OPEN: "جديدة",
    CLIENT_TICKET_IN_PROGRESS: "قيد المعالجة",
    CLIENT_TICKET_WAITING: "بانتظار رد العميل",
    CLIENT_TICKET_RESOLVED: "تم الحل",
    CLIENT_TICKET_CLOSED: "مغلقة",
}
CLIENT_TICKET_STATUS_BADGE = {
    CLIENT_TICKET_OPEN: "badge-overdue",
    CLIENT_TICKET_IN_PROGRESS: "badge-partial",
    CLIENT_TICKET_WAITING: "badge-sent",
    CLIENT_TICKET_RESOLVED: "badge-paid",
    CLIENT_TICKET_CLOSED: "badge-cancelled",
}

CLIENT_TICKET_PRIORITIES = ("LOW", "MEDIUM", "HIGH")
CLIENT_TICKET_PRIORITY_LABELS_AR = {
    "LOW": "منخفضة", "MEDIUM": "متوسطة", "HIGH": "عالية",
}


class ClientSupportTicket(db.Model):
    __tablename__ = "client_support_tickets"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=False, index=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    status = db.Column(db.String(30), nullable=False,
                       default=CLIENT_TICKET_OPEN, index=True)
    priority = db.Column(db.String(20), nullable=False, default="MEDIUM")
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                               nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)
    resolved_at = db.Column(db.DateTime, nullable=True)
    last_reply_at = db.Column(db.DateTime, nullable=True)
    last_reply_by_client = db.Column(db.Boolean, nullable=False,
                                     default=True)

    company = db.relationship("Company")
    customer = db.relationship("Customer")
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    assigned_to = db.relationship("User", foreign_keys=[assigned_to_id])
    comments = db.relationship(
        "ClientSupportComment", backref="ticket",
        cascade="all, delete-orphan",
        order_by="ClientSupportComment.created_at")

    @property
    def status_label_ar(self):
        return CLIENT_TICKET_STATUS_LABELS_AR.get(self.status, self.status)

    @property
    def status_label_staff_ar(self):
        return CLIENT_TICKET_STATUS_LABELS_STAFF_AR.get(
            self.status, self.status)

    @property
    def badge_class(self):
        return CLIENT_TICKET_STATUS_BADGE.get(self.status, "badge-draft")

    @property
    def is_open(self):
        return self.status not in (CLIENT_TICKET_RESOLVED,
                                   CLIENT_TICKET_CLOSED)


class ClientSupportComment(db.Model):
    __tablename__ = "client_support_comments"
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(
        db.Integer,
        db.ForeignKey("client_support_tickets.id", ondelete="CASCADE"),
        nullable=False, index=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"),
                            nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                        nullable=False)
    content = db.Column(db.Text, nullable=False)
    # Staff-only note: never rendered on the client side.
    is_internal = db.Column(db.Boolean, nullable=False, default=False)
    # True when the author is the client (portal account), False for staff.
    from_client = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    user = db.relationship("User", foreign_keys=[user_id])
