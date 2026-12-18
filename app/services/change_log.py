"""MARSOUD-REALTIME-SPEED-01 (Abdelhamid 2026-12-18) — company change
feed writer + reader helpers.

Writer: a SQLAlchemy ``before_flush`` listener records one
``company_change_log`` row per tracked entity created/updated/deleted
in the SAME transaction, so the feed can never announce a change that
rolled back, and no route/service needs to remember to emit. Tracked
surfaces: tasks, leads, whatsapp, approvals, invoices, contracts,
customers, notifications, projects.

Safety rails:
- If the table does not exist yet (pre-migration process), the
  listener is a no-op — it must never break a business write.
- Per-company opt-out (``change_feed_enabled``) + superadmin kill
  switch (``change_feed_superadmin_disabled``), cached 30s.
- Rows carry no payload; readers re-fetch through permission-gated
  endpoints, so nothing leaks across roles or companies.
"""
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import event, inspect, text

from app import db
from app.services import perf_cache

# model class name -> mobile surface key
TRACKED = {
    "Task": "tasks",
    "TaskComment": "tasks",
    "Lead": "leads",
    "LeadActivity": "leads",
    "WhatsAppConversation": "whatsapp",
    "WhatsAppMessage": "whatsapp",
    "Invoice": "invoices",
    "Contract": "contracts",
    "Customer": "customers",
    "Notification": "notifications",
    "Project": "projects",
    "LeaveRequest": "approvals",
    "LatePermissionRequest": "approvals",
    "AdvanceRequest": "approvals",
    "CashCustodyRequest": "approvals",
    "ItemCustodyRequest": "approvals",
    "PurchaseOrder": "approvals",
}

RETENTION_DAYS = 7
RETENTION_MAX_PER_COMPANY = 5000

_state = {"registered": False, "table_ok_at": 0.0, "table_ok": False}
_lock = threading.Lock()


def feed_enabled(company_id, connection=None):
    """Company switch AND not superadmin-disabled (cached 30s)."""
    if not company_id:
        return False
    key = f"change_feed_enabled:{company_id}"
    cached = perf_cache.get(key)
    if cached is not None:
        return cached
    enabled = True
    try:
        conn = connection or db.session.connection()
        row = conn.execute(text(
            "SELECT change_feed_enabled, "
            "change_feed_superadmin_disabled FROM companies "
            "WHERE id = :cid"), {"cid": company_id}).first()
        if row is not None:
            enabled = bool(row[0]) and not bool(row[1])
    except Exception:
        # Columns not migrated yet → feed on (table guard still applies)
        enabled = True
    return perf_cache.set(key, enabled, 30)


def invalidate_company(company_id):
    perf_cache.invalidate(f"change_feed_enabled:{company_id}")


def _actor_id():
    try:
        from flask import g, has_request_context
        if has_request_context():
            user = getattr(g, "_login_user", None)
            if user is not None and getattr(user, "id", None):
                return user.id
    except Exception:
        pass
    return None


def _emit(connection, target, action):
    """Mapper-event writer: INSERT in the same transaction/connection,
    so ids exist and rollback removes the feed row too."""
    try:
        surface = TRACKED.get(type(target).__name__)
        company_id = getattr(target, "company_id", None)
        if surface is None or not company_id:
            return
        # Table guard (cached): pre-migration processes no-op.
        now = time.monotonic()
        if now - _state["table_ok_at"] >= 60:
            try:
                _state["table_ok"] = inspect(
                    connection).has_table("company_change_log")
            except Exception:
                _state["table_ok"] = False
            _state["table_ok_at"] = now
        if not _state["table_ok"]:
            return
        if not feed_enabled(company_id, connection=connection):
            return
        connection.execute(text(
            "INSERT INTO company_change_log "
            "(company_id, surface, entity_type, entity_id, action, "
            "actor_id, created_at) VALUES "
            "(:cid, :surface, :etype, :eid, :action, :actor, :now)"),
            {"cid": company_id, "surface": surface,
             "etype": type(target).__name__,
             "eid": getattr(target, "id", None), "action": action,
             "actor": _actor_id(), "now": datetime.utcnow()})
        if surface == "contracts":
            perf_cache.invalidate(f"contracts_board:{company_id}")
        if surface in ("invoices", "customers"):
            perf_cache.invalidate(f"reports_agg:{company_id}")
        if surface == "whatsapp":
            perf_cache.invalidate(f"wa_templates:{company_id}")
    except Exception:
        try:
            from flask import current_app
            current_app.logger.exception("change_log emit failed")
        except Exception:
            pass


def register_change_log_listener():
    with _lock:
        if _state["registered"]:
            return
        import app.models as models
        for name in TRACKED:
            cls = getattr(models, name, None)
            if cls is None:
                continue
            event.listen(cls, "after_insert",
                         lambda m, c, t: _emit(c, t, "created"))
            event.listen(cls, "after_update",
                         lambda m, c, t: _emit(c, t, "updated"))
            event.listen(cls, "after_delete",
                         lambda m, c, t: _emit(c, t, "deleted"))
        _state["registered"] = True


def latest_cursor(company_id):
    from app.models.change_log import CompanyChangeLog
    row = (db.session.query(db.func.max(CompanyChangeLog.id))
           .filter(CompanyChangeLog.company_id == company_id)
           .scalar())
    return int(row or 0)


def prune_change_log(company_id=None):
    """Bounded retention: 7 days AND last 5000 rows per company.
    Throttled by callers; safe to run any time."""
    from app.models.change_log import CompanyChangeLog
    cutoff = datetime.utcnow() - timedelta(days=RETENTION_DAYS)
    q = CompanyChangeLog.query.filter(
        CompanyChangeLog.created_at < cutoff)
    if company_id:
        q = q.filter(CompanyChangeLog.company_id == company_id)
    deleted = q.delete(synchronize_session=False)
    if company_id:
        # Keep only the newest RETENTION_MAX_PER_COMPANY rows.
        boundary = (db.session.query(CompanyChangeLog.id)
                    .filter(CompanyChangeLog.company_id == company_id)
                    .order_by(CompanyChangeLog.id.desc())
                    .offset(RETENTION_MAX_PER_COMPANY).first())
        if boundary:
            deleted += CompanyChangeLog.query.filter(
                CompanyChangeLog.company_id == company_id,
                CompanyChangeLog.id <= boundary[0],
            ).delete(synchronize_session=False)
    db.session.commit()
    return deleted


def superadmin_overview():
    """Cross-company feed state for /admin/change-feed."""
    from app.models import Company
    from app.models.change_log import CompanyChangeLog
    counts = dict(db.session.query(
        CompanyChangeLog.company_id,
        db.func.count(CompanyChangeLog.id),
    ).group_by(CompanyChangeLog.company_id).all())
    latest = dict(db.session.query(
        CompanyChangeLog.company_id,
        db.func.max(CompanyChangeLog.created_at),
    ).group_by(CompanyChangeLog.company_id).all())
    rows = []
    for company in Company.query.order_by(Company.id).all():
        rows.append({
            "company": company,
            "enabled": bool(getattr(
                company, "change_feed_enabled", True)),
            "superadmin_disabled": bool(getattr(
                company, "change_feed_superadmin_disabled", False)),
            "rows": int(counts.get(company.id, 0)),
            "latest_at": latest.get(company.id),
        })
    return rows
