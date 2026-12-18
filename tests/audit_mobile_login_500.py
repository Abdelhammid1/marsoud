#!/usr/bin/env python3
"""MARSOUD-MOBILE-LOGIN-500-01 audit (2026-12-18).

Regression: production reached p145 without api_token_windows
(original migration h2c5e8a1b4d7 is on an orphan branch), so the
rate limiter 500'd every authenticated /api/v1/* call right after
mobile login, and Flutter surfaced it as a red screen via
AsyncValue.value rethrowing in build.

Checks: missing table fails open (API still 200, session not
poisoned), migration p146 creates the table idempotently on the
live chain, mobile never rethrows AsyncValue errors in build and
shows an Arabic error card with retry instead of the red screen.
"""
import json
import os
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
    from app.models import Company, Plan, User, user_companies
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles_seed import ensure_roles_ready_for_company
    from tests._teardown import teardown_company, teardown_users
    c = Company.query.filter_by(name="__MOB500__").first()
    if c:
        teardown_company(c.id)
    teardown_users("mob500-%@x.test")
    plan = Plan.query.filter_by(code="__mob500__").first()
    if not plan:
        plan = Plan(code="__mob500__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["accounting", "sales", "crm", "settings"])
    db.session.flush()
    comp = Company(name="__MOB500__", base_currency="SAR", vat_rate=15,
                   subdomain="mob500", plan_id=plan.id,
                   intended_plan_id=plan.id, timezone="Asia/Riyadh",
                   weekend_days="4,5",
                   subscription_started_at=datetime.utcnow(),
                   subscription_expires_at=datetime(2999, 1, 1))
    db.session.add(comp)
    db.session.flush()
    u = User(email="mob500-owner@x.test", full_name="owner",
             is_active=True, email_verified_at=datetime.utcnow(),
             terms_version=get_terms_version(),
             terms_accepted_at=datetime.utcnow())
    u.set_password("x-password-123")
    db.session.add(u)
    db.session.flush()
    db.session.execute(user_companies.insert().values(
        user_id=u.id, company_id=comp.id, role="owner"))
    db.session.commit()
    ensure_roles_ready_for_company(comp.id)
    token, _row = generate_token(u, "mob500")
    S.update(company=comp.id, token=token)


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    if S.get("company"):
        teardown_company(S["company"])
    teardown_users("mob500-%@x.test")


def _get(path):
    return S["app"].test_client().get(
        path, headers={"Authorization": f"Bearer {S['token']}"})


@check("1 missing api_token_windows fails open, API still 200")
def c1():
    from sqlalchemy import inspect, text
    from app.services import rate_limit
    with db.engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS api_token_windows"))
    assert "api_token_windows" not in inspect(db.engine).get_table_names()
    rate_limit.reset_memory()
    r = _get(f"/api/v1/me?company_id={S['company']}")
    assert r.status_code == 200, (r.status_code, r.data[:300])
    assert "access" in json.loads(r.data.decode("utf-8"))


@check("2 session not poisoned: next calls keep working")
def c2():
    for _ in range(3):
        r = _get(f"/api/v1/me/tasks?company_id={S['company']}")
        assert r.status_code == 200, (r.status_code, r.data[:300])


@check("3 migration p146 creates table idempotently on live chain")
def c3():
    import importlib.util
    from sqlalchemy import inspect
    path = ROOT / "migrations/versions/p146_api_token_windows.py"
    spec = importlib.util.spec_from_file_location("p146", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.down_revision == "p145_mobile_offline_actions"
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with db.engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mod.upgrade()
            mod.upgrade()  # idempotent
    assert "api_token_windows" in inspect(db.engine).get_table_names()
    # rate limiter works normally again with the table present
    from app.services import rate_limit
    rate_limit.reset_memory()
    r = _get(f"/api/v1/me?company_id={S['company']}")
    assert r.status_code == 200, (r.status_code, r.data[:300])


@check("4 mobile: no AsyncValue.value rethrow, Arabic error+retry")
def c4():
    live = "\n".join(
        p.read_text() for p in (ROOT / "mobile/lib").rglob("*.dart")
        if "features_new" not in str(p))
    for bad in ("authProvider).value", "capabilitiesProvider).value"):
        # valueOrNull contains the prefix; check exact rethrow form
        assert bad + ";" not in live and bad + "." not in live \
            and bad + "?" not in live, bad
    assert "valueOrNull" in live
    assert "ErrorWidget.builder" in live
    assert "إعادة المحاولة" in live
    assert "حدث خطأ في الخادم" in live
    assert "ErrorCard" in live


def main():
    app = create_app()
    S["app"] = app
    failures = []
    with app.app_context():
        db.create_all()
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
