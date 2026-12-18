#!/usr/bin/env python3
"""MARSOUD-MOBILE-OFFLINE-01 (Abdelhamid 2026-12-17) audit —
batch 6 (final): basic offline for the mobile app.

Server: POST /api/v1/offline/actions executes ONLY low-risk
queued actions (task_status, task_comment, whatsapp_note) with
the same services/permissions as the online endpoints, recorded
in mobile_offline_actions under a client idempotency key —
retries return the recorded result (duplicate:true) and never
re-execute. Payments, WhatsApp sends, contract acceptance,
manager approvals and anything unlisted are refused 422
offline_action_forbidden. Company/user isolation on the key.

Mobile (static): read cache keyed user+company with 24h TTL,
served only on network failure (never 401/403/404), wiped on
logout/company switch/user change; queue refuses non-allowlisted
types; dangerous writes go through postOnlineOnly with a clear
Arabic refusal; offline banner shows «آخر تحديث».

No real sends: urlopen/SMTP raise. Throwaway SQLite DB.
"""
import json
import os
import smtplib
import sys
import tempfile
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-mobile-offline-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []
N = [0]


def check(label, cond):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def _post(path, token, body=None):
    return app.test_client().post(
        path, json=body or {},
        headers={"Authorization": f"Bearer {token}"})


def _json(r):
    return json.loads(r.data.decode("utf-8"))


def _no_network(*args, **kwargs):
    raise AssertionError("real network/SMTP attempt in audit")


urllib.request.urlopen = _no_network
smtplib.SMTP = _no_network
smtplib.SMTP_SSL = _no_network

with app.app_context():
    db.create_all()
    from sqlalchemy import text as _text
    db.session.execute(_text(
        "CREATE TABLE IF NOT EXISTS api_token_windows ("
        "token_id INTEGER NOT NULL, "
        "window_start_utc DATETIME NOT NULL, "
        "count INTEGER NOT NULL DEFAULT 0, "
        "PRIMARY KEY (token_id, window_start_utc))"))
    db.session.commit()

    from app.models import (
        Company, MobileOfflineAction, Plan, Task, TaskComment,
        User, WhatsAppConversation, WhatsAppIntegration,
        WhatsAppInternalNote, user_companies,
    )
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles import set_membership_role
    from app.services.roles_seed import ensure_roles_ready_for_company

    plan = Plan(code="__moboff__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["whatsapp", "crm", "settings"])
    plan_no_wa = Plan(code="__moboff_nowa__", name="P2",
                      name_ar="P2", allowed_subitems=None)
    plan_no_wa.set_modules(["crm", "settings"])
    db.session.add_all([plan, plan_no_wa])
    db.session.flush()

    def make_company(name, sub, plan_row):
        co = Company(
            name=name, base_currency="SAR", vat_rate=15,
            subdomain=sub, plan_id=plan_row.id,
            intended_plan_id=plan_row.id, timezone="Asia/Riyadh",
            weekend_days="4,5",
            subscription_started_at=datetime.utcnow(),
            subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(co)
        db.session.flush()
        ensure_roles_ready_for_company(co.id)
        return co

    def make_user(email, company_id, role):
        u = User(email=email, full_name=email.split("@")[0],
                 is_active=True,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        u.set_password("x-password-123")
        db.session.add(u)
        db.session.flush()
        db.session.execute(user_companies.insert().values(
            user_id=u.id, company_id=company_id, role=role))
        db.session.commit()
        set_membership_role(u.id, company_id, role)
        return u

    a = make_company("__MOBOFF_A__", "moboffa", plan)
    b = make_company("__MOBOFF_B__", "moboffb", plan)
    c = make_company("__MOBOFF_C__", "moboffc", plan_no_wa)
    owner = make_user("moboff-owner@x.test", a.id, "owner")
    member = make_user("moboff-member@x.test", a.id, "team_member")
    owner_b = make_user("moboff-ownerb@x.test", b.id, "owner")
    owner_c = make_user("moboff-ownerc@x.test", c.id, "owner")
    tok = {u.id: generate_token(u, "audit")[0]
           for u in (owner, member, owner_b, owner_c)}

    task_a = Task(company_id=a.id, title="مهمة أوفلاين",
                  assigned_to_id=owner.id, created_by_id=owner.id)
    task_b = Task(company_id=b.id, title="مهمة شركة أخرى",
                  assigned_to_id=owner_b.id,
                  created_by_id=owner_b.id)
    integ_a = WhatsAppIntegration(
        company_id=a.id, label="مبيعات", is_default=True,
        is_cloud_enabled=True, phone_number_id="111",
        display_phone_number="+966500000001",
        waba_id="waba-111", max_per_minute=600)
    integ_a.set_access_token("mock-token")
    integ_a.set_app_secret("mock-secret")
    integ_a.ensure_webhook_identity()
    db.session.add_all([task_a, task_b, integ_a])
    db.session.flush()
    now = datetime.utcnow()
    conv_a = WhatsAppConversation(
        company_id=a.id, integration_id=integ_a.id,
        wa_id="966511111111", assigned_to_id=owner.id,
        status="open", unread_count=0,
        first_inbound_at=now - timedelta(hours=1),
        last_inbound_at=now - timedelta(hours=1),
        last_message_at=now - timedelta(hours=1))
    conv_c = WhatsAppConversation(
        company_id=c.id, wa_id="966522222222",
        assigned_to_id=owner_c.id, status="open", unread_count=0)
    db.session.add_all([conv_a, conv_c])
    db.session.commit()

    url = f"/api/v1/offline/actions?company_id={a.id}"

    # ── Dangerous / unlisted types: refused, nothing recorded ──
    for bad in ("payment", "whatsapp_send", "whatsapp_template",
                "contract_accept", "contract_deliver",
                "approval_decision", "agent_proposal_execute",
                "invoice_create", ""):
        r = _post(url, tok[owner.id], {
            "type": bad, "idempotency_key": f"bad-{bad or 'empty'}"})
        check(f"forbidden type {bad!r} refused 422",
              r.status_code == 422
              and _json(r).get("code") == "offline_action_forbidden"
              and "لا يُنفَّذ دون اتصال" in _json(r).get("error", ""))
    check("no ledger rows for refused types",
          MobileOfflineAction.query.count() == 0)

    r = _post(url, tok[owner.id],
              {"type": "task_status", "task_id": task_a.id,
               "status": "IN_PROGRESS"})
    check("missing idempotency key refused 400",
          r.status_code == 400)

    r = app.test_client().post(url, json={
        "type": "task_status", "idempotency_key": "x",
        "task_id": task_a.id, "status": "IN_PROGRESS"})
    check("unauthenticated refused", r.status_code in (401, 403))

    # ── task_status: execute once, replay is a no-op duplicate ──
    body = {"type": "task_status", "idempotency_key": "k-status-1",
            "task_id": task_a.id, "status": "IN_PROGRESS"}
    r = _post(url, tok[owner.id], body)
    check("task_status executes 201",
          r.status_code == 201
          and _json(r).get("duplicate") is False)
    db.session.expire_all()
    check("task status actually changed",
          db.session.get(Task, task_a.id).status.value
          == "IN_PROGRESS")
    from app.models import TaskActivityLog
    logs_after_first = TaskActivityLog.query.filter_by(
        task_id=task_a.id).count()
    r = _post(url, tok[owner.id], body)
    check("task_status replay returns duplicate",
          r.status_code == 200
          and _json(r).get("duplicate") is True)
    db.session.expire_all()
    check("replay did not re-execute (no new activity log)",
          TaskActivityLog.query.filter_by(
              task_id=task_a.id).count() == logs_after_first)
    check("one ledger row for the key",
          MobileOfflineAction.query.filter_by(
              idempotency_key="k-status-1").count() == 1)

    # ── task_comment: execute once, replay adds nothing ──
    body = {"type": "task_comment", "idempotency_key": "k-comment-1",
            "task_id": task_a.id, "content": "ملاحظة من الطابور"}
    r = _post(url, tok[owner.id], body)
    check("task_comment executes 201", r.status_code == 201)
    r = _post(url, tok[owner.id], body)
    check("task_comment replay duplicate",
          r.status_code == 200
          and _json(r).get("duplicate") is True)
    check("exactly one queued comment exists",
          TaskComment.query.filter_by(
              task_id=task_a.id,
              content="ملاحظة من الطابور").count() == 1)

    # ── whatsapp_note: internal only, execute once ──
    body = {"type": "whatsapp_note", "idempotency_key": "k-note-1",
            "conversation_id": conv_a.id,
            "body": "ملاحظة داخلية من الطابور"}
    r = _post(url, tok[owner.id], body)
    check("whatsapp_note executes 201", r.status_code == 201)
    r = _post(url, tok[owner.id], body)
    check("whatsapp_note replay duplicate",
          r.status_code == 200
          and _json(r).get("duplicate") is True)
    check("exactly one internal note exists",
          WhatsAppInternalNote.query.filter_by(
              conversation_id=conv_a.id).count() == 1)

    # ── Isolation: another company's task is invisible ──
    r = _post(f"/api/v1/offline/actions?company_id={b.id}",
              tok[owner_b.id],
              {"type": "task_status", "idempotency_key": "k-x-1",
               "task_id": task_a.id, "status": "DONE"})
    check("cross-company task refused 404", r.status_code == 404)
    db.session.expire_all()
    check("cross-company attempt changed nothing",
          db.session.get(Task, task_a.id).status.value
          == "IN_PROGRESS")

    # Same key under another company+user is its own action.
    r = _post(f"/api/v1/offline/actions?company_id={b.id}",
              tok[owner_b.id],
              {"type": "task_status",
               "idempotency_key": "k-status-1",
               "task_id": task_b.id, "status": "IN_PROGRESS"})
    check("same key in another company executes independently",
          r.status_code == 201
          and _json(r).get("duplicate") is False)

    # ── Permission: non-assignee member cannot change status ──
    r = _post(url, tok[member.id],
              {"type": "task_status", "idempotency_key": "k-perm-1",
               "task_id": task_a.id, "status": "DONE"})
    check("member without manage/assignment refused",
          r.status_code in (403, 404))
    check("refused action leaves no ledger row",
          MobileOfflineAction.query.filter_by(
              idempotency_key="k-perm-1").count() == 0)

    # ── Validation: unknown status, no ledger row ──
    r = _post(url, tok[owner.id],
              {"type": "task_status", "idempotency_key": "k-bad-1",
               "task_id": task_a.id, "status": "NOPE"})
    check("unknown status refused 400", r.status_code == 400)
    check("invalid action leaves no ledger row",
          MobileOfflineAction.query.filter_by(
              idempotency_key="k-bad-1").count() == 0)

    # ── Plan gate: whatsapp note without whatsapp module ──
    r = _post(f"/api/v1/offline/actions?company_id={c.id}",
              tok[owner_c.id],
              {"type": "whatsapp_note", "idempotency_key": "k-c-1",
               "conversation_id": conv_c.id, "body": "ملاحظة"})
    check("whatsapp note without module refused 403",
          r.status_code == 403)

# ── Static mobile surface checks ────────────────────────────────
def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


offline = read("mobile/lib/data/offline.dart")
api_client = read("mobile/lib/data/api_client.dart")
auth_state = read("mobile/lib/data/auth_state.dart")
banner = read("mobile/lib/widgets/offline_banner.dart")
shell = read("mobile/lib/features/home/home_shell.dart")
env = read("mobile/lib/app/env.dart")

check("cache key isolated by user+company",
      "'u$userId.c$companyId.$surface.$signature'" in offline)
check("cache TTL is 24 hours",
      "Duration(hours: 24)" in offline)
check("expired cache deleted, never served",
      "prefs.remove(key)" in offline and "> ttl" in offline)
check("queue allowlist is exactly the 3 low-risk types",
      all(t in offline for t in
          ("'task_status'", "'task_comment'", "'whatsapp_note'"))
      and "allowedTypes" in offline
      and "offline action type not allowed" in offline)
check("queue capped", "maxPending = 50" in offline)
check("latest queued task status wins",
      "Latest status for the same task wins" in offline)
check("cache served only on network failure",
      "if (e.status != 0) rethrow;" in api_client)
check("online-only writes refuse clearly offline",
      "kOfflineForbiddenAr" in api_client
      and "لا يُنفَّذ دون اتصال" in offline)
check("wipe on logout", auth_state.count("OfflineCache.clearAll()") >= 3)
check("banner shows offline + last update",
      "وضع عدم الاتصال" in banner and "آخر تحديث" in banner
      and "cloud_off" in banner)
check("banner mounted in home shell", "OfflineBanner()" in shell)
check("Manasety developer footer link intact",
      "https://manasety.ai/business?utm_source=Marsoudapp" in env)

repos = {
    name: read(f"mobile/lib/data/{name}")
    for name in (
        "crm_repository.dart", "invoices_repository.dart",
        "contracts_repository.dart", "whatsapp_repository.dart",
        "mobile_extras_repository.dart",
        "my_account_repository.dart",
        "approvals_reports_repository.dart",
        "agents_repository.dart", "capabilities.dart")
}
all_repos = "\n".join(repos.values())
for surface in ("'tasks'", "'leads'", "'customers'", "'invoices'",
                "'contracts'", "'whatsapp'", "'home_meetings'",
                "'capabilities'"):
    check(f"cached read surface {surface}",
          f"getCached({surface}" in all_repos
          or f"getCached(\n        {surface}" in all_repos)
for detail in ("task_$id", "lead_$leadId", "customer_$id",
               "invoice_$id", "contract_$id", "whatsapp_$id"):
    check(f"cached detail surface {detail}", detail in all_repos)
check("payment is online-only",
      "postOnlineOnly(\n        '/api/v1/invoices/$invoiceId/payments'"
      in repos["invoices_repository.dart"])
check("whatsapp sends are online-only",
      repos["whatsapp_repository.dart"].count("postOnlineOnly") >= 3)
check("contract reply+deliver online-only",
      repos["contracts_repository.dart"].count("postOnlineOnly") >= 2)
check("approvals decision online-only",
      "postOnlineOnly" in repos["approvals_reports_repository.dart"])
check("agent chat+execute online-only",
      repos["agents_repository.dart"].count("postOnlineOnly") == 2)
check("queueable only for the 3 low-risk actions",
      all_repos.count("postQueueable") == 3
      and "queueType: 'task_status'" in all_repos
      and "queueType: 'task_comment'" in all_repos
      and "queueType: 'whatsapp_note'" in all_repos)

migration = read("migrations/versions/p145_mobile_offline_actions.py")
check("migration p145 on p144 head",
      'revision = "p145_mobile_offline_actions"' in migration
      and 'down_revision = "p144_ai_fab_hidden"' in migration)
model = read("app/models/mobile_offline.py")
check("ledger unique per company+user+key",
      "uq_mobile_offline_company_user_key" in model)

import re
emoji = re.compile(
    "[\U0001F300-\U0001FAFF\u2600-\u27BF]")
check("no emoji in new offline files",
      not emoji.search(offline + banner))

print(f"\n{N[0] - len(FAILURES)}/{N[0]} checks passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
