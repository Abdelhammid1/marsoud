"""MARSOUD-MOBILE-TKT-05 (2026-08-18) — Firebase Cloud Messaging
sender. Completed by MARSOUD-PUSH-COMPLETE-01 (Abdelhamid
2026-12-19).

One call site family: `push_to_user()` /
`push_to_user_detailed()`, reached only through the central
notification entry (`opsflow_extras.notify` → queue/sync dispatch
in `services/push_notifications.py`).

Design invariants:

  1. **Never raises, never silently dead.** Missing Firebase
     config no longer disappears into one INFO line:
     `config_status()` reports exactly why push is off (no
     service-account, invalid JSON, SDK missing, init error) for
     the superadmin page and the delivery log, and every dispatch
     is recorded. The in-app notification row is always written
     first; push is best-effort on top of it.
  2. **Heads-up + sound on Android background/terminated.** The
     payload names the app's high-importance channel
     (`marsoud_default`, created by the app with sound+vibration),
     the monochrome Marsoud notification icon and brand colour —
     without `channel_id` FCM fell back to its default channel
     and heads-up was not guaranteed (2026-12-19 audit §4).
  3. **iOS badge is real.** APNs payload carries the recipient's
     unread count, sound, thread grouping and priority 10.
  4. **Token pruning without false kills.** Only UNREGISTERED /
     SENDER_ID_MISMATCH deactivate a token. INVALID_ARGUMENT can
     mean a malformed payload, so it is logged, never fatal to
     the token (audit §2).

Config precedence (first match wins):
  · env var `FIREBASE_SERVICE_ACCOUNT_JSON` — inline JSON.
  · env var `FIREBASE_SERVICE_ACCOUNT_PATH` — filesystem path.
  · default path `<instance>/firebase-service-account.json`.
The service-account must come from the SAME Firebase project as
the app's google-services.json / GoogleService-Info.plist, or
every send fails SENDER_ID_MISMATCH and tokens get pruned.
"""
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from flask import current_app

from app import db


_logger = logging.getLogger("marsoud.fcm")
_INIT_STATE = {"ready": False, "app": None, "attempted": False,
               "last_attempt": 0.0, "reason": None, "project_id": None,
               "source": None}
_RETRY_AFTER_SECONDS = 300

# Must match the channel the Flutter app creates
# (mobile/lib/data/push_service.dart) and the manifest meta-data
# default_notification_channel_id.
ANDROID_CHANNEL_ID = "marsoud_default"
ANDROID_NOTIFICATION_ICON = "ic_stat_marsoud"
ANDROID_NOTIFICATION_COLOR = "#159B54"  # Marsoud brand green
PUSH_TTL = timedelta(days=1)


def _resolve_credentials():
    """Return (credentials, project_id, source, error_reason).
    Exactly one of credentials / error_reason is set."""
    inline = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
    if inline:
        try:
            data = json.loads(inline)
        except (TypeError, ValueError):
            return None, None, None, (
                "FIREBASE_SERVICE_ACCOUNT_JSON موجود لكنه ليس JSON "
                "صالحًا — راجع قيمة المتغير على السيرفر")
        from firebase_admin import credentials as _c
        return (_c.Certificate(data), data.get("project_id"),
                "FIREBASE_SERVICE_ACCOUNT_JSON", None)

    path_env = os.environ.get("FIREBASE_SERVICE_ACCOUNT_PATH")
    candidate_paths = []
    if path_env:
        candidate_paths.append(Path(path_env))
    try:
        candidate_paths.append(
            Path(current_app.instance_path)
            / "firebase-service-account.json")
    except RuntimeError:
        pass

    for p in candidate_paths:
        if p and p.is_file():
            try:
                with p.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
                from firebase_admin import credentials as _c
                return (_c.Certificate(str(p)), data.get("project_id"),
                        str(p), None)
            except Exception as e:
                _logger.exception(
                    "failed reading firebase creds from %s", p)
                return None, None, str(p), (
                    f"ملف service-account موجود في {p} لكن قراءته "
                    f"فشلت ({type(e).__name__}) — تأكد أنه JSON "
                    "صالح من نفس مشروع Firebase")
    looked = " أو ".join(str(p) for p in candidate_paths) or "—"
    return None, None, None, (
        "لا يوجد ملف Firebase service-account على السيرفر "
        f"(بحثنا في: {looked}) — ضع الملف من Firebase Console "
        "لنفس مشروع التطبيق أو عيّن "
        "FIREBASE_SERVICE_ACCOUNT_PATH ثم أعد التشغيل")


def _ensure_initialized(force=False):
    """Lazy-init. Retries a failed init after 5 minutes so an
    admin can drop the config file on a running server."""
    if _INIT_STATE["ready"]:
        return True
    now = time.monotonic()
    if (not force and _INIT_STATE.get("attempted")
            and now - _INIT_STATE.get("last_attempt", 0)
            < _RETRY_AFTER_SECONDS):
        return False
    _INIT_STATE["attempted"] = True
    _INIT_STATE["last_attempt"] = now
    try:
        import firebase_admin
    except ImportError:
        _INIT_STATE["reason"] = (
            "حزمة firebase-admin غير مثبّتة على السيرفر")
        if not _INIT_STATE.get("logged_missing"):
            _logger.warning("firebase-admin not installed — "
                            "push disabled")
            _INIT_STATE["logged_missing"] = True
        return False

    creds, project_id, source, error = _resolve_credentials()
    if creds is None:
        _INIT_STATE["reason"] = error
        _INIT_STATE["source"] = source
        if not _INIT_STATE.get("logged_no_creds"):
            _logger.warning("Push disabled: %s", error)
            _INIT_STATE["logged_no_creds"] = True
        return False

    try:
        try:
            app = firebase_admin.get_app("marsoud")
        except ValueError:
            init_options = ({"projectId": project_id}
                            if project_id else {})
            app = firebase_admin.initialize_app(
                creds, init_options, name="marsoud")
        _INIT_STATE.update({"ready": True, "app": app,
                            "reason": None,
                            "project_id": project_id,
                            "source": source})
        _logger.info("Firebase Admin ready (project=%s)", project_id)
        return True
    except Exception as e:
        _INIT_STATE["reason"] = (
            f"تهيئة Firebase فشلت ({type(e).__name__}: {e})")
        _logger.exception("Firebase Admin init failed")
        return False


def config_status():
    """Diagnostics for superadmin / delivery log. No secrets:
    project id and config source only, never key material."""
    ready = _ensure_initialized()
    return {
        "configured": bool(ready),
        "project_id": _INIT_STATE.get("project_id"),
        "source": _INIT_STATE.get("source"),
        "reason": None if ready else (
            _INIT_STATE.get("reason")
            or "Firebase غير مهيأ على السيرفر"),
        "channel_id": ANDROID_CHANNEL_ID,
    }


def is_configured():
    return _ensure_initialized()


def _active_tokens_for(user_id):
    from app.models import PushToken
    return PushToken.query.filter_by(
        user_id=user_id, is_active=True).all()


def _mark_token_dead(token_str):
    """FCM says this registration is gone — deactivate every row
    carrying it (shared-device rows included)."""
    from app.models import PushToken
    rows = PushToken.query.filter_by(token=token_str).all()
    for r in rows:
        r.is_active = False
    if rows:
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
    return len(rows)


def _truncate(text, limit):
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _unread_badge(user_id):
    try:
        from app.models import Notification
        return Notification.query.filter_by(
            user_id=user_id, read_at=None).count()
    except Exception:
        return None


def build_message(messaging, token, *, title, body, kind,
                  payload_data, badge=None):
    """One FCM message with the full Android/iOS presentation.
    Split out so audits can assert channel/icon/colour/badge
    without any network send."""
    # Collapse/tag per kind+link: a burst about the same entity
    # replaces itself in the tray instead of stacking forever.
    collapse_src = f"{kind or ''}|{payload_data.get('mobile_link_url') or payload_data.get('link_url') or ''}"
    collapse_key = hashlib.sha256(
        collapse_src.encode("utf-8")).hexdigest()[:32]
    return messaging.Message(
        token=token,
        notification=messaging.Notification(
            title=_truncate(title, 120) or "مرصود",
            body=_truncate(body, 500),
        ),
        data=payload_data,
        android=messaging.AndroidConfig(
            priority="high",
            ttl=PUSH_TTL,
            collapse_key=collapse_key,
            notification=messaging.AndroidNotification(
                channel_id=ANDROID_CHANNEL_ID,
                icon=ANDROID_NOTIFICATION_ICON,
                color=ANDROID_NOTIFICATION_COLOR,
                sound="default",
                tag=collapse_key,
                priority="high",
                visibility="public",
                default_vibrate_timings=True,
                default_sound=True,
            ),
        ),
        apns=messaging.APNSConfig(
            headers={"apns-priority": "10",
                     "apns-push-type": "alert",
                     "apns-collapse-id": collapse_key},
            payload=messaging.APNSPayload(
                aps=messaging.Aps(
                    sound="default",
                    badge=badge,
                    content_available=True,
                    thread_id=str(kind or "marsoud")[:64],
                ),
            ),
        ),
    )


def push_to_user_detailed(user_id, *, title, body=None,
                          link_url=None, kind=None,
                          data_extras=None):
    """Send to every active device; return a result dict:
    {configured, reason, total, sent, failed, dead, errors[]}.
    Never raises."""
    result = {"configured": False, "reason": None, "total": 0,
              "sent": 0, "failed": 0, "dead": 0, "errors": []}
    status = config_status()
    result["configured"] = status["configured"]
    result["reason"] = status["reason"]
    tokens = _active_tokens_for(user_id)
    result["total"] = len(tokens)
    if not status["configured"] or not tokens:
        return result
    try:
        from firebase_admin import messaging
    except ImportError:
        result["configured"] = False
        result["reason"] = "حزمة firebase-admin غير مثبّتة"
        return result

    payload_data = {"kind": str(kind or ""),
                    "title": _truncate(title, 120),
                    "body": _truncate(body, 500)}
    if link_url:
        payload_data["link_url"] = link_url
        try:
            from app.services.api_serializers import _mobile_link_url
            mobile_link = _mobile_link_url(
                link_url, (data_extras or {}).get("company_id"))
        except Exception:
            mobile_link = None
        if mobile_link:
            payload_data["mobile_link_url"] = mobile_link
    if data_extras:
        for k, v in data_extras.items():
            payload_data[str(k)] = str(v) if v is not None else ""

    badge = _unread_badge(user_id)
    app_ref = _INIT_STATE.get("app")
    for tok in tokens:
        try:
            msg = build_message(
                messaging, tok.token, title=title, body=body,
                kind=kind, payload_data=payload_data, badge=badge)
            messaging.send(msg, app=app_ref)
            tok.last_used_at = datetime.utcnow()
            result["sent"] += 1
        except Exception as e:
            err_name = type(e).__name__
            result["failed"] += 1
            result["errors"].append(f"{err_name}: {e}"[:200])
            if err_name in ("UnregisteredError",
                            "SenderIdMismatchError"):
                # Registration is gone (uninstall / wrong project):
                # prune it so it never receives another user's push.
                result["dead"] += _mark_token_dead(tok.token)
            else:
                # InvalidArgumentError included: it may be OUR
                # payload, not a dead token — never kill on it.
                _logger.warning(
                    "FCM send to user %s failed (%s): %s",
                    user_id, err_name, e)
    if result["sent"]:
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
    return result


def push_to_user(user_id, *, title, body=None, link_url=None,
                 kind=None, data_extras=None):
    """Back-compat wrapper returning the sent count."""
    return push_to_user_detailed(
        user_id, title=title, body=body, link_url=link_url,
        kind=kind, data_extras=data_extras)["sent"]
