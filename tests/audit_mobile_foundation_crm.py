#!/usr/bin/env python3
"""MARSOUD-MOBILE-FOUNDATION-CRM-01 audit.

Backend: /api/v1/customers list/detail/search, tenant isolation,
permission+plan access via can_access, /api/v1/me access map.
Mobile static: approved bottom-nav labels, CRM/more routes, no
design-preview in user UI, no emoji icons in live tree, developer
footer with documented placeholder link constant.
"""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import create_app, db  # noqa: E402

CHECKS = []
S = {}


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _setup():
    from app.models import Company, Customer, Plan, User, user_companies
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles_seed import ensure_roles_ready_for_company
    from tests._teardown import teardown_company, teardown_users
    for name in ("__MOBFOUND_A__", "__MOBFOUND_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("mobfound-%@x.test")
    plan = Plan.query.filter_by(code="__mobfound__").first()
    if not plan:
        plan = Plan(code="__mobfound__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["accounting", "sales", "crm", "contracts",
                      "whatsapp", "settings", "agent", "reports",
                      "hr", "inventory", "purchases"])
    db.session.flush()
    companies = []
    for name, sub in (("__MOBFOUND_A__", "mobfounda"),
                      ("__MOBFOUND_B__", "mobfoundb")):
        c = Company(name=name, base_currency="SAR", vat_rate=15,
                    subdomain=sub, plan_id=plan.id,
                    intended_plan_id=plan.id, timezone="Asia/Riyadh",
                    weekend_days="4,5",
                    subscription_started_at=datetime.utcnow(),
                    subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(c)
        db.session.flush()
        companies.append(c)
    a, b = companies

    def user(email, cid, role):
        u = User(email=email, full_name=email.split("@")[0],
                 is_active=True, email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        u.set_password("x-password-123")
        db.session.add(u)
        db.session.flush()
        db.session.execute(user_companies.insert().values(
            user_id=u.id, company_id=cid, role=role))
        return u

    owner = user("mobfound-owner@x.test", a.id, "owner")
    employee = user("mobfound-emp@x.test", a.id, "employee")
    cust_a = Customer(company_id=a.id, name="عميل ألفا",
                      contact_person="سارة", phone="0500000001",
                      whatsapp_username="alpha")
    cust_b = Customer(company_id=b.id, name="عميل بيتا",
                      phone="0500000002")
    db.session.add_all([cust_a, cust_b])
    db.session.commit()
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, cust_a=cust_a.id, cust_b=cust_b.id,
             owner_token=generate_token(owner, "mobfound-owner")[0],
             emp_token=generate_token(employee, "mobfound-emp")[0])


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for k in ("a", "b"):
        if S.get(k):
            teardown_company(S[k])
    teardown_users("mobfound-%@x.test")


def _get(path, token):
    return S["app"].test_client().get(
        path, headers={"Authorization": f"Bearer {token}"})


def _json(r):
    return json.loads(r.data.decode("utf-8"))


@check("1 customers list is company-scoped")
def c1():
    r = _get(f"/api/v1/customers?company_id={S['a']}", S["owner_token"])
    assert r.status_code == 200, r.data
    names = [c["name"] for c in _json(r)["customers"]]
    assert names == ["عميل ألفا"], names


@check("2 customer search + detail")
def c2():
    r = _get(f"/api/v1/customers?company_id={S['a']}&q=سارة",
             S["owner_token"])
    assert _json(r)["total"] == 1
    r = _get(f"/api/v1/customers/{S['cust_a']}?company_id={S['a']}",
             S["owner_token"])
    assert _json(r)["customer"]["whatsapp_username"] == "alpha"


@check("3 cross-tenant customer detail is 404")
def c3():
    r = _get(f"/api/v1/customers/{S['cust_b']}?company_id={S['a']}",
             S["owner_token"])
    assert r.status_code == 404, r.status_code


@check("4 employee without customers.view is denied")
def c4():
    r = _get(f"/api/v1/customers?company_id={S['a']}", S["emp_token"])
    assert r.status_code == 403, (r.status_code, r.data)


@check("5 /me access map drives mobile nav")
def c5():
    r = _get(f"/api/v1/me?company_id={S['a']}", S["owner_token"])
    access = _json(r)["access"]
    for key in ("customers", "whatsapp", "contracts", "invoices"):
        assert access[key]["allowed"] is True, (key, access)


@check("6 mobile static foundation")
def c6():
    live = "\n".join(
        p.read_text() for p in (ROOT / "mobile/lib").rglob("*.dart")
        if "features_new" not in str(p))
    assert "/design-preview" not in live
    assert "معاينة التصميم" not in live
    for label in ("الرئيسية", "واتساب", "العقود", "الفواتير", "المزيد"):
        assert label in live, label
    for route in ("'/crm'", "'/customers'", "'/more'"):
        assert route in live, route
    assert "تطوير " in live and "منصتي" in live
    assert "https://manasety.ai/business?utm_source=Marsoudapp" in live
    assert not re.search(r"emoji\s*:", live)
    emoji = [ch for ch in live if ord(ch) >= 0x1F300]
    assert not emoji, emoji[:10]


def main():
    app = create_app()
    S["app"] = app
    failures = []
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
        try:
            _setup()
            for label, fn in CHECKS:
                try:
                    fn()
                    print(f"✓ {label}")
                except Exception as e:  # noqa: BLE001
                    failures.append(label)
                    print(f"✗ {label}: {e}")
        finally:
            _teardown()
    print(f"{len(CHECKS)-len(failures)}/{len(CHECKS)} ✓")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
