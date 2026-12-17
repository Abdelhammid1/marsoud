#!/usr/bin/env python3
"""MARSOUD-WHATSAPP-EXTERNAL-01 (Abdelhamid 2026-12-17) — batch 5:
external systems + embeddable widget. Mocked Graph API + mocked
webhook receiver only; nothing is ever sent for real.

Checks:
  1. Register system + scoped keys: hash-only storage, key shown
     once, wrong-scope key refused (read≠send≠events), invalid /
     revoked / rotated keys refused.
  2. Start conversation + send from the external system: identity
     linked to lead/conversation, source tag, number routing by
     source_system, approved template outside the window, text
     inside it, message source="external".
  3. Outbound webhook: HMAC-signed, button click + reply events,
     failure → ledger + retry delivers, replay never duplicates.
  4. Widget: short-lived signed token, frame-ancestors restricted
     to registered domains, reply from inside the widget; expired
     / tampered / other-company tokens refused.
  5. Source tag + identity visible in inbox/API; rate limit 429.
  6. Tenant isolation: another company's/system's key cannot read
     or send; cross-company lead link refused.
  7. Company + platform kill switches, settings UI, superadmin
     systems/keys/events + toggle, registry, nav ≤6.
"""
import hashlib
import hmac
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
GRAPH_CALLS = []
HOOK_CALLS = []
HOOK_FAIL = {"on": False}


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def fake_graph(method, url, payload, token):
    GRAPH_CALLS.append((method, url, payload))
    if url.endswith("/messages"):
        return {"messages": [{"id": f"wamid.ext{len(GRAPH_CALLS)}"}]}
    return {}


def fake_hook(url, raw_body, headers):
    HOOK_CALLS.append((url, raw_body, headers))
    if HOOK_FAIL["on"]:
        raise RuntimeError("receiver down (mock)")
    return 200


def _setup():
    from app import db
    from app.models import (Company, Lead, Plan, User,
                            WhatsAppIntegration, WhatsAppTemplate,
                            user_companies)
    from app.services import whatsapp_external as ext
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    ext.GRAPH_OPENER = fake_graph
    ext.WEBHOOK_OPENER = fake_hook
    for name in ("__WA5_A__", "__WA5_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("wa5-%@x.test")
    plan = Plan.query.filter_by(code="__wa5__").first()
    if not plan:
        plan = Plan(code="__wa5__", name="P", name_ar="P",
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

    a = _company("__WA5_A__", "wa5a")
    b = _company("__WA5_B__", "wa5b")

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

    owner = _user("wa5-owner@x.test", a.id, "owner")
    rep = _user("wa5-rep@x.test", a.id, "sales_rep")
    bowner = _user("wa5-bowner@x.test", b.id, "owner")
    admin = _user("wa5-admin@x.test", superadmin=True)

    def _integration(company_id, phone_id, source, default=False,
                     assignee=None):
        cfg = WhatsAppIntegration(
            company_id=company_id, label=f"رقم {source}",
            is_default=default, is_cloud_enabled=True,
            phone_number_id=phone_id, waba_id=f"waba-{phone_id}",
            source_system=source, auto_create_lead=True,
            max_per_minute=600, work_start="09:00",
            work_end="18:00", default_assignee_id=assignee)
        cfg.set_access_token("mock-token")
        cfg.set_app_secret("mock-secret")
        cfg.ensure_webhook_identity()
        db.session.add(cfg)
        db.session.flush()
        return cfg

    ia_main = _integration(a.id, "555100555", "marsoud",
                           default=True, assignee=rep.id)
    ia_shop = _integration(a.id, "555200555", "shop",
                           assignee=rep.id)
    ib = _integration(b.id, "666100666", "marsoud", default=True,
                      assignee=bowner.id)
    lead = Lead(company_id=a.id, client_name="عميل المتجر",
                phone="0555000222", service_needed="طلب",
                source="WHATSAPP", assigned_to_id=rep.id)
    lead_b = Lead(company_id=b.id, client_name="ليد بيتا",
                  phone="0555000333", service_needed="طلب",
                  source="WHATSAPP", assigned_to_id=bowner.id)
    db.session.add_all([lead, lead_b])
    db.session.flush()
    template = WhatsAppTemplate(
        company_id=a.id, integration_id=ia_shop.id,
        name="order_ready", language="ar", category="UTILITY",
        status="APPROVED",
        components_json=json.dumps(
            [{"type": "BODY",
              "text": "أهلًا {{1}}، طلبك {{2}} جاهز."}],
            ensure_ascii=False),
        variables_json=json.dumps(
            [{"index": 1, "label_ar": "الاسم"},
             {"index": 2, "label_ar": "رقم الطلب"}],
            ensure_ascii=False))
    db.session.add(template)
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, rep=rep.id,
             bowner=bowner.id, admin=admin.id, ia_main=ia_main.id,
             ia_shop=ia_shop.id, ib=ib.id, lead=lead.id,
             lead_b=lead_b.id, template=template.id)


def _teardown():
    from app.services import whatsapp_external as ext
    ext.GRAPH_OPENER = None
    ext.WEBHOOK_OPENER = None
    from tests._teardown import teardown_company, teardown_users
    for key in ("a", "b"):
        if S.get(key):
            teardown_company(S[key])
    teardown_users("wa5-%@x.test")


def _client(uid=None, cid=None):
    from flask import g as _g
    for k in ("_login_user", "active_company", "user_companies",
              "impersonating", "_marsoud_perm_cache"):
        _g.pop(k, None)
    c = S["app"].test_client()
    if uid:
        with c.session_transaction() as s:
            s["_user_id"] = str(uid)
            s["_fresh"] = True
            if cid:
                s["active_company_id"] = cid
    return c


def _get(model, row_id):
    from app import db
    return db.session.get(model, row_id)


def _api(raw_key=None):
    c = S["app"].test_client()
    headers = {}
    if raw_key:
        headers["Authorization"] = f"Bearer {raw_key}"
    return c, headers


@check("1. register system + scoped hash-only keys; wrong scope refused")
def _():
    from app.models import WhatsAppExternalApiKey
    from app.services import whatsapp_external as ext
    system, secret = ext.create_system(
        S["a"], "متجر ألفا", source_key="shop",
        webhook_url="https://shop.example/marsoud/events",
        allowed_origins="https://shop.example",
        actor_id=S["owner"])
    S["system"] = system.id
    S["secret"] = secret
    assert secret.startswith("whsec_")
    assert system.get_webhook_secret() == secret
    assert secret not in str(system.webhook_secret_enc)
    read_row, read_raw = ext.create_api_key(
        system, "قراءة", ["whatsapp:read"], actor_id=S["owner"])
    send_row, send_raw = ext.create_api_key(
        system, "إرسال وأحداث",
        ["whatsapp:send", "whatsapp:events", "whatsapp:read"],
        actor_id=S["owner"])
    S.update(read_raw=read_raw, send_raw=send_raw,
             read_key=read_row.id, send_key=send_row.id)
    # Hash only: raw key nowhere in the row.
    stored = _get(WhatsAppExternalApiKey, send_row.id)
    assert stored.key_hash == hashlib.sha256(
        send_raw.encode()).hexdigest()
    assert send_raw not in (stored.key_hash + stored.key_prefix
                            + stored.scopes)
    # Wrong scope: read key cannot send/start.
    c, h = _api(read_raw)
    r = c.post("/api/whatsapp/external/conversations",
               json={"phone": "966555000222"}, headers=h)
    assert r.status_code == 403, r.get_data(as_text=True)
    assert r.get_json()["error"]["code"] == "missing_scope"
    # Invalid + missing keys.
    c, h = _api("wax_not-a-real-key")
    assert c.get("/api/whatsapp/external/conversations",
                 headers=h).status_code == 401
    assert _api()[0].get(
        "/api/whatsapp/external/conversations").status_code == 401
    # Rotation: old dies, new works. Revoke: dead.
    tmp_row, tmp_raw = ext.create_api_key(
        system, "مؤقت", ["whatsapp:read"], actor_id=S["owner"])
    new_row, new_raw = ext.rotate_api_key(tmp_row,
                                          actor_id=S["owner"])
    c, h = _api(tmp_raw)
    assert c.get("/api/whatsapp/external/conversations",
                 headers=h).status_code == 401
    c, h = _api(new_raw)
    assert c.get("/api/whatsapp/external/conversations",
                 headers=h).status_code == 200
    ext.revoke_api_key(new_row, actor_id=S["owner"])
    assert c.get("/api/whatsapp/external/conversations",
                 headers=h).status_code == 401
    return "hash-only/scopes/rotate/revoke"


@check("2. start + identity + source tag + routing; template/text send")
def _():
    from app.models import (WhatsAppConversation,
                            WhatsAppExternalIdentity,
                            WhatsAppMessage)
    c, h = _api(S["send_raw"])
    r = c.post("/api/whatsapp/external/conversations", json={
        "phone": "0555000222", "external_customer_id": "cust-123",
        "name": "عميل المتجر"}, headers=h)
    assert r.status_code == 201, r.get_data(as_text=True)
    conv_id = r.get_json()["conversation"]["id"]
    S["conv"] = conv_id
    conv = _get(WhatsAppConversation, conv_id)
    # Routed to the shop number, tagged, linked to the lead.
    assert conv.integration_id == S["ia_shop"], conv.integration_id
    assert conv.external_system_id == S["system"]
    assert conv.external_customer_id == "cust-123"
    assert conv.source_label == "نظام خارجي: متجر ألفا"
    assert conv.lead_id == S["lead"]
    identity = WhatsAppExternalIdentity.query.filter_by(
        system_id=S["system"],
        external_customer_id="cust-123").first()
    assert identity and identity.conversation_id == conv_id
    assert identity.lead_id == S["lead"]
    # Template outside the 24h window (customer never wrote).
    r = c.post(f"/api/whatsapp/external/conversations/{conv_id}"
               "/template", json={
                   "template_name": "order_ready",
                   "params": ["عميل المتجر", "A-1"]}, headers=h)
    assert r.status_code == 201, r.get_data(as_text=True)
    msg = _get(WhatsAppMessage, r.get_json()["message"]["id"])
    assert msg.source == "external"
    assert msg.external_system_id == S["system"]
    assert msg.status == "sent" and msg.wamid
    assert "A-1" in (msg.body or "")
    # Text outside the window is refused with a human reason.
    r = c.post(f"/api/whatsapp/external/conversations/{conv_id}"
               "/messages", json={"body": "نص حر"}, headers=h)
    assert r.status_code == 400
    # Customer replies (opens the window) → text send works.
    conv.last_inbound_at = datetime.utcnow()
    from app import db
    db.session.commit()
    r = c.post(f"/api/whatsapp/external/conversations/{conv_id}"
               "/messages", json={"body": "طلبك في الطريق"},
               headers=h)
    assert r.status_code == 201, r.get_data(as_text=True)
    # Read back own conversations only, with identity filter.
    r = c.get("/api/whatsapp/external/conversations"
              "?external_customer_id=cust-123", headers=h)
    rows = r.get_json()["conversations"]
    assert [row["id"] for row in rows] == [conv_id]
    assert rows[0]["source"] == "نظام خارجي: متجر ألفا"
    r = c.get(f"/api/whatsapp/external/conversations/{conv_id}",
              headers=h)
    assert len(r.get_json()["conversation"]["messages"]) >= 2
    return "identity/tag/routing/template+text"


@check("3. signed outbound webhook (button+reply) + retry + dedupe")
def _():
    from app import db
    from app.models import (WhatsAppExternalEvent,
                            WhatsAppIntegration)
    from app.services import whatsapp_external as ext
    from app.services.whatsapp_foundation import process_payload
    integration = _get(WhatsAppIntegration, S["ia_shop"])
    HOOK_CALLS.clear()
    payload = {"entry": [{"changes": [{"field": "messages",
                "value": {
                    "metadata": {"phone_number_id": "555200555"},
                    "contacts": [{"wa_id": "966555000222",
                                  "profile": {"name": "عميل"}}],
                    "messages": [{
                        "from": "966555000222", "id": "wamid.btn1",
                        "timestamp": str(int(datetime.utcnow()
                                             .timestamp())),
                        "type": "interactive",
                        "interactive": {"type": "button_reply",
                                        "button_reply": {
                                            "id": "accept:order:1",
                                            "title": "أوافق"}}}]}}]}]}
    process_payload(integration, payload)
    assert HOOK_CALLS, "button event must reach the external system"
    url, raw, headers = HOOK_CALLS[-1]
    assert url == "https://shop.example/marsoud/events"
    expected = "sha256=" + hmac.new(
        S["secret"].encode(), raw, hashlib.sha256).hexdigest()
    assert hmac.compare_digest(
        expected, headers["X-Marsoud-Signature"])
    body = json.loads(raw.decode())
    assert body["event"] == "button.clicked"
    assert body["data"]["message"]["button_id"] == "accept:order:1"
    assert body["data"]["conversation"][
        "external_customer_id"] == "cust-123"
    event = WhatsAppExternalEvent.query.filter_by(
        system_id=S["system"], event_type="button.clicked").first()
    assert event and event.status == "sent" and event.attempts == 1
    # Replay: no duplicate event, no second delivery.
    calls_before = len(HOOK_CALLS)
    process_payload(integration, payload)
    assert len(HOOK_CALLS) == calls_before
    assert WhatsAppExternalEvent.query.filter_by(
        system_id=S["system"],
        event_type="button.clicked").count() == 1
    # Failure → ledger failed with retry time → cron retry delivers.
    HOOK_FAIL["on"] = True
    payload2 = json.loads(json.dumps(payload))
    msg = payload2["entry"][0]["changes"][0]["value"]["messages"][0]
    msg["id"] = "wamid.txt1"
    msg["type"] = "text"
    msg.pop("interactive")
    msg["text"] = {"body": "شكرًا، وصلني الطلب"}
    process_payload(integration, payload2)
    failed = WhatsAppExternalEvent.query.filter_by(
        system_id=S["system"],
        event_type="message.received").first()
    assert failed and failed.status == "failed"
    assert failed.next_attempt_at is not None
    HOOK_FAIL["on"] = False
    stats = ext.process_due_events(
        now=datetime.utcnow() + timedelta(hours=2))
    assert stats["sent"] >= 1
    db.session.expire_all()
    assert _get(WhatsAppExternalEvent, failed.id).status == "sent"
    return "HMAC/button+reply/retry/dedupe"


@check("4. widget token: framing, reply, expired/tampered/other-tenant")
def _():
    from app.models import User, WhatsAppExternalSystem
    from app.services import whatsapp_external as ext
    c, h = _api(S["send_raw"])
    r = c.post("/api/whatsapp/external/widget-token",
               json={"email": "wa5-rep@x.test", "minutes": 15},
               headers=h)
    assert r.status_code == 200, r.get_data(as_text=True)
    token = r.get_json()["token"]
    S["widget_token"] = token
    plain = S["app"].test_client()
    r = plain.get(f"/whatsapp/widget?token={token}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "عميل المتجر" in html and "متجر ألفا" in html
    csp = r.headers.get("Content-Security-Policy", "")
    assert "frame-ancestors" in csp
    assert "https://shop.example" in csp, csp
    assert "X-Frame-Options" not in r.headers
    # Reply from inside the widget (no Marsoud login).
    r = plain.post(f"/whatsapp/widget/{S['conv']}/reply",
                   data={"token": token, "body": "رد من الودجت"},
                   headers={"X-Requested-With": "fetch"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["message"]["source"] == "external"
    # Expired token refused.
    system = _get(WhatsAppExternalSystem, S["system"])
    rep = _get(User, S["rep"])
    old_token, _exp = ext.mint_widget_token(
        system, rep, minutes=15,
        now=datetime.utcnow() - timedelta(hours=2))
    r = plain.get(f"/whatsapp/widget?token={old_token}")
    assert r.status_code == 401
    assert "انتهت صلاحية" in r.get_data(as_text=True)
    # Tampered token refused.
    r = plain.get(f"/whatsapp/widget?token={token[:-4]}AAAA")
    assert r.status_code == 401
    # Other company's employee cannot be minted a token here.
    r = c.post("/api/whatsapp/external/widget-token",
               json={"email": "wa5-bowner@x.test"}, headers=h)
    assert r.status_code == 404
    # A token for company B's system cannot open A's conversation.
    system_b, _secret_b = ext.create_system(
        S["b"], "نظام بيتا", source_key="beta",
        actor_id=S["bowner"])
    S["system_b"] = system_b.id
    _row_b, raw_b = ext.create_api_key(
        system_b, "بيتا", ["whatsapp:read", "whatsapp:send"],
        actor_id=S["bowner"])
    S["raw_b"] = raw_b
    cb, hb = _api(raw_b)
    r = cb.post("/api/whatsapp/external/widget-token",
                json={"email": "wa5-bowner@x.test"}, headers=hb)
    token_b = r.get_json()["token"]
    r = plain.get(f"/whatsapp/widget/{S['conv']}?token={token_b}")
    assert r.status_code == 404
    assert "عميل المتجر" not in r.get_data(as_text=True)
    return "widget framing/reply/expiry/tenant"


@check("5. rate limit + audit trail of API calls")
def _():
    from app.models import WhatsAppExternalApiCall
    from app.services import whatsapp_external as ext
    system, _secret = ext.create_system(
        S["a"], "نظام محدود", source_key="limited",
        rate_limit_per_minute=3, actor_id=S["owner"])
    _row, raw = ext.create_api_key(
        system, "محدود", ["whatsapp:read"], actor_id=S["owner"])
    c, h = _api(raw)
    codes = [c.get("/api/whatsapp/external/conversations",
                   headers=h).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200], codes
    assert 429 in codes[3:], codes
    calls = WhatsAppExternalApiCall.query.filter_by(
        system_id=system.id).count()
    assert calls >= 4
    return f"429 after cap, {calls} calls audited"


@check("6. tenant isolation across companies and systems")
def _():
    # B's key cannot read/send in A's conversation.
    cb, hb = _api(S["raw_b"])
    r = cb.get(f"/api/whatsapp/external/conversations/{S['conv']}",
               headers=hb)
    assert r.status_code == 404
    r = cb.post(f"/api/whatsapp/external/conversations/{S['conv']}"
                "/messages", json={"body": "اختراق"}, headers=hb)
    assert r.status_code == 404
    r = cb.get("/api/whatsapp/external/conversations", headers=hb)
    assert r.get_json()["conversations"] == []
    # Cross-company lead link refused.
    ca, ha = _api(S["send_raw"])
    r = ca.post("/api/whatsapp/external/identity", json={
        "external_customer_id": "cust-x", "lead_id": S["lead_b"]},
        headers=ha)
    assert r.status_code == 404
    return "cross-company read/send/link refused"


@check("7. switches, settings UI, superadmin, registry, nav ≤6")
def _():
    from app import db
    from app.models import Company
    # Settings UI shows own system + one-time key flow + events.
    owner_client = _client(S["owner"], S["a"])
    html = owner_client.get("/whatsapp/external") \
        .get_data(as_text=True)
    assert "الأنظمة الخارجية والودجت" in html
    assert "متجر ألفا" in html and "نظام بيتا" not in html
    assert "آخر الأحداث" in html and "button.clicked" in html
    r = owner_client.post(
        f"/whatsapp/external/systems/{S['system']}/keys",
        data={"name": "مفتاح واجهة", "scopes": ["whatsapp:read"]})
    assert r.status_code == 302
    html = owner_client.get("/whatsapp/external") \
        .get_data(as_text=True)
    assert "انسخه الآن" in html and "wax_" in html
    html = owner_client.get("/whatsapp/external") \
        .get_data(as_text=True)
    assert "انسخه الآن" not in html, "key must show exactly once"
    # Company switch stops the API; manual inbox still loads.
    owner_client.post("/whatsapp/external/company-toggle")
    c, h = _api(S["send_raw"])
    assert c.get("/api/whatsapp/external/conversations",
                 headers=h).status_code == 403
    assert owner_client.get("/whatsapp/").status_code == 200
    owner_client.post("/whatsapp/external/company-toggle")
    assert c.get("/api/whatsapp/external/conversations",
                 headers=h).status_code == 200
    # Superadmin: systems/keys/events visible + platform kill.
    admin_client = _client(S["admin"])
    html = admin_client.get("/admin/whatsapp").get_data(as_text=True)
    assert "الأنظمة الخارجية والودجت (كل الشركات)" in html
    assert "مفاتيح تعمل" in html
    r = admin_client.post(f"/admin/whatsapp/{S['a']}/external-toggle")
    assert r.status_code == 302
    assert _get(Company, S["a"]).\
        whatsapp_external_superadmin_disabled is True
    assert c.get("/api/whatsapp/external/conversations",
                 headers=h).status_code == 403
    plain = S["app"].test_client()
    r = plain.get(f"/whatsapp/widget?token={S['widget_token']}")
    assert r.status_code == 403
    admin_client.post(f"/admin/whatsapp/{S['a']}/external-toggle")
    assert _get(Company, S["a"]).\
        whatsapp_external_superadmin_disabled is False
    assert c.get("/api/whatsapp/external/conversations",
                 headers=h).status_code == 200
    db.session.commit()
    # Registry + nav ≤6 (no new sidebar link).
    from app.services.feature_registry import _FEATURES, _MODULES
    assert any(f.code == "whatsapp_external" for f in _FEATURES)
    assert any("whatsapp_external" in m.blueprint_prefixes
               and "whatsapp_external_api" in m.blueprint_prefixes
               for m in _MODULES if m.code == "whatsapp")
    base = (ROOT / "app/templates/base.html").read_text(
        encoding="utf-8")
    crm_section = base.split("إدارة علاقات العملاء")[1] \
        .split("إدارة العمل")[0]
    import re as _re
    links = _re.findall(r"\('[a-z_]+\.[a-z_]+',", crm_section)
    assert len(links) <= 6, links
    return "switches/UI/superadmin/registry/nav ≤6"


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
