#!/usr/bin/env python3
"""MARSOUD-WHATSAPP-STARTER-01 + MARSOUD-AI-FAB-HIDE-01
(Abdelhamid 2026-12-17).

Starter pack («الأساسيات الجاهزة»): one button seeds 8 Arabic DRAFT
templates (nothing sent, nothing submitted to Meta), quick replies,
DISABLED example automation rules, welcome/department routing
(filled only when empty, never switched on), disabled starter
knowledge and suggested tags. Idempotent on re-click, tenant
isolated, superadmin visibility + per-company kill switch, seed
dry-run writes nothing.

AI floating button: × hides it, the preference is stored per user
on the server (survives refresh/navigation/devices), restore from
the «ابن الشركة» page itself («إظهار زر «ابن الشركة» العائم»
on /agent/guide) — not فهيم أفندي (accountant) nor
عبدالغفور البرعي (analyst).

Checks:
  1. Dry-run reports the pack and writes nothing.
  2. Install seeds everything; templates DRAFT with title/usage/
     variable labels+examples/buttons; rules + knowledge disabled;
     welcome filled but not enabled.
  3. Re-install creates nothing twice (idempotent), never
     overwrites an approved/edited template.
  4. Tenant isolation: company B untouched; seeding B is separate.
  5. Button route + templates/settings screens render the pack,
     explainer and human statuses; empty states guide to it.
  6. Superadmin stats + kill switch blocks seeding, keeps content.
  7. Knowledge edit route (starter entries are editable).
  8. AI fab: hide persists server-side + rendered hidden, restore
     from /agent/guide banner, per-user isolation.
"""
import os
import sys
from datetime import datetime
from pathlib import Path

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []
S = {}


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _setup():
    from app import db
    from app.models import (Company, Plan, User, WhatsAppIntegration,
                            user_companies)
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    for name in ("__WA_STARTER_A__", "__WA_STARTER_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("wastarter-%@x.test")
    plan = Plan.query.filter_by(code="__wastarter__").first()
    if not plan:
        plan = Plan(code="__wastarter__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["accounting", "sales", "crm", "whatsapp",
                      "agent"])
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

    a = _company("__WA_STARTER_A__", "wastartera")
    b = _company("__WA_STARTER_B__", "wastarterb")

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

    owner = _user("wastarter-owner@x.test", a.id, "owner")
    other = _user("wastarter-other@x.test", a.id, "owner")
    bowner = _user("wastarter-bowner@x.test", b.id, "owner")
    admin = _user("wastarter-admin@x.test", superadmin=True)

    cfg = WhatsAppIntegration(
        company_id=a.id, label="مبيعات", is_default=True,
        is_cloud_enabled=True, phone_number_id="555000555",
        waba_id="waba-555", auto_create_lead=True)
    cfg.set_access_token("mock-token")
    cfg.set_app_secret("mock-secret")
    cfg.ensure_webhook_identity()
    db.session.add(cfg)
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, other=other.id,
             bowner=bowner.id, admin=admin.id, ia=cfg.id)


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for key in ("a", "b"):
        if S.get(key):
            teardown_company(S[key])
    teardown_users("wastarter-%@x.test")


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


def _counts(company_id):
    from app.models import (WhatsAppAiKnowledge,
                            WhatsAppAutomationRule,
                            WhatsAppQuickReply, WhatsAppTemplate)
    return {
        "templates": WhatsAppTemplate.query.filter_by(
            company_id=company_id).count(),
        "quick": WhatsAppQuickReply.query.filter_by(
            company_id=company_id).count(),
        "rules": WhatsAppAutomationRule.query.filter_by(
            company_id=company_id).count(),
        "knowledge": WhatsAppAiKnowledge.query.filter_by(
            company_id=company_id).count(),
    }


@check("dry-run reports pack, writes nothing")
def _dry():
    from app.models import WhatsAppIntegration
    from app.services.whatsapp_starter import install_starter_pack
    summary = install_starter_pack(
        S["a"], integration=WhatsAppIntegration.query.get(S["ia"]),
        dry_run=True)
    assert len(summary["templates_created"]) == 8, summary
    assert summary["rules_created"] == 6
    assert summary["welcome_filled"] is True
    assert _counts(S["a"]) == {"templates": 0, "quick": 0,
                               "rules": 0, "knowledge": 0}
    return "8 templates + 6 rules planned, zero rows written"


@check("install seeds drafts/disabled/welcome/tags, no Meta submit")
def _install():
    from app.models import (Company, WhatsAppAiKnowledge,
                            WhatsAppAutomationRule,
                            WhatsAppIntegration, WhatsAppTemplate)
    from app.services.whatsapp_starter import install_starter_pack
    summary = install_starter_pack(
        S["a"], integration=WhatsAppIntegration.query.get(S["ia"]),
        actor_id=S["owner"])
    assert len(summary["templates_created"]) == 8
    templates = WhatsAppTemplate.query.filter_by(
        company_id=S["a"]).all()
    assert len(templates) == 8
    for t in templates:
        assert t.status == "DRAFT", (t.name, t.status)
        assert t.source == "starter"
        assert t.title_ar and t.usage_ar, t.name
        assert t.buttons(), t.name
        assert "مسودة محلية" in t.status_label_ar
        for v in t.variables():
            assert v.get("label_ar") and v.get("example_ar"), t.name
    names = {t.name for t in templates}
    assert names == {
        "marsoud_welcome", "marsoud_lead_followup",
        "marsoud_invoice_reminder", "marsoud_payment_confirmed",
        "marsoud_renewal_reminder", "marsoud_appointment",
        "marsoud_satisfaction", "marsoud_out_of_hours"}, names
    rules = WhatsAppAutomationRule.query.filter_by(
        company_id=S["a"]).all()
    assert len(rules) == 6
    assert all(not r.is_enabled for r in rules), \
        "example rules must be disabled"
    knowledge = WhatsAppAiKnowledge.query.filter_by(
        company_id=S["a"]).all()
    assert len(knowledge) == 6
    assert all(not k.is_enabled for k in knowledge)
    cfg = WhatsAppIntegration.query.get(S["ia"])
    assert cfg.welcome_text and cfg.departments_json
    assert cfg.welcome_enabled is False, "never auto-enable"
    assert cfg.ooo_enabled is False
    company = Company.query.get(S["a"])
    assert company.whatsapp_starter_seeded_at is not None
    assert "شكوى" in company.whatsapp_suggested_tags()
    return "8 DRAFT templates, 6 disabled rules, 6 disabled Q&A"


@check("re-install idempotent, never overwrites approved template")
def _again():
    from app import db
    from app.models import WhatsAppIntegration, WhatsAppTemplate
    from app.services.whatsapp_starter import install_starter_pack
    tpl = WhatsAppTemplate.query.filter_by(
        company_id=S["a"], name="marsoud_welcome").first()
    tpl.status = "APPROVED"  # company submitted + Meta approved
    db.session.commit()
    before = _counts(S["a"])
    summary = install_starter_pack(
        S["a"], integration=WhatsAppIntegration.query.get(S["ia"]),
        actor_id=S["owner"])
    assert summary["templates_created"] == []
    assert len(summary["templates_skipped"]) == 8
    assert summary["quick_replies_created"] == 0
    assert summary["rules_created"] == 0
    assert summary["knowledge_created"] == 0
    assert summary["tags_added"] == []
    assert _counts(S["a"]) == before
    tpl = WhatsAppTemplate.query.filter_by(
        company_id=S["a"], name="marsoud_welcome").first()
    assert tpl.status == "APPROVED", "approved template untouched"
    return "second click adds nothing, APPROVED preserved"


@check("tenant isolation between companies")
def _isolation():
    assert _counts(S["b"]) == {"templates": 0, "quick": 0,
                               "rules": 0, "knowledge": 0}
    from app.services.whatsapp_starter import install_starter_pack
    # Company B has no number yet: drafts seed without integration.
    summary = install_starter_pack(S["b"], actor_id=S["bowner"])
    assert len(summary["templates_created"]) == 8
    assert _counts(S["b"])["templates"] == 8
    assert _counts(S["a"])["templates"] == 8
    return "B seeded separately (no number needed), A unchanged"


@check("button route + screens explain pack and statuses")
def _screens():
    client = _client(S["owner"], S["a"])
    html = client.get("/whatsapp/templates").get_data(as_text=True)
    assert "إضافة الأساسيات الجاهزة" in html
    assert "لن يُرسل أي شيء" in html
    assert "مهلة الـ24 ساعة" in html
    assert "متى تستخدمه" in html
    assert "مسودة محلية" in html
    assert "ترحيب بعميل جديد" in html
    r = client.post("/whatsapp/starter-pack")
    assert r.status_code == 302
    assert _counts(S["a"])["templates"] == 8  # still no duplicates
    html = client.get("/whatsapp/settings").get_data(as_text=True)
    assert "إضافة الأساسيات الجاهزة" in html
    assert "وسوم المحادثات" in html
    html = client.get("/whatsapp/automation").get_data(as_text=True)
    assert "مثال من الأساسيات الجاهزة" in html
    html = client.get("/whatsapp/ai").get_data(as_text=True)
    assert "من الأساسيات الجاهزة" in html
    return "templates/settings/automation/ai screens guide clearly"


@check("knowledge starter entry editable via route")
def _knowledge_edit():
    from app.models import WhatsAppAiKnowledge
    row = WhatsAppAiKnowledge.query.filter_by(
        company_id=S["a"], source="starter").first()
    client = _client(S["owner"], S["a"])
    r = client.post(f"/whatsapp/ai/knowledge/{row.id}/edit",
                    data={"title": row.title,
                          "body": "رد شركتنا الحقيقي."})
    assert r.status_code in (200, 302), r.status_code
    row = WhatsAppAiKnowledge.query.get(row.id)
    assert row.body == "رد شركتنا الحقيقي."
    assert row.is_enabled is False
    return "edited, stays disabled until switched on"


@check("superadmin stats + kill switch blocks seeding only")
def _superadmin():
    from app import db
    from app.models import Company
    from app.services.whatsapp_foundation import WhatsAppError
    from app.services.whatsapp_starter import (
        install_starter_pack, superadmin_starter_stats)
    stats = superadmin_starter_stats()
    ids = {r["company_id"] for r in stats["rows"]}
    assert S["a"] in ids and S["b"] in ids
    html = _client(S["admin"]).get(
        "/admin/whatsapp").get_data(as_text=True)
    assert "حزمة الأساسيات الجاهزة" in html
    r = _client(S["admin"]).post(
        f"/admin/whatsapp/{S['a']}/starter-toggle")
    assert r.status_code == 302
    assert Company.query.get(
        S["a"]).whatsapp_starter_superadmin_disabled is True
    try:
        install_starter_pack(S["a"], actor_id=S["owner"])
        raise AssertionError("seeding allowed while disabled")
    except WhatsAppError:
        pass
    assert _counts(S["a"])["templates"] == 8  # content stays
    _client(S["admin"]).post(
        f"/admin/whatsapp/{S['a']}/starter-toggle")
    assert Company.query.get(
        S["a"]).whatsapp_starter_superadmin_disabled is False
    db.session.commit()
    return "cross-company counts visible; kill switch works"


@check("AI fab hide persists per user, restore from guide page")
def _fab():
    from app.models import User
    client = _client(S["owner"], S["a"])
    html = client.get("/whatsapp/templates").get_data(as_text=True)
    assert 'id="mrsGuideFabHide"' in html
    assert 'id="mrsGuideFabWrap"' in html
    assert "display:none" not in html.split(
        'id="mrsGuideFabWrap"')[1][:80]
    r = client.post("/agent/guide/fab-preference",
                    json={"hidden": True})
    assert r.status_code == 200 and r.get_json()["hidden"] is True
    assert User.query.get(S["owner"]).ai_guide_fab_hidden is True
    assert User.query.get(S["other"]).ai_guide_fab_hidden is False
    # Refresh/navigation: server renders it hidden.
    html = _client(S["owner"], S["a"]).get(
        "/whatsapp/templates").get_data(as_text=True)
    assert "display:none" in html.split(
        'id="mrsGuideFabWrap"')[1][:80]
    # Other user still sees it.
    html = _client(S["other"], S["a"]).get(
        "/whatsapp/templates").get_data(as_text=True)
    assert "display:none" not in html.split(
        'id="mrsGuideFabWrap"')[1][:80]
    # Restore from the assistant's own page.
    html = _client(S["owner"], S["a"]).get(
        "/agent/guide").get_data(as_text=True)
    assert "إظهار زر «ابن الشركة» العائم" in html
    r = _client(S["owner"], S["a"]).post(
        "/agent/guide/fab-preference", data={"hidden": "0"})
    assert r.status_code == 302
    assert User.query.get(S["owner"]).ai_guide_fab_hidden is False
    html = _client(S["owner"], S["a"]).get(
        "/agent/guide").get_data(as_text=True)
    assert "إظهار زر «ابن الشركة» العائم" not in html
    return "× hides server-side per user; guide page restores"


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
