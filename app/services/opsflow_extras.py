from app.services.url_ids import encode_id
"""Helpers for the Cycle 7 gap-close work — notifications, audit, documents,
client feedback gating.
"""
import json
import os
import mimetypes
from pathlib import Path
from datetime import date, datetime, timedelta
from werkzeug.utils import secure_filename
from flask import current_app
from sqlalchemy import event

from app import db
from app.models import (
    Notification, NotificationKind,
    AuditEntry,
    Document, DocumentSourceType, DocumentVisibility,
    ClientFeedback,
    Lead, LeadStatus,
    Project, ProjectStatus, ProjectStatusEvent,
    Task, TaskStatus,
    User, Customer,
)
from app.models.user import user_companies


# MARSOUD-PUSH-COMPLETE-01 (Abdelhamid 2026-12-19) — EVERY
# notification kind pushes now. The old allow-list silently kept
# approvals/support/finance in-app-only while five sources
# bypassed this entry entirely (2026-12-19 audit §0/§7). Control
# moved to where it belongs: user/company/platform preferences
# with per-category switches (services/push_notifications.py) —
# a user who does not want 3am finance alerts mutes "finance",
# the system no longer decides for everyone. Unknown future
# kinds push too (category "system", mutable).
_PUSH_ENABLED_KINDS = frozenset(k.value for k in NotificationKind)


def _kind_key(kind):
    return kind.value if hasattr(kind, "value") else str(kind or "")


# ─── Notifications: THE single entry point ─────────────────────
# Every source (tasks, mentions, digests, broadcasts, contracts,
# approvals, leads, WhatsApp, finance, HR, support, security…)
# MUST come through notify()/emit_notification(). Direct
# Notification(...) inserts elsewhere are a bug: they skip push,
# dedup and the delivery log. audit_push_complete guards this.
_AUTO_DEDUP_WINDOW_SECONDS = 60


def _dedup_lookup(user_id, company_id, dedup_key, window_seconds):
    q = Notification.query.filter_by(
        user_id=user_id, company_id=company_id, dedup_key=dedup_key)
    if window_seconds:
        q = q.filter(Notification.created_at >=
                     datetime.utcnow()
                     - timedelta(seconds=window_seconds))
    return q.order_by(Notification.id.desc()).first()


def emit_notification(user_id, *, company_id, kind, title,
                      body=None, link_url=None, dedupe_key=None,
                      dedupe_window_seconds=None, commit=True,
                      push=True):
    """Write the in-app row and dispatch Push. Returns the row
    (the EXISTING row on a dedup hit — no second bell, no second
    push).

    commit=False keeps the caller's transaction intact (task /
    mention / contract flows that commit later): the row is
    flushed and push dispatch is registered on after_commit, so
    a caller rollback also rolls back the push. commit=True is
    the historic notify() behaviour.
    """
    import hashlib
    kind_key = _kind_key(kind)
    if dedupe_key:
        key = str(dedupe_key)[:200]
        window = dedupe_window_seconds  # None = forever
    else:
        raw = "|".join([str(user_id), str(company_id), kind_key,
                        title or "", body or "", link_url or ""])
        key = "auto:" + hashlib.sha256(
            raw.encode("utf-8")).hexdigest()[:40]
        window = _AUTO_DEDUP_WINDOW_SECONDS
    try:
        existing = _dedup_lookup(user_id, company_id, key, window)
    except Exception:
        existing = None  # pre-migration DB: never block the bell
    if existing is not None:
        return existing
    n = Notification(
        company_id=company_id, user_id=user_id, kind=kind_key,
        title=title, body=body, link_url=link_url, dedup_key=key,
    )
    db.session.add(n)
    db.session.flush()
    if not push:
        if commit:
            db.session.commit()
        return n
    if commit:
        db.session.commit()
        _dispatch_push_safe(n.id)
    else:
        _register_after_commit_push(n.id)
    return n


def _dispatch_push_safe(notification_id):
    try:
        from app.services.push_notifications import dispatch_push
        return dispatch_push(notification_id)
    except Exception:
        import logging as _l
        _l.getLogger("marsoud.push").exception(
            "push dispatch failed notif=%s", notification_id)
        return None


def _register_after_commit_push(notification_id):
    """Queue the dispatch on the session's after_commit. The app
    object is captured now because after_commit can fire outside
    the original request context."""
    try:
        app = current_app._get_current_object()
    except Exception:
        app = None
    pending = db.session.info.setdefault("marsoud_pending_push", [])
    pending.append((notification_id, app))
    _install_after_commit_hook()


_AFTER_COMMIT_HOOK_INSTALLED = False


def _install_after_commit_hook():
    global _AFTER_COMMIT_HOOK_INSTALLED
    if _AFTER_COMMIT_HOOK_INSTALLED:
        return
    _AFTER_COMMIT_HOOK_INSTALLED = True
    from sqlalchemy.orm import Session

    @event.listens_for(Session, "after_commit")
    def _flush_pending_push(session):
        pending = session.info.pop("marsoud_pending_push", [])
        for notification_id, app in pending:
            try:
                if app is not None:
                    with app.app_context():
                        _dispatch_push_safe(notification_id)
                else:
                    _dispatch_push_safe(notification_id)
            except Exception:
                import logging as _l
                _l.getLogger("marsoud.push").exception(
                    "after-commit push failed notif=%s",
                    notification_id)

    @event.listens_for(Session, "after_soft_rollback")
    def _drop_pending_push(session, previous_transaction):
        session.info.pop("marsoud_pending_push", None)


def notify(user_id, *, company_id, kind, title, body=None,
           link_url=None, dedupe_key=None,
           dedupe_window_seconds=None):
    """Historic central entry — commits, then pushes via the
    background queue (sync fallback). See emit_notification."""
    return emit_notification(
        user_id, company_id=company_id, kind=kind, title=title,
        body=body, link_url=link_url, dedupe_key=dedupe_key,
        dedupe_window_seconds=dedupe_window_seconds, commit=True)


def notify_users(user_ids, **kwargs):
    out = []
    for uid in sorted({u for u in user_ids if u}):
        out.append(notify(uid, **kwargs))
    return out


def notify_roles(company_id, roles, **kwargs):
    """Notify every member of a company holding one of `roles`
    (finance/HR/manager alerts). Dedup is per recipient via the
    caller's dedupe_key template containing {uid} if present."""
    rows = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == company_id,
            user_companies.c.role.in_(tuple(roles)))).fetchall()
    out = []
    for uid in sorted({r.user_id for r in rows}):
        kw = dict(kwargs)
        if kw.get("dedupe_key"):
            kw["dedupe_key"] = kw["dedupe_key"].replace(
                "{uid}", str(uid))
        out.append(notify(uid, company_id=company_id, **kw))
    return out


def mark_notification_read(notif):
    if notif.read_at is None:
        notif.read_at = datetime.utcnow()
        db.session.commit()
    return notif


def unread_count_for(user_id, company_id=None):
    """Unread bell count for the given user. MARSOUD-NOTIF-TENANT-FIX
    (Abdelhamid 2026-07-15) — accepts an optional company_id so the
    bell in the header only counts notifications for the ACTIVE
    tenant. Callers should always pass it; the None-default is kept
    for backwards compatibility with any place that hasn't been
    updated yet."""
    q = Notification.query.filter_by(user_id=user_id, read_at=None)
    if company_id is not None:
        q = q.filter_by(company_id=company_id)
    return q.count()


# ─── Audit Trail (generic) ──────────────────────────────────────────────
TRACKED_FIELDS = {
    "Lead": ["client_name", "email", "phone", "service_needed", "source",
             "assigned_to_id", "status", "next_meeting", "lost_reason"],
    "Project": ["name", "type", "customer_id", "manager_id", "start_date",
                "end_date", "status", "progress_pct"],
    "Task": ["title", "description", "project_id", "milestone_id",
             "assigned_to_id", "priority", "status", "deadline"],
}


def _record_audit(obj, action, connection, changes=None):
    """Persist an AuditEntry row via the connection the flush is
    running on.

    MARSOUD-OPSFLOW-AUDIT-FLUSH-01 (2026-10-08) — this used to call
    `db.session.add(entry)`, which SQLAlchemy explicitly forbids
    inside `after_insert` / `after_update` / `after_delete` listeners
    because they fire DURING a flush.  The warning
    `SAWarning: Usage of the 'Session.add()' operation is not
    currently supported within the execution stage of the flush
    process` kept firing in prod logs (2026-10-08 13:27 + 13:35),
    and SQLAlchemy promises to turn it into an error in a future
    release.  Risk today: the queued entry could be lost or
    duplicated depending on where the flush is in its own loop.

    Fix: `connection.execute(AuditEntry.__table__.insert().values(...))`
    rides the same transaction without going through the Session,
    which is what SQLAlchemy actually documents as the safe
    mid-flush insert pattern.
    """
    entity_type = type(obj).__name__
    company_id = getattr(obj, "company_id", None)
    if company_id is None:
        return
    # Prefer flask-login current_user; fallback to None for system-driven changes
    actor_id = None
    try:
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            actor_id = current_user.id
    except Exception:
        pass
    connection.execute(
        AuditEntry.__table__.insert().values(
            company_id=company_id,
            entity_type=entity_type,
            entity_id=getattr(obj, "id", 0) or 0,
            action=action,
            changed_by_id=actor_id,
            changes_json=(json.dumps(changes, default=str,
                                       ensure_ascii=False)
                           if changes else None),
        )
    )


_AUDIT_LISTENERS_REGISTERED = False


def init_audit_listeners(app=None):
    """Wire SQLAlchemy event listeners that emit AuditEntry rows on insert /
    update / delete of the tracked CRM models.

    Guarded so re-calling create_app() doesn't stack duplicate listeners
    (which would multiply the AuditEntry rows by N).
    """
    global _AUDIT_LISTENERS_REGISTERED
    if _AUDIT_LISTENERS_REGISTERED:
        return
    from sqlalchemy import inspect as sa_inspect

    def _diff(target):
        """Build a {field: [old, new]} dict for the tracked fields that changed."""
        entity = type(target).__name__
        fields = TRACKED_FIELDS.get(entity, [])
        if not fields:
            return None
        state = sa_inspect(target)
        out = {}
        for f in fields:
            attr = state.attrs.get(f)
            if not attr:
                continue
            hist = attr.history
            if hist.has_changes() and hist.added and hist.deleted:
                # Coerce Enum / Date / datetime to printable
                old = hist.deleted[0]
                new = hist.added[0]
                out[f] = [str(old) if old is not None else None,
                          str(new) if new is not None else None]
        return out or None

    def _after_insert(mapper, connection, target):
        if type(target).__name__ in TRACKED_FIELDS:
            _record_audit(target, "CREATE", connection)

    def _after_update(mapper, connection, target):
        if type(target).__name__ in TRACKED_FIELDS:
            changes = _diff(target)
            if changes:
                _record_audit(target, "UPDATE", connection, changes)

    def _after_delete(mapper, connection, target):
        if type(target).__name__ in TRACKED_FIELDS:
            _record_audit(target, "DELETE", connection)

    for cls in (Lead, Project, Task):
        event.listen(cls, "after_insert", _after_insert, propagate=True)
        event.listen(cls, "after_update", _after_update, propagate=True)
        event.listen(cls, "after_delete", _after_delete, propagate=True)

    _AUDIT_LISTENERS_REGISTERED = True


# ─── Documents ──────────────────────────────────────────────────────────
# MARSOUD — supported attachment extensions. Includes iPhone-default
# HEIC/HEIF and modern image formats.
# MARSOUD-TASK-MD-ATTACH-01 (2026-09-02) — added `md` + text cousins
# (txt/csv/json) after the user asked to attach markdown ticket
# specs to tasks. All four are plain-text formats with no exec
# surface, so widening the whitelist here is safe.
ALLOWED_EXTS = {"pdf", "png", "jpg", "jpeg", "gif", "webp", "heic", "heif",
                "doc", "docx", "xls", "xlsx", "zip",
                "md", "txt", "csv", "json"}
MAX_BYTES = 50 * 1024 * 1024   # 50 MB per spec NFR-11


class DocumentError(Exception):
    pass


def _extract_ext(original_filename: str) -> str:
    """MARSOUD bug-fix — extract the file extension from the *original*
    filename BEFORE running it through `secure_filename()`. Werkzeug's
    secure_filename strips non-ASCII characters (Arabic, emoji, etc.),
    which turns `"صورة.png"` into just `"png"` — the parser then thinks
    there's no extension and rejects the upload as "unsupported format".
    Splitting on the raw filename first dodges that completely."""
    if not original_filename or "." not in original_filename:
        return ""
    return original_filename.rsplit(".", 1)[-1].lower().strip()


def save_document(*, company_id, source_type, source_id, file_storage,
                  visibility="INTERNAL", uploaded_by_id=None, name=None):
    if not file_storage or not file_storage.filename:
        raise DocumentError("لم يُرفع أي ملف")
    # Read the extension from the ORIGINAL filename (before
    # secure_filename mangles non-ASCII characters away).
    original_filename = file_storage.filename
    ext = _extract_ext(original_filename)
    if ext not in ALLOWED_EXTS:
        raise DocumentError(
            "صيغة غير مدعومة. المسموح: "
            "PDF / صور (PNG, JPG, GIF, WEBP, HEIC) / Word / Excel / ZIP / "
            "نصوص (Markdown, TXT, CSV, JSON)"
        )
    safe_filename = secure_filename(original_filename)
    # secure_filename may strip everything when the name was all-Arabic
    # (e.g. "صورة.png" → "png" or even ""). Re-synthesise so the on-disk
    # name is always identifiable.
    if not safe_filename or safe_filename == ext:
        safe_filename = f"file.{ext}"
    elif "." not in safe_filename:
        safe_filename = f"{safe_filename}.{ext}"

    file_storage.stream.seek(0, os.SEEK_END)
    size = file_storage.stream.tell()
    file_storage.stream.seek(0)
    if size > MAX_BYTES:
        raise DocumentError("الملف يتجاوز 50 ميجا — اضغطه أو قسّمه")

    src = source_type.value if hasattr(source_type, "value") else source_type
    # MARSOUD-CUSTODY-ATTACH-01 + MARSOUD-CUSTODY-REQUEST-APPROVE-01
    # (2026-08-10) — custody source types whitelisted for document
    # attachment. CASH_CUSTODY_SETTLEMENT + ITEM_CUSTODY were in the
    # enum + _can_attach_to since the custody cycle but this whitelist
    # was never widened. CASH_CUSTODY_REQUEST added for the transfer-
    # receipt attach at approval time (accountant overriding amount +
    # attaching transfer receipt on approval).
    if src not in ("LEAD", "PROJECT", "TASK",
                    "CASH_CUSTODY_SETTLEMENT", "ITEM_CUSTODY",
                    "CASH_CUSTODY_REQUEST",
                    # MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) —
                    # mobile users can attach a photo/PDF to a lead
                    # activity when logging a QUOTE_SENT, VISIT, etc.
                    "LEAD_ACTIVITY"):
        raise DocumentError("نوع غير صالح")

    doc_dir = Path(current_app.root_path) / "static" / "docs" / str(company_id) / src.lower()
    doc_dir.mkdir(parents=True, exist_ok=True)
    # Unique filename — entity id + timestamp
    ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    safe_name = f"{source_id}_{ts}_{safe_filename}"
    disk = doc_dir / safe_name
    file_storage.save(str(disk))

    rel_url = f"/static/docs/{company_id}/{src.lower()}/{safe_name}"
    doc = Document(
        company_id=company_id,
        source_type=src,
        source_id=source_id,
        # Display name preserves the ORIGINAL (Arabic-friendly) filename
        # so the task detail page shows what the uploader actually saw.
        name=name or original_filename,
        file_path=rel_url,
        mimetype=(mimetypes.guess_type(safe_filename)[0]
                  or file_storage.mimetype),
        size_bytes=size,
        visibility=visibility.value if hasattr(visibility, "value") else visibility,
        uploaded_by_id=uploaded_by_id,
    )
    db.session.add(doc)
    db.session.commit()
    return doc


def documents_for(source_type, source_id, *, only_client_visible=False):
    src = source_type.value if hasattr(source_type, "value") else source_type
    q = Document.query.filter_by(source_type=src, source_id=source_id)
    if only_client_visible:
        q = q.filter_by(visibility="CLIENT")
    return q.order_by(Document.created_at.desc()).all()


def delete_document(doc):
    """Remove DB row + disk file."""
    p = Path(current_app.root_path) / doc.file_path.lstrip("/")
    if p.exists():
        try:
            p.unlink()
        except OSError:
            pass
    db.session.delete(doc)
    db.session.commit()


# ─── ClientFeedback workflow ────────────────────────────────────────────
class FeedbackError(Exception):
    pass


def submit_client_feedback(project, *, customer_id, rating, comment=None,
                            submitted_by_user_id=None):
    if not (1 <= int(rating) <= 5):
        raise FeedbackError("التقييم يجب أن يكون من 1 إلى 5")
    fb = ClientFeedback(
        project_id=project.id, customer_id=customer_id,
        submitted_by_user_id=submitted_by_user_id,
        rating=int(rating),
        comment=(comment or "").strip() or None,
        approved=int(rating) >= 4,  # 4-5 = approved by default; admin can flip
    )
    db.session.add(fb)
    db.session.commit()

    # Notify the project manager
    if project.manager_id:
        notify(
            project.manager_id, company_id=project.company_id,
            kind=NotificationKind.PROJECT_FEEDBACK_SUBMITTED,
            title=f"ملاحظات جديدة على مشروع: {project.name}",
            body=f"التقييم: {rating}/5",
            link_url=f"/projects/{encode_id(project.id)}",
        )
    return fb


def project_has_approved_feedback(project):
    return any(fb.approved for fb in (project.feedback or []))


# ─── Project auto-delivery → Client Feedback request ────────────────────
def auto_request_feedback_on_delivery(project):
    """Called after project transitions to DELIVERED — auto-moves the project
    to CLIENT_FEEDBACK and notifies the client portal user(s)."""
    if project.status != ProjectStatus.DELIVERED:
        return
    # Move state forward + record event
    old = project.status
    project.status = ProjectStatus.CLIENT_FEEDBACK
    db.session.add(ProjectStatusEvent(
        project_id=project.id, from_status=old,
        to_status=ProjectStatus.CLIENT_FEEDBACK,
        changed_by_id=None, note="تلقائي: طلب ملاحظات العميل بعد التسليم",
    ))
    db.session.commit()
    # MARSOUD-PUSH-COMPLETE-01 — PROJECT_DELIVERED had a kind and
    # a push slot but no source; the manager hears about delivery.
    if project.manager_id:
        notify(
            project.manager_id, company_id=project.company_id,
            kind=NotificationKind.PROJECT_DELIVERED,
            title=f"تم تسليم مشروع: {project.name}",
            body="المشروع انتقل لمرحلة ملاحظات العميل.",
            link_url=f"/projects/{encode_id(project.id)}",
            dedupe_key=f"project-delivered:{project.id}:"
                       f"{project.manager_id}",
            dedupe_window_seconds=86400,
        )
    # Notify any client user linked to this customer
    client_users = User.query.filter_by(
        linked_customer_id=project.customer_id, is_active=True,
    ).all()
    for u in client_users:
        notify(
            u.id, company_id=project.company_id,
            kind=NotificationKind.PROJECT_FEEDBACK_REQUESTED,
            title=f"مطلوب: ملاحظاتك على مشروع {project.name}",
            body="الرجاء فتح بوابة العميل لإرسال ملاحظاتك.",
            link_url=f"/portal/projects/{project.id}",
        )


# ─── Deadline reminders (called from /cron/tick) ────────────────────────
def remind_task_deadlines_24h():
    """MARSOUD-TASKS-P41 - task deadline reminders.

    * soon:    deadline is today or tomorrow (company-local) -> one reminder
    * overdue: deadline passed within the last 3 days        -> one reminder
    Both go to EVERY assignee (task_assignees), plus the legacy
    assigned_to_id if it is not already among them. One notification per
    (user, task, kind-of-reminder), never repeated. DONE / REVIEW / BLOCKED
    and archived tasks are skipped.

    MARSOUD-TZ-01 - 'today' is per-company; the query is widened by a few
    days and filtered in Python per company."""
    from app.services.time import today_in_company_tz
    from datetime import date as _d
    today_utc = _d.today()
    lo = today_utc - timedelta(days=4)
    horizon = today_utc + timedelta(days=2)
    raw_candidates = Task.query.filter(
        Task.deadline.isnot(None),
        Task.deadline >= lo, Task.deadline <= horizon,
        Task.archived_at.is_(None),
        Task.status.notin_([TaskStatus.DONE, TaskStatus.REVIEW,
                            TaskStatus.BLOCKED]),
    ).all()
    company_today = {}
    soon, late = [], []
    for t in raw_candidates:
        if t.company_id not in company_today:
            from app.models import Company as _C
            _c = _C.query.get(t.company_id)
            company_today[t.company_id] = (
                today_in_company_tz(_c) if _c else today_utc
            )
        today = company_today[t.company_id]
        if today <= t.deadline <= today + timedelta(days=1):
            soon.append(t)
        elif today - timedelta(days=3) <= t.deadline < today:
            late.append(t)

    def _recipients(t):
        ids = []
        try:
            ids = [u.id for u in (t.all_assignees or []) if u is not None]
        except Exception:
            ids = []
        if t.assigned_to_id and t.assigned_to_id not in ids:
            ids.append(t.assigned_to_id)
        return ids

    def _already(uid, t, word):
        return Notification.query.filter(
            Notification.user_id == uid,
            Notification.kind == NotificationKind.TASK_DEADLINE_24H.value,
            Notification.body.like(f"%task#{t.id} {word}%"),
        ).count()

    sent = 0
    sent_late = 0
    for t in soon:
        for uid in _recipients(t):
            if _already(uid, t, "تنتهي"):
                continue
            notify(
                uid, company_id=t.company_id,
                kind=NotificationKind.TASK_DEADLINE_24H,
                title=f"⏰ Deadline قريب: {t.title}",
                body=f"المهمة task#{t.id} تنتهي يوم {t.deadline.isoformat()}.",
                link_url=f"/tasks/{encode_id(t.id)}",
            )
            sent += 1
    for t in late:
        for uid in _recipients(t):
            if _already(uid, t, "متأخرة"):
                continue
            notify(
                uid, company_id=t.company_id,
                kind=NotificationKind.TASK_DEADLINE_24H,
                title=f"مهمة متأخرة: {t.title}",
                body=f"المهمة task#{t.id} متأخرة، موعدها كان {t.deadline.isoformat()}.",
                link_url=f"/tasks/{encode_id(t.id)}",
            )
            sent_late += 1
    return {"checked": len(soon) + len(late), "reminders_sent": sent,
            "overdue_reminders_sent": sent_late}
