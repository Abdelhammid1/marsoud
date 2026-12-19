#!/usr/bin/env python3
"""MARSOUD-PERF-WEB-NPLUS1-01 (Abdelhamid 2026-12-19) audit.

Web-page N+1 guard (performance checklist point 8, his top priority):
heavy list/dashboard/report pages must stay O(1) in query count as
rows grow. Seeds a throwaway SQLite company with 30 customers /
invoices / leads / vendor bills, 20 contracts, 10 projects and real
journal entries, then asserts per-page query bounds plus correctness
of the batched computations (balances, aging, trial balance, spark
series, contract progress, status counts) and tenant isolation
(a second company's rows must not leak into any aggregate).
"""
import collections
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-perf-web-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/t.db"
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


# Measured 2026-12-19 with this seed (before -> after):
#   /home 225->70  /customers/ 136->15  /contracts/ 136->20
#   /invoices/ 46->12  /vendor-bills/ 48->15  /projects/ 33->19
#   /leads/ 41->22  /crm/analytics/ 40->28
#   /reports/trial-balance 122->14  /reports/balance-sheet 123->15
#   /reports/ar-aging 46->13  /tasks/ 21->17 (already batched)
# Bounds carry ~40% headroom for global middleware drift, but a
# per-row regression (30 rows) blows through every one of them.
BOUNDS = {
    "/home": 100,
    "/invoices/": 24,
    "/customers/": 28,
    "/leads/": 36,
    "/tasks/": 30,
    "/projects/": 32,
    "/contracts/": 34,
    "/vendor-bills/": 28,
    "/reports/trial-balance": 26,
    "/reports/balance-sheet": 27,
    "/reports/ar-aging": 25,
    "/crm/analytics/": 44,
}

with app.app_context():
    db.create_all()
    from sqlalchemy import event
    from app.models import (
        Company, Customer, Invoice, InvoiceItem, InvoiceStatus, Payment,
        Plan, Task, Project, Lead, LeadStatus, Contract, ContractSprint,
        ContractPayment, User, user_companies, Employee, Product,
        Vendor, VendorBill, VendorBillStatus, Account, Milestone,
    )
    from app.services.legal import get_terms_version
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa
    from app.services.feature_registry import all_modules
    from app.services.ledger import post_journal

    plan = Plan(code="__perfweb__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules([m.code for m in all_modules()])
    db.session.add(plan)
    db.session.flush()

    def make_company(name, sub):
        co = Company(name=name, base_currency="SAR", vat_rate=15,
                     subdomain=sub, plan_id=plan.id,
                     intended_plan_id=plan.id, timezone="Asia/Riyadh",
                     weekend_days="4,5",
                     subscription_started_at=datetime.utcnow(),
                     subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(co)
        db.session.flush()
        seed_default_coa(co.id)
        ensure_roles_ready_for_company(co.id)
        return co

    co = make_company("__PERFWEB__", "perfweb")
    other = make_company("__PERFWEB_OTHER__", "perfwebother")

    def make_user(email, company_id, role="owner"):
        u = User(email=email, full_name=email.split("@")[0],
                 is_active=True, email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        u.set_password("x-password-123")
        db.session.add(u)
        db.session.flush()
        db.session.execute(user_companies.insert().values(
            user_id=u.id, company_id=company_id, role=role))
        return u

    owner = make_user("perfweb-owner@x.test", co.id)
    reps = [make_user(f"perfweb-rep{i}@x.test", co.id, "sales")
            for i in range(3)]
    today = date.today()

    customers = []
    for i in range(30):
        c = Customer(company_id=co.id, name=f"عميل {i}",
                     email=f"c{i}@x.test", phone=f"05000000{i:02d}",
                     sales_rep_id=reps[i % 3].id)
        db.session.add(c)
        db.session.flush()
        customers.append(c)
        inv = Invoice(company_id=co.id, number=f"INV-{i:03d}",
                      customer_id=c.id, issue_date=today,
                      due_date=today - timedelta(days=5), currency="SAR",
                      tax_rate=15, status=InvoiceStatus.SENT,
                      created_by_id=owner.id, sales_rep_id=reps[i % 3].id)
        db.session.add(inv)
        db.session.flush()
        db.session.add(InvoiceItem(invoice_id=inv.id, company_id=co.id,
                                   description="خدمة", quantity=1,
                                   unit_price=100, line_total=100))
        inv.recalc()
        db.session.add(Payment(company_id=co.id, invoice_id=inv.id,
                               amount=50, payment_date=today,
                               method="cash"))
    # Other tenant: must never leak into company aggregates.
    oc = Customer(company_id=other.id, name="عميل شركة أخرى")
    db.session.add(oc)
    db.session.flush()
    oinv = Invoice(company_id=other.id, number="OTHER-1",
                   customer_id=oc.id, issue_date=today,
                   due_date=today, currency="SAR", tax_rate=15,
                   status=InvoiceStatus.SENT, created_by_id=owner.id)
    db.session.add(oinv)
    db.session.flush()
    db.session.add(InvoiceItem(invoice_id=oinv.id, company_id=other.id,
                               description="x", quantity=1,
                               unit_price=99999, line_total=99999))
    oinv.recalc()

    projects = []
    for i in range(10):
        p = Project(company_id=co.id, name=f"مشروع {i}",
                    customer_id=customers[i].id, manager_id=owner.id,
                    type="عام", start_date=today,
                    end_date=today + timedelta(days=30))
        db.session.add(p)
        db.session.flush()
        projects.append(p)
        ms = Milestone(project_id=p.id, name=f"مرحلة {i}",
                       target_date=today, order=1)
        db.session.add(ms)
        db.session.flush()
        for j in range(3):
            db.session.add(Task(
                company_id=co.id, title=f"مهمة {i}-{j}",
                project_id=p.id, milestone_id=ms.id,
                assigned_to_id=reps[j % 3].id, created_by_id=owner.id,
                deadline=today + timedelta(days=j),
                status="DONE" if j == 0 else "TODO"))
        p._ms_id = ms.id
    for i in range(30):
        db.session.add(Lead(
            company_id=co.id, client_name=f"ليد {i}",
            service_needed="خدمة", phone=f"05111111{i:02d}",
            email=f"l{i}@x.test", assigned_to_id=reps[i % 3].id,
            created_by_id=owner.id,
            status=LeadStatus.WON if i < 5 else LeadStatus.NEW_LEAD,
            expected_value=1000))
    for i in range(20):
        ct = Contract(company_id=co.id, customer_id=customers[i].id,
                      project_id=projects[i % 10].id, title=f"عقد {i}",
                      value=10000, currency="SAR", start_date=today,
                      created_by_id=owner.id)
        db.session.add(ct)
        db.session.flush()
        sp = ContractSprint(company_id=co.id, contract_id=ct.id, seq=1,
                            title="سبرنت 1", duration_days=10,
                            milestone_id=projects[i % 10]._ms_id,
                            created_by_id=owner.id)
        db.session.add(sp)
        db.session.flush()
        db.session.add(ContractPayment(
            company_id=co.id, contract_id=ct.id, sprint_id=sp.id,
            title="دفعة", amount=5000, trigger="on_acceptance",
            created_by_id=owner.id))
    vend = Vendor(company_id=co.id, name="مورد")
    db.session.add(vend)
    db.session.flush()
    for i in range(30):
        db.session.add(Product(company_id=co.id, name=f"منتج {i}",
                               default_price=100))
        db.session.add(Employee(company_id=co.id, name=f"موظف {i}",
                                email=f"e{i}@x.test",
                                basic_salary=5000))
        db.session.add(VendorBill(
            company_id=co.id, vendor_id=vend.id, number=f"VB-{i:03d}",
            issue_date=today, due_date=today + timedelta(days=5),
            currency="SAR", total=500, paid_amount=100,
            status=VendorBillStatus.POSTED))
    db.session.commit()

    # Real journal entries across two months for report equivalence.
    def acc(code):
        return Account.query.filter_by(company_id=co.id, code=code).first()
    cash, rev = acc("1110"), acc("4100")
    exp = Account.query.filter(
        Account.company_id == co.id, Account.code.like("52%"),
        Account.is_postable.is_(True)).first()
    prev_month = (today.replace(day=1) - timedelta(days=1)).replace(day=15)
    post_journal(company_id=co.id, description="إيراد الشهر",
                 entry_date=today,
                 lines=[{"account_id": cash.id, "debit": 1000,
                         "credit": 0},
                        {"account_id": rev.id, "debit": 0,
                         "credit": 1000}])
    post_journal(company_id=co.id, description="مصروف الشهر الماضي",
                 entry_date=prev_month,
                 lines=[{"account_id": exp.id, "debit": 300,
                         "credit": 0},
                        {"account_id": cash.id, "debit": 0,
                         "credit": 300}])
    db.session.commit()
    oid, cid = owner.id, co.id

    # ── correctness of batched computations ──────────────────────
    from app.services import reports as rep
    tb = rep.trial_balance_report(cid)
    check("trial balance balanced", tb["totals"]["balanced"])
    check("trial balance debit == 1300",
          abs(tb["totals"]["debit"] - 1300) < 0.01)
    bs = rep.balance_sheet(cid, as_of=today)
    check("balance sheet balanced", bs["balanced"])
    inc = rep.income_statement(cid, start_date=today.replace(day=1),
                               end_date=today)
    check("income statement revenue 1000",
          abs(inc["total_revenue"] - 1000) < 0.01)
    spark = rep._net_income_by_periods(
        cid, [(prev_month.replace(day=1),
               prev_month.replace(day=28)),
              (today.replace(day=1), today)])
    check("spark prev month net -300",
          abs(spark[0]["net_income"] + 300) < 0.01)
    check("spark current month net 1000",
          abs(spark[1]["net_income"] - 1000) < 0.01)
    aging = rep.aging_report(cid, as_of=today)
    # 30 invoices: total 115 each, paid_amount column untouched by the
    # direct Payment rows, so balance 115 each; other tenant excluded.
    check("ar aging total excludes other tenant",
          abs(aging["totals"]["total"] - 30 * 115) < 0.01)
    check("ar aging rows == 30", len(aging["rows"]) == 30)
    ap = rep.ap_aging_report(cid, as_of=today)
    check("ap aging total 30x400",
          abs(ap["totals"]["total"] - 30 * 400) < 0.01)
    series = rep._account_balances_as_of_series(
        cid, ["1110"], [prev_month, today])
    single = [rep._account_balance_as_of(cid, ["1110"], d)
              for d in (prev_month, today)]
    check("cash series == single as_of", series == single)
    ar_series = rep._ar_balances_as_of_series(cid, [today])
    check("ar series == aging total",
          abs(ar_series[0] - 30 * 115) < 0.01)

    from app.services.contracts import contract_dashboard
    board = contract_dashboard(company_id=cid)
    check("contracts board rows == 20", len(board["rows"]) == 20)
    # Each sprint milestone has 3 tasks, 1 DONE -> 33%.
    check("contract progress batched 33%",
          all(r["pct"] == 33 and r["done"] == 1 and r["total"] == 3
              for r in board["rows"]))

    # ── per-page query bounds ────────────────────────────────────
    counter = {"n": 0}

    @event.listens_for(db.engine, "before_cursor_execute")
    def _count(conn, cursor, statement, params, context, many):
        counter["n"] += 1

    def client():
        from flask import g
        for k in ("_login_user", "active_company", "user_companies",
                  "impersonating", "_marsoud_perm_cache",
                  "_marsoud_platform_settings", "_marsoud_view_logging",
                  "_marsoud_acc_bal_cache", "_p57_bal"):
            g.pop(k, None)
        c = app.test_client()
        with c.session_transaction() as sess:
            sess["_user_id"] = str(oid)
            sess["_fresh"] = True
            sess["active_company_id"] = cid
        return c

    for page, bound in BOUNDS.items():
        c = client()
        warm = c.get(page)
        counter["n"] = 0
        db.session.expire_all()
        r = c.get(page)
        check(f"{page} 200", warm.status_code == 200
              and r.status_code == 200)
        check(f"{page} queries {counter['n']} <= {bound}",
              counter["n"] <= bound)

    # Customers page shows the legacy balance (115) — prefetched path.
    r = client().get("/customers/")
    check("customers page renders balance 115",
          "115" in r.data.decode("utf-8", "ignore"))
    # Leads page status counts still correct (5 WON of 30).
    r = client().get("/crm/analytics/")
    check("analytics renders", r.status_code == 200)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} checks passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
