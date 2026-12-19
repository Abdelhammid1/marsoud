#!/usr/bin/env python3
"""MARSOUD-PUSH-COMPLETE-01 (Abdelhamid 2026-12-19) — push
notifications completion audit. Simulation only: FCM send is a
fake capture, no network, no real push, temp SQLite DB.

Covers: single central entry (no direct Notification inserts),
every kind push-enabled, dedup, queue + delivery log, prefs
(user/company/platform), shared-device token invariant, FCM
payload (channel/icon/colour/badge/collapse), InvalidArgument
does not kill tokens, stale cleanup, mobile link matrix,
superadmin overview, Android manifest / iOS entitlements /
session-restore activation (static), migration up/down.
"""
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = tempfile.mkdtemp(prefix="marsoud-push-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}/audit.db"
os.environ["MARSOUD_JOB_WORKER"] = "0"
os.environ.pop("FIREBASE_SERVICE_ACCOUNT_JSON", None)
os.environ.pop("FIREBASE_SERVICE_ACCOUNT_PATH", None)

from app import create_app, db  # noqa: E402

CHECKS = []
S = {}


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _setup():
    from app.models import Company, User
    from app.models.user import user_companies
    from app.services.legal import get_terms_version
    from app.services.api_tokens import generate_token
    db.create_all()
    tv = get_terms_version()
    now = datetime.utcnow()
    users = {}
    for name, role in (("owner", "owner"), ("other", "team_member")):
        u = User(email=f"push-{name}@x.local", full_name=name,
                 terms_version=tv, terms_accepted_at=now)
        u.set_password("Passw0rd!audit1")
        db.session.add(u)
        db.session.flush()
        users[name] = u
    from app.models import Plan
    plan = Plan(code="growth", name_ar="Growth", name="Growth",
                allowed_modules=json.dumps(
                    ["accounting", "sales", "crm", "settings",
                     "push_notifications"]))
    db.session.add(plan)
    db.session.flush()
    co = Company(name="__PUSH_COMPLETE__", base_currency="SAR",
                 plan_id=plan.id,
                 subscription_started_at=now,
                 subscription_expires_at=now + timedelta(days=30))
    db.session.add(co)
    db.session.flush()
    for name, role in (("owner", "owner"), ("other", "team_member")):
        db.session.execute(user_companies.insert().values(
            user_id=users[name].id, company_id=co.id, role=role))
    db.session.commit()
    S.update(co=co, owner=users["owner"], other=users["other"],
             bearer=generate_token(users["owner"], "audit:push")[0],
             bearer_other=generate_token(users["other"],
                                         "audit:push")[0])


def _api(method, url, body=None, bearer=None):
    c = S["app"].test_client()
    headers = {"Authorization": f"Bearer {bearer or S['bearer']}"}
    kwargs = dict(headers=headers)
    if body is not None:
        kwargs["json"] = body
    sep = "&" if "?" in url else "?"
    return c.open(f"{url}{sep}company_id={S['co'].id}",
                  method=method, **kwargs)


class _FakeMessaging:
    """Capture sends; optionally raise a named error."""
    sent = []
    error_name = None

    @classmethod
    def send(cls, msg, app=None):
        if cls.error_name:
            err = type(cls.error_name, (Exception,), {})("fake")
            raise err
        cls.sent.append(msg)
        return "fake-message-id"


def _fake_fcm_configured():
    from app.services import fcm
    import firebase_admin.messaging as real_messaging
    fcm._INIT_STATE.update({"ready": True, "app": object(),
                            "reason": None, "project_id": "fake",
                            "source": "audit"})
    _FakeMessaging.sent = []
    _FakeMessaging.error_name = None
    S["real_send"] = real_messaging.send
    real_messaging.send = _FakeMessaging.send


def _fake_fcm_off():
    from app.services import fcm
    import firebase_admin.messaging as real_messaging
    if "real_send" in S:
        real_messaging.send = S.pop("real_send")
    fcm._INIT_STATE.update({"ready": False, "app": None,
                            "attempted": True,
                            "last_attempt": 10 ** 9,
                            "reason": "لا يوجد ملف service-account "
                                      "(audit)"})


# ─── static guards ─────────────────────────────────────────────
@check("S1: no direct Notification( insert outside central entry")
def s1():
    offenders = []
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"(?<![\w.])Notification\(", text):
            rel = str(path.relative_to(ROOT))
            if rel == "app/services/opsflow_extras.py":
                continue
            if "class Notification" in text[max(0, m.start() - 20):
                                            m.start() + 20]:
                continue
            offenders.append(rel)
    assert not offenders, offenders


@check("S2: every NotificationKind is push-enabled")
def s2():
    from app.models import NotificationKind
    from app.services.opsflow_extras import _PUSH_ENABLED_KINDS
    missing = {k.value for k in NotificationKind} - _PUSH_ENABLED_KINDS
    assert not missing, missing
    for kind in ("APPROVAL_REQUESTED", "APPROVAL_DECIDED",
                 "CLIENT_SUPPORT", "CONTRACT_ALERT", "INVOICE_ALERT",
                 "ATTENDANCE_ALERT", "HR_ALERT", "SECURITY_ALERT",
                 "SUPPORT_TICKET", "VENDOR_BILL_OVERDUE",
                 "QUOTA_THRESHOLD"):
        assert kind in _PUSH_ENABLED_KINDS, kind


@check("S3: bypass sources now route through central entry")
def s3():
    expectations = {
        "app/services/tasks_extras.py": "emit_notification",
        "app/services/mentions.py": "emit_notification",
        "app/services/broadcasts.py": "emit_notification",
        "app/services/contracts.py": "emit_notification",
        "app/services/daily_digest.py": "emit_notification",
        "app/services/leave.py": "_notify_leave_decision",
        "app/services/violation.py": "_notify_permission_decision",
        "app/services/reminders.py": "_notify_finance_invoice",
        "app/services/attendance.py": "_notify_attendance",
        "app/services/calendar_sync.py": "process_meeting_reminders",
        "app/services/activity.py": "SECURITY_ALERT",
        "app/services/hr.py": "HR_ALERT",
    }
    for rel, needle in expectations.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert needle in text, (rel, needle)


@check("S4: Android manifest channel/icon/colour + icon drawable")
def s4():
    manifest = (ROOT / "mobile/android/app/src/main/"
                "AndroidManifest.xml").read_text()
    for needle in ("default_notification_channel_id",
                   "marsoud_default",
                   "default_notification_icon",
                   "ic_stat_marsoud",
                   "default_notification_color",
                   "POST_NOTIFICATIONS"):
        assert needle in manifest, needle
    icon = (ROOT / "mobile/android/app/src/main/res/drawable/"
            "ic_stat_marsoud.xml").read_text()
    # MARSOUD-PUSH-ICON-LOGO-01: the small icon is the real
    # Marsoud logo silhouette (three swoosh strokes traced from
    # mobile/assets/images/logo.png), never a generic bell.
    assert "logo.png" in icon and icon.count("M") >= 3
    assert "M18,16v-5" not in icon  # old bell path
    push_dart = (ROOT / "mobile/lib/data/push_service.dart").read_text()
    assert push_dart.count("@drawable/ic_stat_marsoud") >= 4
    colors = (ROOT / "mobile/android/app/src/main/res/values/"
              "colors.xml").read_text()
    assert "notification_color" in colors and "#159B54" in colors


@check("S5: iOS aps-environment dev vs production split")
def s5():
    dev = (ROOT / "mobile/ios/Runner/Runner.entitlements").read_text()
    prod = (ROOT / "mobile/ios/Runner/"
            "RunnerRelease.entitlements").read_text()
    assert "<string>development</string>" in dev
    assert "<string>production</string>" in prod
    pbx = (ROOT / "mobile/ios/Runner.xcodeproj/"
           "project.pbxproj").read_text()
    assert pbx.count("RunnerRelease.entitlements") == 2
    plist = (ROOT / "mobile/ios/Runner/Info.plist").read_text()
    assert "remote-notification" in plist


@check("S6: app activates push on session, not login screen only")
def s6():
    app_dart = (ROOT / "mobile/lib/app/app.dart").read_text()
    assert "pushServiceProvider).activate" in app_dart
    push = (ROOT / "mobile/lib/data/push_service.dart").read_text()
    for needle in ("getInitialMessage", "onMessageOpenedApp",
                   "onMessage.listen", "onTokenRefresh",
                   "getNotificationAppLaunchDetails",
                   "alert: false",  # no iOS double banner
                   "enableVibration: true",
                   "playSound: true",
                   "resolvePushRoute"):
        assert needle in push, needle
    shell = (ROOT / "mobile/lib/features/home/"
             "home_shell.dart").read_text()
    assert "consumeDeepLink(ref.read(pendingDeepLinkProvider))" in shell
    assert "switchCompany(cid)" in shell


@check("S7: feature registry + PLAN_SEED carry push_notifications")
def s7():
    from app.services.feature_registry import all_modules
    module = [m for m in all_modules()
              if m.code == "push_notifications"]
    assert module and module[0].is_core
    from app.cli import PLAN_SEED
    assert all("push_notifications" in p["modules"]
               for p in PLAN_SEED)


# ─── behaviour ─────────────────────────────────────────────────
@check("B1: shared-device token deactivates other user")
def b1():
    from app.models import PushToken
    r = _api("POST", "/api/v1/my/push-tokens",
             body={"token": "SHARED-TOKEN-1", "platform": "android"})
    assert r.status_code == 201, r.data[:200]
    r = _api("POST", "/api/v1/my/push-tokens",
             body={"token": "SHARED-TOKEN-1", "platform": "android"},
             bearer=S["bearer_other"])
    assert r.status_code == 201, r.data[:200]
    rows = PushToken.query.filter_by(token="SHARED-TOKEN-1").all()
    active = [x for x in rows if x.is_active]
    assert len(active) == 1 and active[0].user_id == S["other"].id, \
        [(x.user_id, x.is_active) for x in rows]
    # Owner re-registers (own device again) for later checks.
    _api("POST", "/api/v1/my/push-tokens",
         body={"token": "OWNER-TOKEN-1", "platform": "android"})


@check("B2: notify approval queues push + delivery log, dedup")
def b2():
    from app.models import Notification, PushDeliveryLog, BackgroundJob
    from app.services.opsflow_extras import notify
    n = notify(S["owner"].id, company_id=S["co"].id,
               kind="APPROVAL_REQUESTED", title="طلب إجازة جديد",
               body="من موظف", link_url="/hr/leave-requests")
    job = BackgroundJob.query.filter_by(
        kind="push_notification").order_by(
        BackgroundJob.id.desc()).first()
    assert job is not None and job.status == "pending", job
    log = PushDeliveryLog.query.filter_by(
        notification_id=n.id).first()
    assert log is not None and log.status == "queued", log
    again = notify(S["owner"].id, company_id=S["co"].id,
                   kind="APPROVAL_REQUESTED", title="طلب إجازة جديد",
                   body="من موظف", link_url="/hr/leave-requests")
    assert again.id == n.id
    assert Notification.query.filter_by(
        title="طلب إجازة جديد").count() == 1
    S["notif"] = n


@check("B3: queue delivery sends with channel/icon/colour/badge")
def b3():
    from app.models import PushDeliveryLog
    from app.services.job_queue import process_due_jobs
    _fake_fcm_configured()
    try:
        summary = process_due_jobs(limit=10)
        assert summary["done"] >= 1, summary
    finally:
        sent = list(_FakeMessaging.sent)
        _fake_fcm_off()
    assert sent, "no FCM send captured"
    msg = sent[-1]
    android = msg.android
    assert android.priority == "high"
    assert android.notification.channel_id == "marsoud_default"
    assert android.notification.icon == "ic_stat_marsoud"
    assert android.notification.color == "#159B54"
    assert android.notification.sound == "default"
    assert android.collapse_key
    aps = msg.apns.payload.aps
    assert aps.sound == "default"
    assert aps.badge is not None and aps.badge >= 1
    assert msg.data["mobile_link_url"].startswith("/approvals")
    assert msg.data["company_id"] == str(S["co"].id)
    log = PushDeliveryLog.query.filter_by(
        notification_id=S["notif"].id).first()
    assert log.status == "sent" and log.devices_sent >= 1, log.status


@check("B4: unconfigured Firebase is explicit, never silent")
def b4():
    from app.models import PushDeliveryLog
    from app.services.fcm import config_status
    from app.services.opsflow_extras import notify
    from app.services.job_queue import process_due_jobs
    _fake_fcm_off()
    status = config_status()
    assert status["configured"] is False and status["reason"]
    n = notify(S["owner"].id, company_id=S["co"].id,
               kind="NEW_LEAD", title="ليد جديد للتدقيق",
               link_url="/leads/1")
    process_due_jobs(limit=10)
    log = PushDeliveryLog.query.filter_by(
        notification_id=n.id).first()
    assert log.status == "skipped_not_configured", log.status
    assert log.reason


@check("B5: user category + master prefs gate push, bell stays")
def b5():
    from app.models import Notification, PushDeliveryLog
    from app.services.opsflow_extras import notify
    r = _api("PUT", "/api/v1/my/push-tokens/preferences",
             body={"categories": {"leads": False}})
    assert r.status_code == 200, r.data[:200]
    n = notify(S["owner"].id, company_id=S["co"].id, kind="NEW_LEAD",
               title="ليد مكتوم", link_url="/leads/2")
    assert Notification.query.get(n.id) is not None
    log = PushDeliveryLog.query.filter_by(
        notification_id=n.id).first()
    assert log.status == "skipped_disabled", log.status
    r = _api("GET", "/api/v1/my/push-tokens/preferences")
    data = json.loads(r.data)
    assert data["categories"]["leads"] is False
    assert data["category_labels"]["leads"]
    _api("PUT", "/api/v1/my/push-tokens/preferences",
         body={"categories": {"leads": True}})


@check("B6: company + platform switches gate push")
def b6():
    from app.models import PushDeliveryLog
    from app.services.opsflow_extras import notify
    from app.services.push_notifications import set_platform_enabled
    r = _api("PUT", "/api/v1/my/push-tokens/preferences",
             body={"company_enabled": False})
    assert r.status_code == 200, r.data[:200]
    n = notify(S["owner"].id, company_id=S["co"].id,
               kind="TASK_ASSIGNED", title="مهمة شركة موقوفة",
               link_url="/tasks/1")
    log = PushDeliveryLog.query.filter_by(
        notification_id=n.id).first()
    assert log.status == "skipped_disabled"
    _api("PUT", "/api/v1/my/push-tokens/preferences",
         body={"company_enabled": True})
    # Non-admin cannot flip the company switch.
    r = _api("PUT", "/api/v1/my/push-tokens/preferences",
             body={"company_enabled": False},
             bearer=S["bearer_other"])
    assert r.status_code == 403, r.status_code
    set_platform_enabled(False)
    try:
        n = notify(S["owner"].id, company_id=S["co"].id,
                   kind="TASK_ASSIGNED", title="مهمة منصة موقوفة",
                   link_url="/tasks/2")
        log = PushDeliveryLog.query.filter_by(
            notification_id=n.id).first()
        assert log.status == "skipped_disabled"
    finally:
        set_platform_enabled(True)


@check("B7: InvalidArgument does not kill token; Unregistered does")
def b7():
    from app.models import PushToken
    from app.services.fcm import push_to_user_detailed
    _fake_fcm_configured()
    try:
        _FakeMessaging.error_name = "InvalidArgumentError"
        res = push_to_user_detailed(
            S["owner"].id, title="x", kind="TASK_ASSIGNED")
        assert res["failed"] >= 1
        tok = PushToken.query.filter_by(
            token="OWNER-TOKEN-1").first()
        assert tok.is_active, "InvalidArgument killed the token"
        _FakeMessaging.error_name = "UnregisteredError"
        push_to_user_detailed(S["owner"].id, title="x",
                              kind="TASK_ASSIGNED")
        db.session.expire_all()
        tok = PushToken.query.filter_by(
            token="OWNER-TOKEN-1").first()
        assert not tok.is_active
    finally:
        _fake_fcm_off()
    tok.is_active = True
    db.session.commit()


@check("B8: stale/dead/shared cleanup")
def b8():
    from app.models import PushToken
    from app.services.push_notifications import cleanup_stale_tokens
    old = datetime.utcnow() - timedelta(days=200)
    db.session.add_all([
        PushToken(user_id=S["owner"].id, token="STALE-1",
                  platform="android", is_active=True,
                  last_used_at=old),
        PushToken(user_id=S["owner"].id, token="DEAD-OLD-1",
                  platform="android", is_active=False,
                  last_used_at=old),
        PushToken(user_id=S["other"].id, token="OWNER-TOKEN-1",
                  platform="android", is_active=True,
                  last_used_at=datetime.utcnow()
                  - timedelta(days=1)),
    ])
    db.session.commit()
    result = cleanup_stale_tokens()
    assert result["deactivated_stale"] >= 1, result
    assert result["deleted_dead"] >= 1, result
    assert result["shared_device_fixed"] >= 1, result
    active = PushToken.query.filter_by(
        token="OWNER-TOKEN-1", is_active=True).all()
    assert len(active) == 1


@check("B9: mobile link matrix lands on real screens + company")
def b9():
    from app.services.api_serializers import _mobile_link_url
    cid = S["co"].id
    cases = {
        "/tasks/5": f"/tasks/5?company_id={cid}",
        "/leads/7": f"/leads/7?company_id={cid}",
        "/invoices/9": f"/invoices/9?company_id={cid}",
        "/contracts/3": f"/contracts/3?company_id={cid}",
        "/customers/4": f"/customers/4?company_id={cid}",
        "/whatsapp/6": f"/whatsapp/6?company_id={cid}",
        "/hr/leave-requests": f"/approvals?company_id={cid}",
        "/support/12": f"/support?company_id={cid}",
        "/support-admin/12": f"/support?company_id={cid}",
        "/custody/8": f"/custody?company_id={cid}",
        "/my/daily-reports": f"/daily-reports?company_id={cid}",
        "/reports/employees/3/9":
            f"/daily-reports/9?company_id={cid}",
        "/calendar": f"/meetings?company_id={cid}",
        "/attendance": f"/attendance?company_id={cid}",
        "/vendor-bills/2": f"/notifications?company_id={cid}",
        None: f"/notifications?company_id={cid}",
    }
    for link, expected in cases.items():
        got = _mobile_link_url(link, cid)
        assert got == expected, (link, got, expected)


@check("B10: superadmin overview + page route registered")
def b10():
    from app.services.push_notifications import superadmin_overview
    data = superadmin_overview()
    assert "config" in data and "by_status" in data
    assert data["companies"]
    rules = {r.endpoint for r in S["app"].url_map.iter_rules()}
    for endpoint in ("superadmin.push_notifications_index",
                     "superadmin.push_notifications_platform_toggle",
                     "superadmin.push_notifications_company_toggle",
                     "superadmin.push_notifications_cleanup",
                     "api_v1_push.get_preferences",
                     "api_v1_push.update_preferences"):
        assert endpoint in rules, endpoint


@check("B11: emit commit=False pushes only after caller commit")
def b11():
    from app.models import BackgroundJob
    from app.services.opsflow_extras import emit_notification
    before = BackgroundJob.query.filter_by(
        kind="push_notification").count()
    emit_notification(S["owner"].id, company_id=S["co"].id,
                      kind="MENTION", title="منشن معاملة",
                      link_url="/tasks/3", commit=False)
    during = BackgroundJob.query.filter_by(
        kind="push_notification").count()
    assert during == before, (before, during)
    db.session.commit()
    after = BackgroundJob.query.filter_by(
        kind="push_notification").count()
    assert after == before + 1, (before, after)


@check("B12: migration p149 up/down/idempotent")
def b12():
    import importlib.util
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec = importlib.util.spec_from_file_location(
        "mig149", ROOT / "migrations/versions/"
        "p149_push_complete.py")
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.down_revision == "p148_perf_queue_webp_p95"
    eng = sa.create_engine(f"sqlite:///{_TMP}/mig.db")
    with eng.begin() as conn:
        conn.execute(sa.text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text(
            "CREATE TABLE companies (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text(
            "CREATE TABLE notifications (id INTEGER PRIMARY KEY)"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()  # idempotent
        tables = set(sa.inspect(conn).get_table_names())
        assert {"push_preferences", "push_delivery_logs"} <= tables
        cols = {c["name"] for c in
                sa.inspect(conn).get_columns("notifications")}
        assert "dedup_key" in cols
        with Operations.context(ctx):
            mig.downgrade()
        tables = set(sa.inspect(conn).get_table_names())
        assert "push_preferences" not in tables
        assert "push_delivery_logs" not in tables
        cols = {c["name"] for c in
                sa.inspect(conn).get_columns("notifications")}
        assert "dedup_key" not in cols


def main():
    app = create_app()
    S["app"] = app
    with app.app_context():
        _setup()
        failed = []
        for label, fn in CHECKS:
            try:
                fn()
                print(f"  [OK]   {label}")
            except Exception as e:
                failed.append((label, e))
                print(f"  [FAIL] {label}\n         -> {e}")
                try:
                    db.session.rollback()
                except Exception:
                    pass
        total = len(CHECKS)
        ok = total - len(failed)
        print()
        print(f"{ok}/{total} OK" if not failed
              else f"{ok}/{total} -- {len(failed)} FAILED")
        return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
