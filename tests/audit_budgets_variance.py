#!/usr/bin/env python3
"""MARSOUD-BUDGETS-VARIANCE-01 (Abdelhamid 2026-12-17) — monthly
budgets per cost centre + variance + payroll allocation (batch E,
item 6).

Checks:
  1. Create draft + lines; approve refused without confirm/reason,
     approved with both; approved edit refused without guard, then
     allowed with confirm+reason and logged.
  2. Variance/consumption/YTD correct on *_base with a foreign-
     currency journal (raw debit would give a different number);
     unclassified revenue AND expense surfaced; drill-down sums.
  3. Copy month + copy year (drafts, existing skipped); mixing
     centre-total and account-level lines refused.
  4. Tenant isolation (company B budget/actuals never leak into A;
     cross-tenant centre refused in a line).
  5. Payroll split per employee onto cost centres (department →
     linked centre; no department = unclassified), totals balanced
     and unchanged, employer insurance split too.
  6. Overrun bell dedup (second call creates nothing) to
     owner/admin/accountant only, threshold respected.
  7. Permissions in P + PERMISSION_CATALOG; routes: viewer can view
     but not manage, team_member cannot view; export Excel/PDF;
     cost-centre report export; superadmin page + kill switch.
"""
import os
import sys
from pathlib import Path
from datetime import date, datetime, timedelta
from decimal import Decimal

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []
S = {}
YEAR, MONTH = 2027, 3


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _setup():
    from app import db
    from app.models import Company, Plan, User, user_companies
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    for name in ("__BUD_A__", "__BUD_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("bud-%@x.test")
    plan = Plan.query.filter_by(code="__bud__").first()
    if not plan:
        plan = Plan(code="__bud__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["accounting", "sales", "purchases", "reports",
                      "crm", "hr"])
    db.session.flush()

    def _company(name, sub):
        c = Company(name=name, base_currency="SAR", vat_rate=15,
                    subdomain=sub, plan_id=plan.id,
                    intended_plan_id=plan.id, timezone="Asia/Riyadh",
                    weekend_days="4,5", budget_alert_threshold_pct=90,
                    subscription_started_at=datetime.utcnow(),
                    subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(c)
        db.session.flush()
        return c

    a = _company("__BUD_A__", "buda")
    b = _company("__BUD_B__", "budb")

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

    owner = _user("bud-owner@x.test", a.id, "owner")
    accountant = _user("bud-acc@x.test", a.id, "accountant")
    viewer = _user("bud-viewer@x.test", a.id, "viewer")
    member = _user("bud-member@x.test", a.id, "team_member")
    bowner = _user("bud-bowner@x.test", b.id, "owner")
    admin = _user("bud-admin@x.test", superadmin=True)
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    from app.services.seed_coa import seed_default_coa
    seed_default_coa(a.id)
    seed_default_coa(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, accountant=accountant.id,
             viewer=viewer.id, member=member.id, bowner=bowner.id,
             admin=admin.id)
    _fixtures()


def _acc(company_id, code):
    from app.models import Account
    return Account.query.filter_by(
        company_id=company_id, code=code).first()


def _fixtures():
    from app import db
    from app.models import CostCenter, Department
    dept = Department(company_id=S["a"], name="التشغيل")
    db.session.add(dept)
    db.session.flush()
    cc1 = CostCenter(company_id=S["a"], code="OPS", name="Operations",
                     name_ar="التشغيل", linked_department_id=dept.id)
    cc2 = CostCenter(company_id=S["a"], code="MKT", name="Marketing",
                     name_ar="التسويق")
    bcc = CostCenter(company_id=S["b"], code="OPS", name="B Ops")
    db.session.add_all([cc1, cc2, bcc])
    db.session.commit()
    S.update(dept=dept.id, cc1=cc1.id, cc2=cc2.id, bcc=bcc.id)


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for key in ("a", "b"):
        if S.get(key):
            teardown_company(S[key])
    teardown_users("bud-%@x.test")


@check("1. draft → guarded approval → guarded approved edit")
def _():
    from app.services import budgets as svc
    budget = svc.create_budget(S["a"], YEAR, MONTH,
                               actor_id=S["owner"])
    S["budget"] = budget.id
    line = svc.upsert_line(budget, S["cc1"], None, "EXPENSE", 1000,
                           actor_id=S["owner"])
    svc.upsert_line(budget, S["cc1"], None, "REVENUE", 5000,
                    actor_id=S["owner"])
    svc.upsert_line(budget, S["cc2"], _acc(S["a"], "5910").id,
                    "EXPENSE", 400, actor_id=S["owner"])
    # Mixing centre-total + account-level for same centre/type refused
    try:
        svc.upsert_line(budget, S["cc1"], _acc(S["a"], "5910").id,
                        "EXPENSE", 10, actor_id=S["owner"])
        raise AssertionError("mixed granularity was allowed")
    except svc.BudgetError:
        pass
    for kwargs in ({}, {"confirm": True}, {"reason": "x"}):
        try:
            svc.approve_budget(budget, actor_id=S["owner"], **kwargs)
            raise AssertionError(f"approve without guard: {kwargs}")
        except svc.BudgetError:
            pass
    svc.approve_budget(budget, actor_id=S["owner"], confirm=True,
                       reason="موازنة معتمدة من الإدارة")
    assert budget.is_approved and budget.approval_reason
    # Approved edit without guard refused; with guard + reason logged
    try:
        svc.upsert_line(budget, S["cc1"], None, "EXPENSE", 1200,
                        actor_id=S["owner"], line_id=line.id)
        raise AssertionError("approved edit without guard allowed")
    except svc.BudgetError:
        pass
    svc.upsert_line(budget, S["cc1"], None, "EXPENSE", 1200,
                    actor_id=S["owner"], line_id=line.id,
                    confirm=True, reason="زيادة معتمدة")
    actions = [e.action for e in budget.events]
    assert "approve" in actions and "line_edit" in actions, actions
    return "guard refuses bare approve/edit; reason trail logged"


@check("2. variance/consumption/YTD on *_base (foreign currency)")
def _():
    from app.services.ledger import post_journal
    from app.services import budgets as svc
    cash = _acc(S["a"], "1110")
    exp = _acc(S["a"], "5910")
    rev = _acc(S["a"], "4100")
    # Jan (YTD base): OPS expense 300 base.
    post_journal(company_id=S["a"], description="jan ops",
                 entry_date=date(YEAR, 1, 10),
                 lines=[{"account_id": exp.id, "debit": 300,
                         "credit": 0, "cost_center_id": S["cc1"]},
                        {"account_id": cash.id, "debit": 0,
                         "credit": 300}])
    # Approved Jan budget 1000 for YTD planned.
    jan = svc.create_budget(S["a"], YEAR, 1, actor_id=S["owner"])
    svc.upsert_line(jan, S["cc1"], None, "EXPENSE", 1000,
                    actor_id=S["owner"])
    svc.approve_budget(jan, actor_id=S["owner"], confirm=True,
                       reason="يناير")
    # March: foreign-currency expense 100 USD @ 3.75 = 375 base on OPS
    post_journal(company_id=S["a"], description="mar ops usd",
                 entry_date=date(YEAR, MONTH, 5), currency="USD",
                 exchange_rate=3.75,
                 lines=[{"account_id": exp.id, "debit": 100,
                         "credit": 0, "cost_center_id": S["cc1"]},
                        {"account_id": cash.id, "debit": 0,
                         "credit": 100}])
    # March OPS revenue 4000; MKT 5910 expense 500 (over its 400 plan)
    post_journal(company_id=S["a"], description="mar rev",
                 entry_date=date(YEAR, MONTH, 6),
                 lines=[{"account_id": cash.id, "debit": 4000,
                         "credit": 0},
                        {"account_id": rev.id, "debit": 0,
                         "credit": 4000, "cost_center_id": S["cc1"]}])
    post_journal(company_id=S["a"], description="mar mkt",
                 entry_date=date(YEAR, MONTH, 7),
                 lines=[{"account_id": exp.id, "debit": 500,
                         "credit": 0, "cost_center_id": S["cc2"]},
                        {"account_id": cash.id, "debit": 0,
                         "credit": 500}])
    # Unclassified expense 200 + revenue 700
    post_journal(company_id=S["a"], description="unclass exp",
                 entry_date=date(YEAR, MONTH, 8),
                 lines=[{"account_id": exp.id, "debit": 200,
                         "credit": 0},
                        {"account_id": cash.id, "debit": 0,
                         "credit": 200}])
    post_journal(company_id=S["a"], description="unclass rev",
                 entry_date=date(YEAR, MONTH, 8),
                 lines=[{"account_id": cash.id, "debit": 700,
                         "credit": 0},
                        {"account_id": rev.id, "debit": 0,
                         "credit": 700}])
    report = svc.variance_report(S["a"], YEAR, MONTH)
    rows = {(r["cost_center_id"], r["line_type"]): r
            for r in report["rows"]}
    ops = rows[(S["cc1"], "EXPENSE")]
    assert ops["planned"] == 1200 and ops["actual"] == 375, ops
    assert ops["variance"] == 825, ops
    assert ops["consumption_pct"] == 31.2, ops  # 375/1200 (base!)
    assert ops["ytd_planned"] == 2200, ops       # Jan 1000 + Mar 1200
    assert ops["ytd_actual"] == 675, ops         # 300 + 375
    assert ops["ytd_variance"] == 1525, ops
    mkt = rows[(S["cc2"], "EXPENSE")]
    assert mkt["consumption_pct"] == 125.0, mkt
    assert report["unclassified"]["expense"] == 200, report
    assert report["unclassified"]["revenue"] == 700, report
    assert report["totals"]["expense"]["actual"] == 1075, report
    drill = svc.drill_down(S["a"], YEAR, MONTH,
                           cost_center_id=S["cc1"],
                           line_type="EXPENSE")
    assert sum(l["amount"] for l in drill) == 375, drill
    pl = svc.cost_center_pl_report(
        S["a"], date(YEAR, MONTH, 1), date(YEAR, MONTH, 31))
    assert pl["totals"]["unclassified_revenue"] == 700, pl
    assert pl["totals"]["total_company_expense"] == 1075, pl
    return "375 base (not 100 raw), YTD 2200/675, unclass 200/700"


@check("3. copy month + copy year as drafts, existing skipped")
def _():
    from app import db
    from app.models.budget import Budget
    from app.services import budgets as svc
    src = db.session.get(Budget, S["budget"])
    copied = svc.copy_budget(src, YEAR, 4, actor_id=S["owner"])
    assert copied.status == "DRAFT" and len(copied.lines) == 3
    result = svc.copy_budget_year(S["a"], YEAR, YEAR + 1,
                                  actor_id=S["owner"])
    assert result["created"] == [1, 3, 4], result
    again = svc.copy_budget_year(S["a"], YEAR, YEAR + 1,
                                 actor_id=S["owner"])
    assert again["created"] == [] and again["skipped"] == [1, 3, 4]
    return "month copy draft; year copy 3 created then all skipped"


@check("4. tenant isolation")
def _():
    from app.services import budgets as svc
    from app.services.ledger import post_journal
    cash = _acc(S["b"], "1110")
    exp = _acc(S["b"], "5910")
    post_journal(company_id=S["b"], description="b expense",
                 entry_date=date(YEAR, MONTH, 5),
                 lines=[{"account_id": exp.id, "debit": 9999,
                         "credit": 0, "cost_center_id": S["bcc"]},
                        {"account_id": cash.id, "debit": 0,
                         "credit": 9999}])
    report_a = svc.variance_report(S["a"], YEAR, MONTH)
    assert report_a["totals"]["expense"]["actual"] == 1075
    # Cross-tenant centre in a line refused
    b_budget = svc.create_budget(S["b"], YEAR, MONTH,
                                 actor_id=S["bowner"])
    try:
        svc.upsert_line(b_budget, S["cc1"], None, "EXPENSE", 10,
                        actor_id=S["bowner"])
        raise AssertionError("cross-tenant centre allowed")
    except svc.BudgetError:
        pass
    return "B's 9999 never in A; cross-tenant line refused"


@check("5. payroll split by cost centre, balanced, totals unchanged")
def _():
    from app import db
    from app.models import (Account, Employee, EmployeeStatus,
                            JournalEntry, JournalLine)
    from app.services.payroll import run_payroll
    from app.services.subsidiary import ensure_employee_account
    long_ago = date.today() - timedelta(days=400)
    emps = {}
    for key, dept_id, salary in (("ops", S["dept"], "3000"),
                                 ("none", None, "2000")):
        e = Employee(company_id=S["a"], name=f"موظف {key}",
                     email=f"bud-{key}@audit.local",
                     status=EmployeeStatus.ACTIVE,
                     department_id=dept_id,
                     basic_salary=Decimal(salary),
                     company_insurance_rate=Decimal("10"),
                     start_date=long_ago)
        db.session.add(e)
        db.session.flush()
        ensure_employee_account(e)
        emps[key] = e.id
    db.session.commit()
    today = date.today()
    run = run_payroll(
        company_id=S["a"], year=today.year, month=today.month,
        line_inputs={emps["ops"]: {"working_days": 30},
                     emps["none"]: {"working_days": 30}},
        send_emails=False)
    db.session.commit()
    entry = db.session.get(JournalEntry, run.journal_entry_id)
    lines = JournalLine.query.filter_by(entry_id=entry.id).all()
    total_dr = sum(float(l.debit or 0) for l in lines)
    total_cr = sum(float(l.credit or 0) for l in lines)
    assert abs(total_dr - total_cr) < 0.01, (total_dr, total_cr)

    def lines_for(code):
        return [l for l in lines
                if db.session.get(Account, l.account_id).code == code]

    salary = lines_for("5210")
    assert len(salary) == 2, [(l.debit, l.cost_center_id)
                              for l in salary]
    by_cc = {l.cost_center_id: float(l.debit) for l in salary}
    assert by_cc.get(S["cc1"]) == 3000, by_cc
    assert by_cc.get(None) == 2000, by_cc  # unclassified, visible
    assert sum(by_cc.values()) == 5000
    employer = lines_for("5217")
    assert {l.cost_center_id: float(l.debit) for l in employer} == {
        S["cc1"]: 300.0, None: 200.0}, employer
    return "5210 split 3000@OPS + 2000 unclassified; JE balanced"


@check("6. overrun bell dedup + recipients + threshold")
def _():
    from app import db
    from app.models import Company
    from app.models.opsflow_extras import Notification
    from app.services import budgets as svc
    company = db.session.get(Company, S["a"])
    # MKT March consumption 125% >= 90 threshold.
    created = svc.maybe_notify_budget_overrun(company, YEAR, MONTH)
    assert created == 2, created  # owner + accountant (no admin user)
    again = svc.maybe_notify_budget_overrun(company, YEAR, MONTH)
    assert again == 0, again
    bells = Notification.query.filter_by(
        company_id=S["a"], kind="BUDGET_OVERRUN").all()
    assert {b.user_id for b in bells} == {S["owner"],
                                          S["accountant"]}, bells
    # Raising threshold above consumption: no new bells.
    company.budget_alert_threshold_pct = 200
    db.session.commit()
    assert svc.maybe_notify_budget_overrun(company, YEAR, MONTH) == 0
    company.budget_alert_threshold_pct = 90
    db.session.commit()
    return "2 bells once, deduped, threshold respected"


@check("7. permissions + routes + export + superadmin kill switch")
def _():
    from app import create_app, db
    from app.services.permissions import P
    from app.services.roles_seed import PERMISSION_CATALOG
    assert "budgets.view" in P and "budgets.manage" in P
    assert "budgets.view" in PERMISSION_CATALOG
    assert "budgets.manage" in PERMISSION_CATALOG
    assert "accountant" in P["budgets.manage"]
    assert "viewer" in P["budgets.view"]
    assert "team_member" not in P["budgets.view"]

    app = create_app()
    with app.app_context():
        def client_for(uid, cid=S["a"]):
            # Same shared-app-context reset as audit_cashflow_forecast:
            # flask-login + perm cache live on g across test clients.
            from flask import g as _g
            for k in ("_login_user", "active_company",
                      "user_companies", "impersonating",
                      "_marsoud_perm_cache"):
                _g.pop(k, None)
            c = app.test_client()
            with c.session_transaction() as s:
                s["_user_id"] = str(uid)
                s["_fresh"] = True
                s["active_company_id"] = cid
            return c

        owner = client_for(S["owner"])
        r = owner.get(f"/budgets/?year={YEAR}&month={MONTH}")
        assert r.status_code == 200, r.status_code
        assert "التشغيل" in r.get_data(as_text=True)
        r = owner.get(f"/budgets/drill-down?year={YEAR}&month={MONTH}"
                      f"&cost_center_id={S['cc1']}&line_type=EXPENSE")
        assert r.status_code == 200 and "375" in r.get_data(
            as_text=True)
        for fmt in ("excel", "pdf"):
            r = owner.get(
                f"/reports/budget-variance/export/{fmt}"
                f"?year={YEAR}&month={MONTH}")
            assert r.status_code == 200 and len(r.data) > 500, fmt
            r = owner.get(
                f"/reports/cost-centers/export/{fmt}"
                f"?start_date={YEAR}-{MONTH:02d}-01"
                f"&end_date={YEAR}-{MONTH:02d}-31")
            assert r.status_code == 200 and len(r.data) > 500, fmt
        r = owner.get("/reports/cost-centers"
                      f"?start_date={YEAR}-{MONTH:02d}-01"
                      f"&end_date={YEAR}-{MONTH:02d}-31")
        assert r.status_code == 200
        assert "غير مُصنّف" in r.get_data(as_text=True)

        viewer = client_for(S["viewer"])
        assert viewer.get("/budgets/").status_code == 200
        r = viewer.post("/budgets/create",
                        data={"year": 2030, "month": 1})
        assert r.status_code in (302, 403)
        from app.services.budgets import get_budget
        assert get_budget(S["a"], 2030, 1) is None

        member = client_for(S["member"])
        r = member.get("/budgets/")
        assert r.status_code in (302, 403), r.status_code

        admin = client_for(S["admin"])
        r = admin.get("/admin/budgets")
        assert r.status_code == 200, r.status_code
        assert "__BUD_A__" in r.get_data(as_text=True)
        r = admin.post(f"/admin/budgets/{S['a']}/toggle")
        assert r.status_code == 302
        from app.models import Company
        company = db.session.get(Company, S["a"])
        db.session.refresh(company)
        assert company.budgets_superadmin_disabled is True
        # Kill switch: create refused, alerts silent.
        r = owner.post("/budgets/create",
                       data={"year": 2030, "month": 2})
        assert get_budget(S["a"], 2030, 2) is None
        from app.services import budgets as svc
        assert svc.maybe_notify_budget_overrun(
            company, YEAR, MONTH) == 0
        admin.post(f"/admin/budgets/{S['a']}/toggle")
        db.session.refresh(company)
        assert company.budgets_superadmin_disabled is False
    return "P+catalog, viewer/member gates, exports, kill switch"


def main():
    from app import create_app
    app = create_app()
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
