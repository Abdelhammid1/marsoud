#!/usr/bin/env python3
"""MARSOUD-WHATSAPP-FOUNDATION-01 (Abdelhamid 2026-12-17) — batch 1
foundation + receiving. Fabricated Meta payloads + mocked Graph API
only; nothing is ever sent for real.

Checks:
  1. hub.challenge + mandatory X-Hub-Signature-256 (bad/missing/no
     app secret all refused).
  2. Unknown number → conversation + message + auto lead (WHATSAPP)
     + NEW_LEAD bell; wamid idempotency.
  3. Tenant isolation (same wa_id, two companies; wrong
     phone_number_id skipped).
  4. Existing lead/customer matching; auto-create disabled → no lead.
  5. Click-to-WhatsApp referral stored + linked to lead/campaign.
  6. Button reply stored + linked to conversation/lead.
  7. Mocked template send records wamid; delivery statuses update
     it (no downgrade); failure keeps Meta error code.
  8. Opt-out/opt-in keywords + log; send guard refuses opted-out.
  9. Secrets encrypted at rest, plaintext cleared, never rendered;
     rotate/delete from settings.
 10. Permissions/catalog/registry/PLAN_SEED Growth+Pro; settings
     gate; superadmin page + platform kill switch.
 11. Blocked number (no lead/bell) + quality degradation alert +
     mocked quality fetch.
 12. Retention cleanup (old conversation + webhook events).
"""
import hashlib
import hmac
import io
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []
S = {}
APP_SECRET = "fake-app-secret-for-audit"
TOKEN = "fake-access-token-for-audit"


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _setup():
    from app import db
    from app.models import (Company, Customer, Lead, Plan, User,
                            WhatsAppIntegration, user_companies)
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    for name in ("__WA_A__", "__WA_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("wa-%@x.test")
    plan = Plan.query.filter_by(code="__wa__").first()
    if not plan:
        plan = Plan(code="__wa__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["accounting", "sales", "crm", "whatsapp"])
    db.session.flush()

    def _company(name, sub):
        c = Company(name=name, base_currency="SAR", vat_rate=15,
                    subdomain=sub, plan_id=plan.id,
                    intended_plan_id=plan.id, timezone="Asia/Riyadh",
                    weekend_days="4,5",
                    subscription_started_at=datetime.utcnow(),
                    subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(c)
        db.session.flush()
        return c

    a = _company("__WA_A__", "waa")
    b = _company("__WA_B__", "wab")

    def _user(email, company_id=None, role=None, superadmin=False):
        from app.services.legal import get_terms_version
        u = User(email=email,
                 password_hash=generate_password_hash(
                     "x", method="pbkdf2:sha256"),
                 full_name=email.split("@")[0], is_active=True,
                 is_superadmin=superadmin,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        db.session.add(u)
        db.session.flush()
        if company_id:
            db.session.execute(user_companies.insert().values(
                user_id=u.id, company_id=company_id, role=role))
        return u

    owner = _user("wa-owner@x.test", a.id, "owner")
    rep = _user("wa-rep@x.test", a.id, "sales_rep")
    viewer = _user("wa-viewer@x.test", a.id, "viewer")
    bowner = _user("wa-bowner@x.test", b.id, "owner")
    admin = _user("wa-admin@x.test", superadmin=True)

    def _integration(company_id, phone_id, label):
        cfg = WhatsAppIntegration(
            company_id=company_id, label=label, is_default=True,
            is_cloud_enabled=True, phone_number_id=phone_id,
            waba_id=f"waba-{phone_id}", auto_create_lead=True,
            retention_months=24)
        cfg.set_access_token(TOKEN)
        cfg.set_app_secret(APP_SECRET)
        cfg.ensure_webhook_identity()
        db.session.add(cfg)
        db.session.flush()
        return cfg

    ia = _integration(a.id, "111000111", "مبيعات أ")
    ib = _integration(b.id, "222000222", "مبيعات ب")
    # Existing lead + customer in A for matching.
    lead = Lead(company_id=a.id, client_name="ليد موجود",
                phone="0555000111", service_needed="خدمة",
                source="WEBSITE", assigned_to_id=rep.id)
    customer = Customer(company_id=a.id, name="عميل موجود",
                        phone="+966 555 000 222")
    db.session.add_all([lead, customer])
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, rep=rep.id,
             viewer=viewer.id, bowner=bowner.id, admin=admin.id,
             ia=ia.id, ib=ib.id, lead=lead.id, customer=customer.id,
             secret_a=ia.webhook_secret, verify_a=ia.webhook_verify_token,
             secret_b=ib.webhook_secret)


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for key in ("a", "b"):
        if S.get(key):
            teardown_company(S[key])
    teardown_users("wa-%@x.test")


def _client(uid=None, cid=None):
    from app import create_app
    from flask import g as _g
    for k in ("_login_user", "active_company", "user_companies",
              "impersonating", "_marsoud_perm_cache"):
        _g.pop(k, None)
    app = S.setdefault("app", create_app())
    c = app.test_client()
    if uid:
        with c.session_transaction() as s:
            s["_user_id"] = str(uid)
            s["_fresh"] = True
            if cid:
                s["active_company_id"] = cid
    return c


def _payload(phone_id, messages=None, statuses=None, contacts=None):
    value = {"messaging_product": "whatsapp",
             "metadata": {"phone_number_id": phone_id,
                          "display_phone_number": "966500000000"}}
    if messages is not None:
        value["messages"] = messages
    if statuses is not None:
        value["statuses"] = statuses
    if contacts is not None:
        value["contacts"] = contacts
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "waba", "changes": [
                {"field": "messages", "value": value}]}]}


def _post_webhook(secret, payload, sign=True, secret_key=APP_SECRET):
    raw = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if sign:
        headers["X-Hub-Signature-256"] = "sha256=" + hmac.new(
            secret_key.encode(), raw, hashlib.sha256).hexdigest()
    return _client().post(f"/whatsapp/webhook/{secret}",
                          data=raw, headers=headers)


def _msg(wa_id, wamid, body="مرحبا", **extra):
    m = {"from": wa_id, "id": wamid, "timestamp": "1766000000",
         "type": "text", "text": {"body": body}}
    m.update(extra)
    return m


@check("1. hub.challenge + mandatory signature")
def _():
    c = _client()
    r = c.get(f"/whatsapp/webhook/{S['secret_a']}"
              f"?hub.mode=subscribe&hub.verify_token={S['verify_a']}"
              f"&hub.challenge=CH42")
    assert r.status_code == 200 and r.get_data(as_text=True) == "CH42"
    r = c.get(f"/whatsapp/webhook/{S['secret_a']}"
              "?hub.mode=subscribe&hub.verify_token=wrong"
              "&hub.challenge=CH42")
    assert r.status_code == 403
    payload = _payload("111000111", messages=[_msg("966500000001",
                                                   "wamid.bad1")])
    assert _post_webhook(S["secret_a"], payload,
                         sign=False).status_code == 401
    assert _post_webhook(S["secret_a"], payload,
                         secret_key="wrong").status_code == 401
    from app.models import WhatsAppMessage
    assert WhatsAppMessage.query.filter_by(
        wamid="wamid.bad1").first() is None
    # No app secret on file → refuse even a well-formed signature.
    from app import db
    from app.models import WhatsAppIntegration
    cfg = db.session.get(WhatsAppIntegration, S["ia"])
    cfg.set_app_secret(None)
    db.session.commit()
    assert _post_webhook(S["secret_a"], payload).status_code == 401
    cfg.set_app_secret(APP_SECRET)
    db.session.commit()
    return "challenge ok; bad/missing signature + missing secret refused"


@check("2. unknown number → lead + bell; wamid idempotent")
def _():
    payload = _payload(
        "111000111",
        messages=[_msg("966511122233", "wamid.in1",
                       "عايز أعرف الأسعار")],
        contacts=[{"wa_id": "966511122233",
                   "profile": {"name": "أحمد جديد"}}])
    r = _post_webhook(S["secret_a"], payload)
    assert r.status_code == 200, r.get_data(as_text=True)
    from app.models import (Lead, Notification,
                            WhatsAppConversation, WhatsAppMessage)
    conv = WhatsAppConversation.query.filter_by(
        company_id=S["a"], wa_id="966511122233").first()
    assert conv and conv.lead_id, "conversation/lead missing"
    lead = Lead.query.get(conv.lead_id)
    assert lead.source == "WHATSAPP" and lead.client_name == "أحمد جديد"
    assert lead.assigned_to_id == S["owner"]
    S["conv_new"] = conv.id
    S["lead_new"] = lead.id
    bells = Notification.query.filter_by(
        company_id=S["a"], user_id=S["owner"]).all()
    assert any(str(b.kind).endswith("NEW_LEAD") for b in bells), bells
    # Replay: same wamid → duplicate, no second message/lead.
    r = _post_webhook(S["secret_a"], payload)
    assert r.status_code == 200 and r.get_json()["duplicates"] == 1
    assert WhatsAppMessage.query.filter_by(
        company_id=S["a"], wamid="wamid.in1").count() == 1
    assert Lead.query.filter_by(company_id=S["a"],
                                phone="966511122233").count() == 1
    return "lead auto-created once, NEW_LEAD bell, replay deduped"


@check("3. tenant isolation + wrong phone_number_id skipped")
def _():
    payload = _payload("222000222",
                       messages=[_msg("966511122233", "wamid.b1",
                                      "رسالة لشركة ب")])
    r = _post_webhook(S["secret_b"], payload)
    assert r.status_code == 200
    from app.models import Lead, WhatsAppConversation
    conv_b = WhatsAppConversation.query.filter_by(
        company_id=S["b"], wa_id="966511122233").first()
    assert conv_b and conv_b.lead_id
    assert conv_b.lead_id != S["lead_new"]
    assert Lead.query.get(conv_b.lead_id).company_id == S["b"]
    # A's webhook secret with B's phone_number_id → skipped.
    payload = _payload("222000222",
                       messages=[_msg("966599988877", "wamid.x1")])
    r = _post_webhook(S["secret_a"], payload)
    assert r.status_code == 200
    assert r.get_json()["messages"] == 0
    assert WhatsAppConversation.query.filter_by(
        wa_id="966599988877").first() is None
    return "same wa_id isolated per company; mismatched number skipped"


@check("4. match existing lead/customer; auto-create off → no lead")
def _():
    _post_webhook(S["secret_a"], _payload(
        "111000111", messages=[_msg("966555000111", "wamid.match1",
                                    "أنا الليد الموجود")]))
    _post_webhook(S["secret_a"], _payload(
        "111000111", messages=[_msg("966555000222", "wamid.match2",
                                    "أنا العميل الموجود")]))
    from app import db
    from app.models import (Lead, WhatsAppConversation,
                            WhatsAppIntegration)
    conv = WhatsAppConversation.query.filter_by(
        company_id=S["a"], wa_id="966555000111").first()
    assert conv.lead_id == S["lead"], conv.lead_id
    conv = WhatsAppConversation.query.filter_by(
        company_id=S["a"], wa_id="966555000222").first()
    assert conv.customer_id == S["customer"], conv.customer_id
    cfg = db.session.get(WhatsAppIntegration, S["ia"])
    cfg.auto_create_lead = False
    db.session.commit()
    _post_webhook(S["secret_a"], _payload(
        "111000111", messages=[_msg("966533344455", "wamid.noauto",
                                    "رقم مجهول")]))
    conv = WhatsAppConversation.query.filter_by(
        company_id=S["a"], wa_id="966533344455").first()
    assert conv and conv.lead_id is None
    assert Lead.query.filter_by(
        company_id=S["a"], phone="966533344455").first() is None
    cfg.auto_create_lead = True
    db.session.commit()
    return "lead/customer matched by phone; disabled auto-create respected"


@check("5. Click-to-WhatsApp referral → conversation + lead/campaign")
def _():
    msg = _msg("966566677788", "wamid.ref1", "جاي من الإعلان",
               referral={"source_id": "ad-123", "source_type": "ad",
                         "headline": "عرض الشتاء",
                         "body": "خصم ٢٠٪",
                         "source_url": "https://fb.example/ad",
                         "campaign": "حملة الشتاء", "cost": 12.5})
    r = _post_webhook(S["secret_a"], _payload(
        "111000111", messages=[msg],
        contacts=[{"wa_id": "966566677788",
                   "profile": {"name": "من الإعلان"}}]))
    assert r.status_code == 200
    from app.models import Lead, WhatsAppConversation
    conv = WhatsAppConversation.query.filter_by(
        company_id=S["a"], wa_id="966566677788").first()
    assert conv.referral_source_id == "ad-123"
    assert conv.referral_campaign == "حملة الشتاء"
    assert float(conv.referral_cost) == 12.5
    lead = Lead.query.get(conv.lead_id)
    assert lead.campaign_id and lead.campaign.name == "حملة الشتاء"
    assert "ad-123" in (lead.notes or "")
    return "referral stored, campaign created + linked to lead"


@check("6. button reply stored + linked")
def _():
    msg = {"from": "966511122233", "id": "wamid.btn1",
           "timestamp": "1766000100", "type": "interactive",
           "context": {"id": "wamid.out0"},
           "interactive": {"type": "button_reply",
                           "button_reply": {"id": "book_now",
                                            "title": "احجز الآن"}}}
    r = _post_webhook(S["secret_a"],
                      _payload("111000111", messages=[msg]))
    assert r.status_code == 200
    from app.models import WhatsAppMessage
    m = WhatsAppMessage.query.filter_by(wamid="wamid.btn1").first()
    assert m.button_id == "book_now" and m.button_title == "احجز الآن"
    assert m.conversation_id == S["conv_new"]
    assert m.conversation.lead_id == S["lead_new"]
    return "button press saved on the right conversation/lead (actions: batch 3)"


@check("7. mocked send wamid + delivery statuses")
def _():
    from app.services.whatsapp_sync import send_cloud_template

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(
                {"messages": [{"id": "wamid.out1"}]}).encode()

    res = send_cloud_template(
        S["a"], "966511122233", "booking_confirmation",
        body_params=["أحمد", "اليوم"], opener=lambda: FakeResp())
    assert res["ok"] and res["wamid"] == "wamid.out1", res
    for status in ("delivered", "read", "sent"):
        r = _post_webhook(S["secret_a"], _payload(
            "111000111", statuses=[{"id": "wamid.out1",
                                    "status": status,
                                    "timestamp": "1766000200",
                                    "recipient_id": "966511122233"}]))
        assert r.status_code == 200
    from app.models import WhatsAppMessage
    m = WhatsAppMessage.query.filter_by(wamid="wamid.out1").first()
    assert m.status == "read", m.status  # late 'sent' must not downgrade
    # Failure status keeps Meta's error code.
    _post_webhook(S["secret_a"], _payload(
        "111000111", statuses=[{"id": "wamid.out1", "status": "failed",
                                "timestamp": "1766000300",
                                "errors": [{"code": 131047,
                                            "title": "Re-engagement"}]}]))
    from app import db
    db.session.refresh(m)
    assert m.status == "failed" and m.error_code == "131047"
    return "wamid recorded; delivered/read tracked; failure code kept"


@check("8. opt-out/opt-in keywords + send guard")
def _():
    _post_webhook(S["secret_a"], _payload(
        "111000111", messages=[_msg("966511122233", "wamid.opt1",
                                    "إيقاف")]))
    from app.models import WhatsAppConversation, WhatsAppOptLog
    log = WhatsAppOptLog.query.filter_by(
        company_id=S["a"], wa_id="966511122233").order_by(
        WhatsAppOptLog.id.desc()).first()
    assert log and log.action == "opt_out" and log.source == "keyword"
    conv = WhatsAppConversation.query.get(S["conv_new"])
    from app import db
    db.session.refresh(conv)
    assert conv.opt_out_at is not None
    from app.models import WhatsAppIntegration
    from app.services.whatsapp_foundation import send_guard
    cfg = db.session.get(WhatsAppIntegration, S["ia"])
    assert send_guard(S["a"], cfg, "966511122233") == "opted_out"
    _post_webhook(S["secret_a"], _payload(
        "111000111", messages=[_msg("966511122233", "wamid.opt2",
                                    "اشتراك")]))
    assert send_guard(S["a"], cfg, "966511122233") is None
    return "opt-out logged with source/time, sends refused, opt-in restores"


@check("9. secrets encrypted, masked, rotate/delete")
def _():
    from app import db
    from app.models import WhatsAppIntegration
    cfg = db.session.get(WhatsAppIntegration, S["ia"])
    assert cfg.access_token is None
    assert cfg.access_token_enc and TOKEN.encode() not in bytes(
        cfg.access_token_enc)
    assert cfg.get_access_token() == TOKEN
    assert cfg.get_app_secret() == APP_SECRET
    owner = _client(S["owner"], S["a"])
    r = owner.get("/settings/whatsapp/")
    assert r.status_code == 200, r.status_code
    html = r.get_data(as_text=True)
    assert TOKEN not in html and APP_SECRET not in html
    assert "••••••••" in html and "الخطوة ١" in html
    old_secret = cfg.webhook_secret
    r = owner.post(f"/settings/whatsapp/{S['ia']}/rotate",
                   data={"what": "webhook_secret", "confirm": "1"})
    assert r.status_code == 302
    db.session.refresh(cfg)
    assert cfg.webhook_secret != old_secret
    S["secret_a"] = cfg.webhook_secret
    r = owner.post(f"/settings/whatsapp/{S['ia']}/rotate",
                   data={"what": "access_token", "confirm": "1"})
    db.session.refresh(cfg)
    assert not cfg.has_access_token
    cfg.set_access_token(TOKEN)
    db.session.commit()
    return "ciphertext at rest, nothing secret rendered, rotate/delete work"


@check("10. permissions/registry/plans + settings gate + superadmin")
def _():
    from app.cli import PLAN_SEED
    from app.services.feature_registry import (
        get_module, module_for_endpoint, module_for_permission)
    from app.services.permissions import P
    from app.services.roles_seed import PERMISSION_CATALOG
    for code in ("whatsapp.view", "whatsapp.view_all",
                 "whatsapp.reply", "whatsapp.manage"):
        assert code in P and code in PERMISSION_CATALOG, code
    assert "sales_rep" in P["whatsapp.view"]
    assert "sales_rep" not in P["whatsapp.view_all"]
    assert get_module("whatsapp") is not None
    assert module_for_permission("whatsapp.manage") == "whatsapp"
    assert module_for_endpoint("settings_whatsapp.index") == "whatsapp"
    by_code = {p["code"]: p["modules"] for p in PLAN_SEED}
    assert "whatsapp" in by_code["growth"]
    assert "whatsapp" in by_code["pro"]
    assert "whatsapp" not in by_code["starter"]
    # Settings gate: viewer + sales_rep refused, owner allowed.
    for uid in (S["viewer"], S["rep"]):
        r = _client(uid, S["a"]).get("/settings/whatsapp/")
        assert r.status_code in (302, 403), r.status_code
    # Superadmin page + kill switch stops receiving.
    admin = _client(S["admin"])
    r = admin.get("/admin/whatsapp")
    assert r.status_code == 200 and "__WA_A__" in r.get_data(
        as_text=True)
    assert TOKEN not in r.get_data(as_text=True)
    admin.post(f"/admin/whatsapp/{S['a']}/toggle")
    r = _post_webhook(S["secret_a"], _payload(
        "111000111", messages=[_msg("966500011122", "wamid.kill1")]))
    assert r.get_json().get("skipped") == "superadmin_disabled"
    from app.models import WhatsAppConversation
    assert WhatsAppConversation.query.filter_by(
        wa_id="966500011122").first() is None
    admin.post(f"/admin/whatsapp/{S['a']}/toggle")
    return "P+catalog+registry+Growth/Pro; gate + kill switch enforced"


@check("11. blocked number + quality alert/fetch (mocked)")
def _():
    from app import db
    from app.models import (Lead, Notification, WhatsAppIntegration)
    from app.services.whatsapp_foundation import (
        block_number, fetch_number_quality, update_number_quality)
    block_number(S["a"], "966577788899", reason="سبام",
                 actor_id=S["owner"])
    db.session.commit()
    before = Notification.query.filter_by(company_id=S["a"]).count()
    _post_webhook(S["secret_a"], _payload(
        "111000111", messages=[_msg("966577788899", "wamid.block1",
                                    "رسالة سبام")]))
    assert Lead.query.filter_by(
        company_id=S["a"], phone="966577788899").first() is None
    assert Notification.query.filter_by(
        company_id=S["a"]).count() == before
    cfg = db.session.get(WhatsAppIntegration, S["ia"])
    update_number_quality(cfg, rating="RED", tier="TIER_1K",
                          source="audit")
    db.session.commit()
    bells = Notification.query.filter_by(
        company_id=S["a"], user_id=S["owner"]).all()
    assert any(str(b.kind).endswith("WHATSAPP_QUALITY")
               for b in bells)

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({
                "quality_rating": "GREEN",
                "messaging_limit_tier": "TIER_10K",
                "display_phone_number": "+966500000000"}).encode()

    fetch_number_quality(cfg, opener=lambda: FakeResp())
    db.session.refresh(cfg)
    assert cfg.quality_rating == "GREEN"
    assert cfg.messaging_limit_tier == "TIER_10K"
    return "blocked = silent; RED quality alerts; mocked fetch stores state"


@check("12. retention cleanup")
def _():
    from app import db
    from app.models import (WhatsAppConversation, WhatsAppMessage,
                            WhatsAppWebhookEvent)
    from app.services.whatsapp_foundation import cleanup_retention
    conv = WhatsAppConversation.query.get(S["conv_new"])
    conv.last_message_at = datetime.utcnow() - timedelta(days=800)
    db.session.add(WhatsAppWebhookEvent(
        company_id=S["a"], event_type="old", status="processed",
        created_at=datetime.utcnow() - timedelta(days=40)))
    db.session.commit()
    result = cleanup_retention()
    assert result["conversations"] >= 1 and result["events"] >= 1
    assert WhatsAppConversation.query.get(S["conv_new"]) is None
    assert WhatsAppMessage.query.filter_by(
        conversation_id=S["conv_new"]).count() == 0
    return f"old conversation/messages/events pruned: {result}"


def main():
    from app import create_app
    app = create_app()
    S["app"] = app
    passed = failed = 0
    with app.app_context():
        _setup()
        try:
            for label, fn in CHECKS:
                try:
                    detail = fn()
                    passed += 1
                    print(f"PASS {label} — {detail}")
                except Exception as e:
                    failed += 1
                    import traceback
                    traceback.print_exc()
                    print(f"FAIL {label} — {e}")
        finally:
            _teardown()
    print(f"\n{passed}/{passed + failed} checks passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
