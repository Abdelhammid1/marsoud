#!/usr/bin/env python3
"""MARSOUD-CONTRACTS-01 (Abdelhamid 2026-12-17) — contracts phase 1 audit.

Covers the spec acceptance criteria on a throwaway SQLite DB:
business days, baseline sequencing, review-cycle shifts (inside SLA,
overdue, rework + actual re-review), change-request gating, payments
on acceptance, sprint tasks + task_type, client email log statuses,
tenant isolation at the query level, and module registration.
"""
import os
import sys
import tempfile
from datetime import date, timedelta, datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-contracts-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []


def check(label, cond):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


with app.app_context():
    db.create_all()
    from app.models import (
        Company, User, UserStatus, Customer, Contract, ContractSprint,
        ContractPayment, ContractChangeRequest, ContractEmailLog,
        ContractStatus, SprintStatus, PaymentStatus, Task, TaskStatus,
    )
    from app.services import contracts as svc

    co = Company(name="__CONTRACTS_CO", base_currency="SAR")
    co2 = Company(name="__CONTRACTS_CO2", base_currency="SAR")
    db.session.add_all([co, co2]); db.session.flush()
    owner = User(email="__contracts_owner@x.test", full_name="Owner",
                 is_active=True, status=UserStatus.ACTIVE.value,
                 email_verified_at=datetime.utcnow(),
                 password_hash="x")
    db.session.add(owner); db.session.flush()
    cust = Customer(company_id=co.id, name="Client",
                    email="client@x.test")
    db.session.add(cust); db.session.flush()

    # Monday 2026-12-21? verify weekday in-code: find a Monday.
    start = date(2026, 12, 21)
    while start.weekday() != 0:
        start += timedelta(days=1)
    c = Contract(company_id=co.id, customer_id=cust.id, title="عقد اختبار",
                 value=Decimal("10000"), currency="SAR", start_date=start,
                 review_days=5, rereview_days=3, created_by_id=owner.id)
    db.session.add(c); db.session.flush()
    s1 = ContractSprint(company_id=co.id, contract_id=c.id, seq=1,
                        title="سبرنت 1", duration_days=10,
                        created_by_id=owner.id)
    s2 = ContractSprint(company_id=co.id, contract_id=c.id, seq=2,
                        title="سبرنت 2", duration_days=5,
                        created_by_id=owner.id)
    db.session.add_all([s1, s2]); db.session.flush()
    pay = ContractPayment(company_id=co.id, contract_id=c.id, sprint_id=s1.id,
                          title="دفعة قبول سبرنت 1", amount=Decimal("5000"),
                          trigger="on_acceptance", created_by_id=owner.id)
    db.session.add(pay); db.session.flush()

    svc.activate_contract(c, owner.id)
    db.session.commit()
    check("project auto-created and linked", c.project_id is not None)
    check("milestone mirror per sprint",
          s1.milestone_id is not None and s2.milestone_id is not None)
    check("baseline s1 starts on start_date (Monday)",
          s1.baseline_start == start)
    # 10 business days from Monday, Fri/Sat rest: ends Sunday week+1... 
    # Mon-Fri? rest Fri/Sat => work Sun-Thu. Mon +9 business days:
    rest = {4, 5}
    check("baseline s1 end = start + 9 business days",
          s1.baseline_end == svc.add_business_days(start, 9, rest))
    check("baseline s2 starts next business day after s1",
          s2.baseline_start == svc.add_business_days(s1.baseline_end, 1, rest))
    check("forecast == baseline at activation",
          s2.forecast_start == s2.baseline_start)
    logs = ContractEmailLog.query.filter_by(contract_id=c.id).all()
    check("activation email logged as log_only (no SMTP)",
          any(l.event_type == "contract_activated"
              and l.status == "log_only" for l in logs))

    # Internal task + progress + task_type
    svc.start_sprint(c, s1)
    task = Task(company_id=co.id, title="مهمة داخلية", project_id=c.project_id,
                milestone_id=s1.milestone_id, assigned_to_id=owner.id,
                created_by_id=owner.id, task_type="feature",
                deadline=s1.forecast_end)
    db.session.add(task); db.session.flush()
    pct, done, total = svc.sprint_progress(s1)
    check("sprint progress counts real tasks", (pct, done, total) == (0, 0, 1))
    try:
        svc.deliver_sprint(c, s1, delivered_on=s1.forecast_end)
        check("delivery blocked by unfinished tasks", False)
    except svc.ContractError:
        check("delivery blocked by unfinished tasks", True)
    task.status = TaskStatus.DONE
    db.session.flush()
    delivered = s1.forecast_end
    d1 = svc.deliver_sprint(c, s1, delivered_on=delivered)
    db.session.commit()
    check("review deadline = +5 business days",
          d1.review_deadline == svc.add_business_days(delivered, 5, rest))
    check("ball at client during review",
          svc.ball_in_court(c)["holder"] == "client")

    # Reply inside SLA with defect issues, fix 3 days.
    s2_forecast_before = s2.forecast_start
    reply_day = d1.review_deadline  # exactly on deadline = inside SLA
    svc.record_client_reply(c, s1, "issues", replied_on=reply_day,
                            issues_text="عيب", classification="defect",
                            fix_days=3)
    db.session.commit()
    check("no client delay inside SLA",
          not any(e.cause == "client_review_overdue" for e in c.events))
    check("fix task auto-created as bug",
          Task.query.filter_by(milestone_id=s1.milestone_id,
                               task_type="bug").count() == 1)
    check("s2 forecast shifted by fix days",
          s2.forecast_start == svc.add_business_days(
              s2_forecast_before, 3, rest))

    # Redeliver after fix, accept after 2 business days of re-review.
    redeliver_day = svc.add_business_days(reply_day, 3, rest)
    s2_before2 = s2.forecast_start
    svc.deliver_sprint(c, s1, delivered_on=redeliver_day, force=True)
    accept_day = svc.add_business_days(redeliver_day, 2, rest)
    svc.record_client_reply(c, s1, "accepted", replied_on=accept_day)
    db.session.commit()
    check("sprint accepted", s1.status == SprintStatus.ACCEPTED)
    check("s2 shifted by actual re-review (2d)",
          s2.forecast_start == svc.add_business_days(s2_before2, 2, rest))
    # MARSOUD-CONTRACTS-UX-01: due now also generates a draft invoice.
    check("payment due on acceptance",
          pay.status in (PaymentStatus.DUE, PaymentStatus.INVOICED)
          and pay.due_date is not None and pay.invoice_id is not None)
    check("accepted sprint dates frozen",
          s1.forecast_end == s1.baseline_end)

    # Overdue review on s2: reply 4 business days late.
    svc.start_sprint(c, s2)
    d2 = svc.deliver_sprint(c, s2, delivered_on=s2.forecast_end, force=True)
    late = svc.add_business_days(d2.review_deadline, 4, rest)
    svc.record_client_reply(c, s2, "accepted", replied_on=late)
    db.session.commit()
    check("client overdue event recorded (+4)",
          any(e.cause == "client_review_overdue" and e.days_impact == 4
              for e in c.events))
    check("contract completed when all sprints accepted",
          c.status == ContractStatus.COMPLETED)

    # Change request gating on a fresh contract.
    c2 = Contract(company_id=co.id, customer_id=cust.id, title="عقد 2",
                  value=Decimal("1000"), start_date=start,
                  created_by_id=owner.id, notify_client=False)
    db.session.add(c2); db.session.flush()
    sa = ContractSprint(company_id=co.id, contract_id=c2.id, seq=1,
                        title="أ", duration_days=5, created_by_id=owner.id)
    sb = ContractSprint(company_id=co.id, contract_id=c2.id, seq=2,
                        title="ب", duration_days=5, created_by_id=owner.id)
    db.session.add_all([sa, sb]); db.session.flush()
    svc.activate_contract(c2, owner.id)
    cr = ContractChangeRequest(company_id=co.id, contract_id=c2.id,
                               sprint_id=sa.id, title="إضافة",
                               days_impact=2, value_impact=Decimal("500"),
                               created_by_id=owner.id)
    db.session.add(cr); db.session.flush()
    before = sb.forecast_start
    check("proposed CR has no effect",
          sb.forecast_start == before and c2.adjusted_value == Decimal("1000"))
    svc.decide_change_request(c2, cr, approve=True, decided_by_id=owner.id)
    db.session.commit()
    check("approved CR shifts later sprint +2",
          sb.forecast_start == svc.add_business_days(before, 2, rest))
    check("approved CR adjusts value",
          c2.adjusted_value == Decimal("1500"))
    check("notify_client off => no emails for c2",
          ContractEmailLog.query.filter_by(contract_id=c2.id).count() == 0)

    # Tenant isolation at query level (routes filter company_id).
    check("other company sees no contracts",
          Contract.query.filter_by(company_id=co2.id).count() == 0)

    # Registration
    from app.services.feature_registry import (
        all_modules, module_for_blueprint, module_for_permission)
    check("contracts module registered",
          "contracts" in {m.code for m in all_modules()})
    check("blueprint maps to contracts module (kill-switch key)",
          module_for_blueprint("contracts") == "contracts")
    check("permission maps to contracts module",
          module_for_permission("contracts.manage") == "contracts")
    from app.cli import PLAN_SEED
    tiers = {p["code"]: p["modules"] for p in PLAN_SEED}
    check("contracts in growth+pro plans",
          "contracts" in tiers["growth"] and "contracts" in tiers["pro"])
    from app.services.permissions import P
    from app.services.roles_seed import PERMISSION_CATALOG
    check("permissions in P and catalog",
          all(k in P and k in PERMISSION_CATALOG for k in
              ("contracts.view", "contracts.create", "contracts.manage")))
    endpoints = {r.endpoint for r in app.url_map.iter_rules()}
    check("routes registered",
          {"contracts.index", "contracts.detail", "contracts.new",
           "superadmin.contracts_index"} <= endpoints)

print(f"\n{len(FAILURES)} failures")
sys.exit(1 if FAILURES else 0)
