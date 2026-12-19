"""MARSOUD-PUSH-COMPLETE-01 (Abdelhamid 2026-12-19) — push
preferences + delivery log.

PushPreference rows come in two shapes:
  · user row    (user_id set, company_id set) — this user's choices
    inside one company (master switch + per-category switches).
  · company row (user_id NULL, company_id set) — the company's
    master switch, managed by owner/admin from the app and by
    superadmin cross-company. A company row can only turn push
    OFF for everyone; it never overrides a user's own OFF.

PushDeliveryLog is the send ledger the audit found missing: one
row per notification dispatch (queued → sent/partial/failed/
skipped_*), so superadmin can see whether push is alive, why it
skipped, and how many devices accepted. No token strings, no
message bodies — counts and reasons only.
"""
import json
from datetime import datetime

from app import db


# Category key → Arabic label (mobile settings + superadmin).
PUSH_CATEGORIES = {
    "tasks": "المهام والمنشن",
    "leads": "الليدز والاجتماعات",
    "whatsapp": "واتساب",
    "approvals": "الموافقات والطلبات",
    "finance": "الفواتير والمالية والعقود",
    "hr": "الحضور والموارد البشرية",
    "reports": "التقارير والمشاريع",
    "support": "الدعم",
    "system": "النظام والبث والأمان",
}

# NotificationKind value → category. Unknown kinds fall into
# "system" so a future kind still pushes (and can be muted).
KIND_CATEGORY = {
    "TASK_ASSIGNED": "tasks", "TASK_DEADLINE_24H": "tasks",
    "TASK_STATUS_CHANGED": "tasks", "TASK_COMMENT": "tasks",
    "TASK_UPDATED": "tasks", "MENTION": "tasks",
    "NEW_LEAD": "leads", "LEAD_STATUS_CHANGED": "leads",
    "LEAD_REMINDER": "leads", "LEAD_ESCALATION": "leads",
    "MEETING_REMINDER": "leads",
    "WHATSAPP_MESSAGE": "whatsapp", "WHATSAPP_QUALITY": "whatsapp",
    "WHATSAPP_AI": "whatsapp",
    "APPROVAL_REQUESTED": "approvals",
    "APPROVAL_DECIDED": "approvals",
    "INVOICE_ALERT": "finance", "VENDOR_BILL_OVERDUE": "finance",
    "CASHFLOW_NEGATIVE": "finance", "BUDGET_OVERRUN": "finance",
    "CONTRACT_ALERT": "finance", "QUOTA_THRESHOLD": "finance",
    "ATTENDANCE_ALERT": "hr", "HR_ALERT": "hr",
    "DIGEST_DRAFT_READY": "reports",
    "EMPLOYEE_REPORT_SUBMITTED": "reports",
    "PROJECT_DELIVERED": "reports",
    "PROJECT_FEEDBACK_REQUESTED": "reports",
    "PROJECT_FEEDBACK_SUBMITTED": "reports",
    "CLIENT_SUPPORT": "support", "SUPPORT_TICKET": "support",
    "BROADCAST": "system", "SECURITY_ALERT": "system",
}


def category_for_kind(kind):
    key = kind.value if hasattr(kind, "value") else str(kind or "")
    return KIND_CATEGORY.get(key, "system")


class PushPreference(db.Model):
    __tablename__ = "push_preferences"

    id = db.Column(db.Integer, primary_key=True)
    # NULL user_id = company-level master switch row.
    user_id = db.Column(db.Integer,
                        db.ForeignKey("users.id", ondelete="CASCADE"),
                        nullable=True, index=True)
    company_id = db.Column(db.Integer,
                           db.ForeignKey("companies.id",
                                         ondelete="CASCADE"),
                           nullable=False, index=True)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    # JSON {category: bool}; missing category = enabled.
    categories_json = db.Column(db.Text, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("user_id", "company_id",
                            name="uq_push_pref_user_company"),
    )

    @property
    def categories(self):
        try:
            data = json.loads(self.categories_json or "{}")
        except (TypeError, ValueError):
            data = {}
        return {k: bool(data.get(k, True)) for k in PUSH_CATEGORIES}

    def set_categories(self, values):
        current = self.categories
        for k, v in (values or {}).items():
            if k in PUSH_CATEGORIES:
                current[k] = bool(v)
        self.categories_json = json.dumps(current)


# Delivery statuses (plain strings, Arabic labels for superadmin).
PUSH_LOG_STATUSES = {
    "queued": "في الطابور",
    "sent": "وصل للأجهزة",
    "partial": "وصل لبعض الأجهزة",
    "failed": "فشل الإرسال",
    "skipped_no_token": "لا جهاز مسجل",
    "skipped_disabled": "موقوف بالتفضيلات",
    "skipped_not_configured": "Firebase غير مهيأ",
    "skipped_duplicate": "مكرر — لم يُرسل",
}


class PushDeliveryLog(db.Model):
    __tablename__ = "push_delivery_logs"

    id = db.Column(db.Integer, primary_key=True)
    notification_id = db.Column(
        db.Integer,
        db.ForeignKey("notifications.id", ondelete="CASCADE"),
        nullable=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                        nullable=False, index=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    kind = db.Column(db.String(40), nullable=False, default="")
    category = db.Column(db.String(20), nullable=False, default="system")
    status = db.Column(db.String(30), nullable=False, index=True,
                       default="queued")
    reason = db.Column(db.String(300), nullable=True)
    devices_total = db.Column(db.Integer, nullable=False, default=0)
    devices_sent = db.Column(db.Integer, nullable=False, default=0)
    devices_failed = db.Column(db.Integer, nullable=False, default=0)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow, nullable=False)

    @property
    def status_label_ar(self):
        return PUSH_LOG_STATUSES.get(self.status, self.status)
