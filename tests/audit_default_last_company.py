#!/usr/bin/env python3
"""MARSOUD-DEFAULT-LAST-COMPANY-01 (Abdelhamid 2026-12-19).

Per-user «شركة افتراضية» + last-opened company, synced web +
mobile. Entry order: last → default → first.

Self-contained: runs on a throwaway SQLite DB (never the
environment DB), seeds its own users/companies, and checks:

  1. service order: none→first, default→default, last wins
  2. stale cleanup: left company / suspended default cleared
  3. validation: non-member + suspended refused, user isolation
  4. web: login opens on entry, switch updates last on server,
     set/clear default, refused switch keeps session company
  5. API: login payload (entry/default/last), preference
     endpoints, /me + /me/companies, entry resolution without
     ?company_id=, explicit suspended company → 403
  6. superadmin: user page shows default/last, reset clears
  7. migration p150: chain + idempotent upgrade/downgrade
  8. static: mobile switch reports last, star UI, pending
     offline report, restore sync; web star form in base.html
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="marsoud-pref-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"

from app import create_app, db  # noqa: E402

app = create_app()
app.config["TESTING"] = True

CHECKS = []


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


S = {}


def setup():
    with app.app_context():
        db.create_all()
        from app.models import Company, Plan, User
        from app.models.user import user_companies

        plan = Plan(code="__pref__", name="Pref", name_ar="Pref",
                    allowed_subitems=None)
        db.session.add(plan)
        db.session.flush()

        def company(name, status="ACTIVE"):
            c = Company(
                name=name, base_currency="SAR",
                subdomain=name.lower().replace(" ", "-"),
                status=status, plan_id=plan.id,
                intended_plan_id=plan.id,
                subscription_started_at=datetime.utcnow(),
                subscription_expires_at=datetime.utcnow()
                + timedelta(days=365),
                subscription_frequency="MONTHLY")
            db.session.add(c)
            db.session.flush()
            return c

        def user(email, companies, superadmin=False):
            u = User(email=email, full_name=email, is_active=True,
                     status="ACTIVE", is_superadmin=superadmin,
                     email_verified_at=datetime.utcnow())
            u.set_password("Pref-Audit-123")
            db.session.add(u)
            db.session.flush()
            for c in companies:
                db.session.execute(user_companies.insert().values(
                    user_id=u.id, company_id=c.id, role="owner"))
            db.session.flush()
            return u

        a = company("Pref Alpha")
        b = company("Pref Beta")
        c = company("Pref Gamma")
        suspended = company("Pref Suspended", status="SUSPENDED")
        outsider = company("Pref Outsider")
        u1 = user("pref1@x.test", [a, b, c, suspended])
        u2 = user("pref2@x.test", [a, b])
        sa = user("pref-sa@x.test", [a], superadmin=True)
        db.session.commit()
        S.update(a=a.id, b=b.id, c=c.id, suspended=suspended.id,
                 outsider=outsider.id, u1=u1.id, u2=u2.id, sa=sa.id)


def fresh_user(uid):
    from app.models import User
    db.session.expire_all()
    return db.session.get(User, uid)


@check("1 service order: first → default → last wins")
def _():
    from app.services.company_preference import (
        record_last_company, resolve_entry_company,
        set_default_company)
    u = fresh_user(S["u1"])
    assert resolve_entry_company(u).id == S["a"]
    assert set_default_company(u, S["b"])
    assert resolve_entry_company(u).id == S["b"]
    assert record_last_company(u, S["c"])
    assert resolve_entry_company(u).id == S["c"], "last must win"
    db.session.commit()


@check("2 stale cleanup: left/suspended values cleared")
def _():
    from app.services.company_preference import resolve_entry_company
    u = fresh_user(S["u1"])
    u.last_company_id = S["outsider"]       # not a member anymore
    u.default_company_id = S["suspended"]   # suspended
    db.session.commit()
    entry = resolve_entry_company(u)
    assert entry.id == S["a"]
    u = fresh_user(S["u1"])
    assert u.last_company_id is None
    assert u.default_company_id is None


@check("3 validation + isolation between users")
def _():
    from app.services.company_preference import (
        record_last_company, set_default_company)
    u1, u2 = fresh_user(S["u1"]), fresh_user(S["u2"])
    assert not record_last_company(u1, S["outsider"])
    assert not record_last_company(u1, S["suspended"])
    assert not set_default_company(u1, S["outsider"])
    assert not set_default_company(u1, S["suspended"])
    assert set_default_company(u1, S["b"])
    assert record_last_company(u1, S["c"])
    u2 = fresh_user(S["u2"])
    assert u2.default_company_id is None
    assert u2.last_company_id is None, "preference leaked across users"


@check("4 web login/switch/default")
def _():
    from app.services.url_ids import encode_id
    client = app.test_client()
    r = client.post("/login", data={
        "email": "pref1@x.test", "password": "Pref-Audit-123"})
    assert r.status_code == 302, r.status_code
    with client.session_transaction() as sess:
        assert sess.get("active_company_id") == S["c"], \
            "login must open on last company"
    # Switch to Beta → last updates on the server immediately.
    r = client.get(f"/switch-company/{encode_id(S['b'])}")
    assert r.status_code == 302
    assert fresh_user(S["u1"]).last_company_id == S["b"]
    # Refused switches: suspended + non-member keep the session.
    client.get(f"/switch-company/{encode_id(S['suspended'])}")
    client.get(f"/switch-company/{encode_id(S['outsider'])}")
    with client.session_transaction() as sess:
        assert sess.get("active_company_id") == S["b"]
    assert fresh_user(S["u1"]).last_company_id == S["b"]
    # Set + clear the default from the switcher form.
    r = client.post(f"/default-company/{encode_id(S['a'])}")
    assert r.status_code == 302
    assert fresh_user(S["u1"]).default_company_id == S["a"]
    r = client.post(f"/default-company/{encode_id(S['a'])}",
                    data={"clear": "1"})
    assert r.status_code == 302
    assert fresh_user(S["u1"]).default_company_id is None
    # Non-member default refused.
    client.post(f"/default-company/{encode_id(S['outsider'])}")
    assert fresh_user(S["u1"]).default_company_id is None
    # Restore default=Alpha, last=Beta for the API checks.
    u = fresh_user(S["u1"])
    u.default_company_id = S["a"]
    db.session.commit()


@check("5 API login + preference endpoints + me")
def _():
    client = app.test_client()
    r = client.post("/api/v1/auth/login", json={
        "email": "pref1@x.test", "password": "Pref-Audit-123"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["entry_company_id"] == S["b"], body
    assert body["default_company_id"] == S["b"], \
        "legacy field stays «company to open on»"
    assert body["preferred_default_company_id"] == S["a"]
    assert body["last_company_id"] == S["b"]
    flags = {c["id"]: c for c in body["companies"]}
    assert flags[S["a"]]["is_default"] is True
    assert flags[S["b"]]["is_last"] is True
    assert S["suspended"] not in flags
    token = body["token"]
    hdr = {"Authorization": f"Bearer {token}"}

    # No ?company_id= → entry company, not blindly the first.
    r = client.get("/api/v1/ping", headers=hdr)
    assert r.get_json()["company"]["id"] == S["b"]
    # Explicit suspended company is never opened.
    r = client.get(
        f"/api/v1/ping?company_id={S['suspended']}", headers=hdr)
    assert r.status_code == 403, r.status_code

    # Switch report updates last; next login would open there.
    r = client.post("/api/v1/me/company-preference/last",
                    json={"company_id": S["c"]}, headers=hdr)
    assert r.status_code == 200 and r.get_json()["last_company_id"] == S["c"]
    assert fresh_user(S["u1"]).last_company_id == S["c"]
    # Refusals: non-member, suspended, missing.
    for payload, status in (
            ({"company_id": S["outsider"]}, 403),
            ({"company_id": S["suspended"]}, 403),
            ({}, 400)):
        r = client.post("/api/v1/me/company-preference/last",
                        json=payload, headers=hdr)
        assert r.status_code == status, (payload, r.status_code)
    # Set + clear default.
    r = client.post("/api/v1/me/company-preference/default",
                    json={"company_id": S["b"]}, headers=hdr)
    assert r.get_json()["preferred_default_company_id"] == S["b"]
    r = client.post("/api/v1/me/company-preference/default",
                    json={"company_id": None}, headers=hdr)
    assert r.get_json()["preferred_default_company_id"] is None
    r = client.post("/api/v1/me/company-preference/default",
                    json={"company_id": S["outsider"]}, headers=hdr)
    assert r.status_code == 403

    # /me + /me/companies carry the preference; suspended hidden.
    r = client.get("/api/v1/me/companies", headers=hdr)
    body = r.get_json()
    assert body["entry_company_id"] == S["c"]
    assert body["last_company_id"] == S["c"]
    assert S["suspended"] not in {c["id"] for c in body["companies"]}
    r = client.get("/api/v1/me", headers=hdr)
    pref = r.get_json()["company_preference"]
    assert pref["entry_company_id"] == S["c"]
    assert pref["last_company_id"] == S["c"]


@check("6 superadmin sees + resets preference")
def _():
    from app.services.url_ids import encode_id
    client = app.test_client()
    client.post("/login", data={
        "email": "pref-sa@x.test", "password": "Pref-Audit-123"})
    r = client.get(f"/admin/users/{encode_id(S['u1'])}")
    assert r.status_code == 200, r.status_code
    html = r.get_data(as_text=True)
    assert "الشركة الافتراضية" in html
    assert "Pref Gamma" in html  # last company name
    r = client.post(
        f"/admin/users/{encode_id(S['u1'])}"
        "/company-preference/reset")
    assert r.status_code == 302
    u = fresh_user(S["u1"])
    assert u.default_company_id is None and u.last_company_id is None


@check("7 migration p150 chain + idempotent")
def _():
    import importlib.util
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = (ROOT / "migrations" / "versions"
            / "p150_default_last_company.py")
    spec = importlib.util.spec_from_file_location("p150", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "p150_default_last_company"
    assert mod.down_revision == "p149_push_complete"
    engine = sa.create_engine(f"sqlite:///{_TMP}/mig.db")
    with engine.begin() as conn:
        conn.execute(sa.text(
            "CREATE TABLE companies (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mod.upgrade()
            mod.upgrade()  # idempotent re-run
            cols = {c["name"] for c in
                    sa.inspect(conn).get_columns("users")}
            assert {"default_company_id", "last_company_id"} <= cols
            mod.downgrade()
            mod.downgrade()
            cols = {c["name"] for c in
                    sa.inspect(conn).get_columns("users")}
            assert "default_company_id" not in cols
            assert "last_company_id" not in cols


@check("8 static: mobile + web wiring")
def _():
    auth_state = (ROOT / "mobile/lib/data/auth_state.dart").read_text()
    for needle in ("/api/v1/me/company-preference/last",
                   "/api/v1/me/company-preference/default",
                   "_kPendingLastCidKey", "_syncCompanyPreference",
                   "defaultCompanyId", "lastCompanyId"):
        assert needle in auth_state, needle
    repo = (ROOT / "mobile/lib/data/auth_repository.dart").read_text()
    assert "entry_company_id" in repo
    assert "preferred_default_company_id" in repo
    shell = (ROOT / "mobile/lib/features/home/home_shell.dart").read_text()
    for needle in ("Icons.star", "setDefaultCompany",
                   "شركتك الافتراضية", "آخر شركة كنت فيها"):
        assert needle in shell, needle
    base = (ROOT / "app/templates/base.html").read_text()
    assert "auth.set_default_company" in base
    assert "اجعلها شركتي الافتراضية" in base


def main():
    setup()
    failures = 0
    for label, fn in CHECKS:
        # Fresh app context per check: flask.g is app-context
        # bound, and a bearer login in one check must not leak
        # current_user into the next check's web client.
        with app.app_context():
            try:
                fn()
                print(f"PASS {label}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                db.session.rollback()
                print(f"FAIL {label}: {exc!r}")
    print(f"{len(CHECKS) - failures}/{len(CHECKS)} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
