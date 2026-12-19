"""MARSOUD-PUSH-COMPLETE-01 (Abdelhamid 2026-12-19) — the push
dispatch layer between the central notification entry and FCM.

Flow: opsflow_extras.notify()/emit_notification() writes the
in-app row first (the load-bearing record), then calls
dispatch_push(notification_id) here. Dispatch decides — platform
kill switch, company switch, user preferences — and either
enqueues onto the p148 DB background queue (default; the request
thread never waits on FCM) or, when the queue is off for the
company / enqueue fails, delivers synchronously. Either way a
PushDeliveryLog row records the outcome; nothing is silent.
"""
import logging
from datetime import datetime, timedelta

from app import db

logger = logging.getLogger("marsoud.push")

PLATFORM_SWITCH_KEY = "push_notifications_enabled"
STALE_TOKEN_DAYS = 180       # active but unseen → deactivate
DEAD_TOKEN_RETENTION_DAYS = 90  # inactive → delete


# ─── switches & preferences ────────────────────────────────────
def platform_enabled():
    try:
        from app.models import PlatformSetting
        row = PlatformSetting.query.filter_by(
            key=PLATFORM_SWITCH_KEY).first()
        return row is None or (row.value or "1") != "0"
    except Exception:
        return True


def set_platform_enabled(enabled, actor_id=None):
    from app.models import PlatformSetting
    row = PlatformSetting.query.filter_by(
        key=PLATFORM_SWITCH_KEY).first()
    if row is None:
        row = PlatformSetting(key=PLATFORM_SWITCH_KEY)
        db.session.add(row)
    row.value = "1" if enabled else "0"
    db.session.commit()
    return bool(enabled)


def _pref_row(user_id, company_id):
    from app.models import PushPreference
    return PushPreference.query.filter_by(
        user_id=user_id, company_id=company_id).first()


def get_or_create_pref(user_id, company_id):
    from app.models import PushPreference
    row = _pref_row(user_id, company_id)
    if row is None:
        row = PushPreference(user_id=user_id, company_id=company_id,
                             enabled=True)
        db.session.add(row)
        db.session.flush()
    return row


def preferences_payload(user_id, company_id):
    """What the mobile settings screen renders."""
    from app.models import PUSH_CATEGORIES
    user_row = _pref_row(user_id, company_id)
    company_row = _pref_row(None, company_id)
    return {
        "enabled": True if user_row is None else bool(user_row.enabled),
        "categories": (user_row.categories if user_row else
                       {k: True for k in PUSH_CATEGORIES}),
        "category_labels": PUSH_CATEGORIES,
        "company_enabled": (True if company_row is None
                            else bool(company_row.enabled)),
        "platform_enabled": platform_enabled(),
    }


def push_allowed(user_id, company_id, kind):
    """(allowed, reason_ar) — platform, then company, then user
    master + category. Defaults are ON everywhere; only an
    explicit OFF blocks."""
    from app.models import category_for_kind
    if not platform_enabled():
        return False, "إشعارات Push موقوفة من إدارة المنصة"
    company_row = _pref_row(None, company_id)
    if company_row is not None and not company_row.enabled:
        return False, "إشعارات Push موقوفة لإعدادات الشركة"
    user_row = _pref_row(user_id, company_id)
    if user_row is not None:
        if not user_row.enabled:
            return False, "المستخدم أوقف إشعارات Push"
        category = category_for_kind(kind)
        if not user_row.categories.get(category, True):
            return False, f"المستخدم أوقف نوع «{category}»"
    return True, None


# ─── delivery log ──────────────────────────────────────────────
def _log(notification, status, reason=None, **counts):
    from app.models import PushDeliveryLog, category_for_kind
    row = (PushDeliveryLog.query
           .filter_by(notification_id=notification.id)
           .order_by(PushDeliveryLog.id.desc()).first())
    if row is None:
        row = PushDeliveryLog(
            notification_id=notification.id,
            user_id=notification.user_id,
            company_id=notification.company_id,
            kind=str(notification.kind or ""),
            category=category_for_kind(notification.kind),
        )
        db.session.add(row)
    row.status = status
    row.reason = (reason or None) and str(reason)[:300]
    for k, v in counts.items():
        setattr(row, k, v)
    row.updated_at = datetime.utcnow()
    db.session.commit()
    return row


# ─── dispatch / deliver ────────────────────────────────────────
def dispatch_push(notification_id):
    """Called right after the notification row commits. Returns a
    small dict for tests/logs; never raises."""
    from app.models import Notification
    try:
        n = db.session.get(Notification, notification_id)
        if n is None:
            return {"status": "missing"}
        allowed, reason = push_allowed(n.user_id, n.company_id, n.kind)
        if not allowed:
            _log(n, "skipped_disabled", reason)
            return {"status": "skipped_disabled", "reason": reason}
        from app.services.job_queue import (
            enqueue, queue_enabled_for_company)
        if queue_enabled_for_company(n.company_id):
            job_id = enqueue(
                "push_notification",
                {"notification_id": n.id},
                company_id=n.company_id,
                title_ar=f"إشعار Push: {n.title}"[:200],
                dedupe_key=f"push-notif-{n.id}",
                max_attempts=3,
            )
            if job_id is not None:
                _log(n, "queued")
                return {"status": "queued", "job_id": job_id}
            # enqueue failed → synchronous fallback, never a drop.
        return deliver_push(n)
    except Exception:
        logger.exception("dispatch_push failed notif=%s",
                         notification_id)
        try:
            db.session.rollback()
        except Exception:
            pass
        return {"status": "error"}


def deliver_push(notification, *, raise_on_transient=False):
    """Actually send via FCM and record the outcome. The queue
    handler passes raise_on_transient so a total transient
    failure retries with backoff instead of dying silently."""
    from app.services.fcm import push_to_user_detailed
    allowed, reason = push_allowed(
        notification.user_id, notification.company_id,
        notification.kind)
    if not allowed:
        _log(notification, "skipped_disabled", reason)
        return {"status": "skipped_disabled", "reason": reason}
    result = push_to_user_detailed(
        notification.user_id,
        title=notification.title, body=notification.body,
        link_url=notification.link_url,
        kind=str(notification.kind or ""),
        data_extras={"notification_id": notification.id,
                     "company_id": notification.company_id},
    )
    counts = {"devices_total": result["total"],
              "devices_sent": result["sent"],
              "devices_failed": result["failed"]}
    log = _log(notification, "queued", **counts)
    log.attempts = (log.attempts or 0) + 1
    if not result["configured"]:
        log.status = "skipped_not_configured"
        log.reason = (result["reason"] or "")[:300]
        db.session.commit()
        return {"status": "skipped_not_configured",
                "reason": result["reason"]}
    if result["total"] == 0:
        log.status = "skipped_no_token"
        log.reason = "لا جهاز مسجل لهذا المستخدم بعد"
        db.session.commit()
        return {"status": "skipped_no_token"}
    if result["sent"] and not result["failed"]:
        log.status = "sent"
        log.reason = None
    elif result["sent"]:
        log.status = "partial"
        log.reason = "; ".join(result["errors"])[:300]
    else:
        log.status = "failed"
        log.reason = "; ".join(result["errors"])[:300]
    db.session.commit()
    if raise_on_transient and log.status == "failed":
        raise RuntimeError(
            f"فشل إرسال Push لكل الأجهزة: {log.reason}")
    return {"status": log.status, **counts}


# ─── token hygiene ─────────────────────────────────────────────
def cleanup_stale_tokens(now=None):
    """Cron + superadmin button: deactivate tokens unseen for
    STALE_TOKEN_DAYS, delete long-dead rows, and enforce the
    shared-device invariant (one token active for one user)."""
    from app.models import PushToken
    now = now or datetime.utcnow()
    stale_cutoff = now - timedelta(days=STALE_TOKEN_DAYS)
    deactivated = (PushToken.query
                   .filter(PushToken.is_active.is_(True),
                           PushToken.last_used_at < stale_cutoff)
                   .update({PushToken.is_active: False},
                           synchronize_session=False))
    dead_cutoff = now - timedelta(days=DEAD_TOKEN_RETENTION_DAYS)
    deleted = (PushToken.query
               .filter(PushToken.is_active.is_(False),
                       PushToken.last_used_at < dead_cutoff)
               .delete(synchronize_session=False))
    # Shared device: if the same token is somehow active for
    # several users (pre-fix rows), keep only the most recent.
    shared_fixed = 0
    rows = (PushToken.query.filter_by(is_active=True)
            .order_by(PushToken.last_used_at.desc()).all())
    seen = set()
    for r in rows:
        if r.token in seen:
            r.is_active = False
            shared_fixed += 1
        else:
            seen.add(r.token)
    db.session.commit()
    return {"deactivated_stale": int(deactivated or 0),
            "deleted_dead": int(deleted or 0),
            "shared_device_fixed": shared_fixed}


# ─── superadmin overview ───────────────────────────────────────
def superadmin_overview(days=7):
    from sqlalchemy import func
    from app.models import (Company, PushToken, PushDeliveryLog,
                            PushPreference)
    from app.services.fcm import config_status
    since = datetime.utcnow() - timedelta(days=days)
    by_status = dict(
        db.session.query(PushDeliveryLog.status,
                         func.count(PushDeliveryLog.id))
        .filter(PushDeliveryLog.created_at >= since)
        .group_by(PushDeliveryLog.status).all())
    by_platform = dict(
        db.session.query(PushToken.platform,
                         func.count(PushToken.id))
        .filter(PushToken.is_active.is_(True))
        .group_by(PushToken.platform).all())
    users_with_tokens = (db.session.query(
        func.count(func.distinct(PushToken.user_id)))
        .filter(PushToken.is_active.is_(True)).scalar() or 0)
    company_rows = []
    delivery_by_company = {}
    for cid, status, n in (
            db.session.query(PushDeliveryLog.company_id,
                             PushDeliveryLog.status,
                             func.count(PushDeliveryLog.id))
            .filter(PushDeliveryLog.created_at >= since)
            .group_by(PushDeliveryLog.company_id,
                      PushDeliveryLog.status).all()):
        delivery_by_company.setdefault(cid, {})[status] = n
    company_prefs = {r.company_id: r for r in PushPreference.query
                     .filter(PushPreference.user_id.is_(None)).all()}
    for company in Company.query.order_by(Company.id).all():
        pref = company_prefs.get(company.id)
        counts = delivery_by_company.get(company.id, {})
        company_rows.append({
            "company": company,
            "enabled": True if pref is None else bool(pref.enabled),
            "sent": counts.get("sent", 0) + counts.get("partial", 0),
            "failed": counts.get("failed", 0),
            "skipped": sum(v for k, v in counts.items()
                           if k.startswith("skipped")),
            "queued": counts.get("queued", 0),
        })
    recent = (PushDeliveryLog.query
              .order_by(PushDeliveryLog.id.desc()).limit(50).all())
    return {
        "config": config_status(),
        "platform_enabled": platform_enabled(),
        "by_status": by_status,
        "by_platform": by_platform,
        "active_tokens": sum(by_platform.values()),
        "users_with_tokens": users_with_tokens,
        "companies": company_rows,
        "recent": recent,
        "days": days,
    }
