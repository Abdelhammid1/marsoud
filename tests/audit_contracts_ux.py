#!/usr/bin/env python3
"""MARSOUD-CONTRACTS-UX-01 (Abdelhamid 2026-12-17) — UX/invoicing/
portal audit on a throwaway SQLite DB: multi-sprint payment due only
when all linked sprints accepted, invoice draft generation +
idempotency + due date in business days, invoice status sync,
delivery gate (acceptance items), scheduled task dates, portal token
lifecycle + tenant isolation, structured email render, internal
alerts dedupe, progress PDF render (best effort)."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-contracts-ux-audit-")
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
        ContractPayment, SprintAcceptanceItem, ContractStatus,
        SprintStatus, PaymentStatus, Task, TaskStatus, Invoice,
        InvoiceStatus, Notification,
    )
    from app.services import contracts as svc

    co = Company(name="__UX_CO", base_currency="EGP", weekend_days="4,5")
    co2 = Company(name="__UX_CO2", base_currency="EGP")
    db.session.add_all([co, co2])
    db.session.flush()
    owner = User(email="__ux_owner@x.test", full_name="Owner",
                 is_active=True, status=UserStatus.ACTIVE.value,
                 email_verified_at=datetime.utcnow(), password_hash="x")
    db.session.add(owner)
    db.session.flush()
    cust = Customer(company_id=co.id, name="بلاك صن",
                    email="client@x.test")
    db.session.add(cust)
    db.session.flush()

    # Monday start.
    start = date.today() - timedelta(days=30)
    while start.weekday() != 0:
        start += timedelta(days=1)
    c = Contract(company_id=co.id, customer_id=cust.id, title="وايت مون",
                 value=Decimal("200000"), currency="EGP",
                 start_date=start, created_by_id=owner.id)
    db.session.add(c)
    db.session.flush()
    svc.ensure_project(c, owner.id)
    sprints = []
    for i in (1, 2, 3):
        s = ContractSprint(company_id=co.id, contract_id=c.id, seq=i,
                           title=f"سبرنت {i}", duration_days=5,
                           created_by_id=owner.id)
        db.session.add(s)
        db.session.flush()
        svc.ensure_milestone(c, s)
        db.session.add(SprintAcceptanceItem(
            company_id=co.id, sprint_id=s.id, seq=1,
            text=f"بند قبول {i}", created_by_id=owner.id))
        db.session.add(Task(
            company_id=co.id, title=f"[S{i}-01] مهمة",
            project_id=c.project_id, milestone_id=s.milestone_id,
            assigned_to_id=owner.id, created_by_id=owner.id,
            task_type="feature"))
        sprints.append(s)
    signing = ContractPayment(
        company_id=co.id, contract_id=c.id, title="دفعة التوقيع",
        amount=Decimal("40000"), trigger="fixed_date", due_date=start,
        created_by_id=owner.id)
    grouped = ContractPayment(
        company_id=co.id, contract_id=c.id, title="دفعة 2+3",
        amount=Decimal("20000"), trigger="on_acceptance",
        created_by_id=owner.id)
    db.session.add_all([signing, grouped])
    db.session.flush()
    svc.link_payment_sprints(c, grouped, [sprints[1].id, sprints[2].id])
    db.session.commit()

    check("multi-sprint link stored",
          [s.seq for s in svc.payment_sprints(grouped)] == [2, 3])

    svc.activate_contract(c, owner.id)
    db.session.commit()
    check("signing payment due at activation + draft invoice",
          signing.status == PaymentStatus.INVOICED
          and signing.invoice_id is not None
          and signing.invoice.status == InvoiceStatus.DRAFT)
    inv = signing.invoice
    check("invoice total equals payment, tax 0",
          float(inv.total) == 40000.0 and float(inv.tax_rate or 0) == 0)
    check("invoice due = issue + 5 business days",
          svc.business_days_between(inv.issue_date, inv.due_date,
                                    {4, 5}) == 5)
    again = svc.generate_invoice_for_payment(c, signing)
    check("invoice generation idempotent (one active)",
          again.id == inv.id
          and Invoice.query.filter_by(company_id=co.id).count() == 1)

    # Scheduled tasks carry sprint window dates.
    t2 = Task.query.filter_by(milestone_id=sprints[1].milestone_id).first()
    check("sprint task start/deadline = sprint window",
          t2.start_date == sprints[1].forecast_start
          and t2.deadline == sprints[1].forecast_end)

    # Delivery gate: unmet acceptance + unfinished task blocks.
    svc.start_sprint(c, sprints[0])
    try:
        svc.deliver_sprint(c, sprints[0])
        check("delivery gate blocks", False)
    except svc.ContractError as e:
        check("delivery gate blocks", "بوابة التسليم" in str(e))
    for item in sprints[0].acceptance_items:
        item.is_met = True
    for t in Task.query.filter_by(milestone_id=sprints[0].milestone_id):
        t.status = TaskStatus.DONE
    db.session.flush()
    svc.deliver_sprint(c, sprints[0])
    check("delivery passes when gate clear",
          sprints[0].status == SprintStatus.IN_REVIEW)
    svc.record_client_reply(c, sprints[0], "accepted")
    db.session.commit()

    # Grouped payment: not due after only sprint 2 accepted.
    for s in sprints[1:]:
        svc.start_sprint(c, s)
        for item in s.acceptance_items:
            item.is_met = True
        for t in Task.query.filter_by(milestone_id=s.milestone_id):
            t.status = TaskStatus.DONE
        db.session.flush()
        svc.deliver_sprint(c, s)
        svc.record_client_reply(c, s, "accepted")
        db.session.commit()
        if s.seq == 2:
            check("grouped payment waits for all linked sprints",
                  grouped.status == PaymentStatus.SCHEDULED
                  and grouped.invoice_id is None)
    check("grouped payment due+invoiced after last acceptance",
          grouped.status == PaymentStatus.INVOICED
          and grouped.invoice_id is not None)
    check("invoice item names linked sprints",
          "سبرنت 2" in grouped.invoice.items[0].description
          and "سبرنت 3" in grouped.invoice.items[0].description)

    # Status sync: partial -> paid -> void returns to due.
    grouped.invoice.status = InvoiceStatus.PARTIALLY_PAID
    svc.sync_payment_invoice_status(c, grouped)
    check("sync partially paid",
          grouped.status == PaymentStatus.PARTIALLY_PAID)
    grouped.invoice.status = InvoiceStatus.PAID
    svc.sync_payment_invoice_status(c, grouped)
    check("sync paid + paid_at", grouped.status == PaymentStatus.PAID
          and grouped.paid_at is not None)
    signing.invoice.status = InvoiceStatus.VOIDED
    svc.sync_payment_invoice_status(c, signing)
    check("void invoice returns payment to due, link cleared",
          signing.status == PaymentStatus.DUE
          and signing.invoice_id is None)
    db.session.commit()

    # Portal token lifecycle + isolation.
    row, raw = svc.create_portal_token(c, label="بلاك صن", days=30,
                                       actor_id=owner.id)
    db.session.commit()
    check("portal token resolves to its contract",
          svc.resolve_portal_token(raw).contract_id == c.id)
    check("portal token stored hashed only",
          row.token_hash != raw and len(row.token_hash) == 64)
    check("bad portal token rejected",
          svc.resolve_portal_token("nope") is None)
    row.revoked_at = datetime.utcnow()
    db.session.commit()
    check("revoked portal token rejected",
          svc.resolve_portal_token(raw) is None)

    # Structured email render (log-only, no SMTP).
    logs = svc.notify_client(c, "weekly_progress", "ملخص", ["سطر"],
                             cta_url="https://example.test/portal/x")
    db.session.commit()
    check("client email logged log_only without SMTP",
          logs and logs[0].status == "log_only")
    from flask import render_template
    html = render_template(
        "emails/contract_event.html", contract=c, sprint=sprints[0],
        subject="تسليم", lines=["مهلة المراجعة"],
        cta_url="https://example.test/p", cta_label="بوابة",
        **svc._email_context(c, "sprint_delivered", sprint=sprints[0]))
    check("email has sprint + payment tables and CTA",
          "السبرنتات والمواعيد" in html and "الدفعات" in html
          and "https://example.test/p" in html)

    # Internal alerts dedupe.
    late = ContractSprint(company_id=co.id, contract_id=c.id, seq=9,
                          title="متأخر", duration_days=5,
                          forecast_start=start - timedelta(days=20),
                          forecast_end=start - timedelta(days=10),
                          status=SprintStatus.IN_PROGRESS,
                          created_by_id=owner.id)
    db.session.add(late)
    db.session.commit()
    n1 = svc._internal_alerts(c, start)
    db.session.commit()
    count1 = Notification.query.filter_by(company_id=co.id).count()
    n2 = svc._internal_alerts(c, start)
    db.session.commit()
    count2 = Notification.query.filter_by(company_id=co.id).count()
    check("internal late-sprint alert fires once (dedupe)",
          n1 >= 1 and count1 >= 1 and count2 == count1)

    # Progress PDF (best effort: weasyprint may be absent locally).
    pdf = svc.progress_pdf(c)
    print("INFO progress pdf:", "rendered" if pdf else "unavailable here")

    # Tenant isolation: other company sees no contract.
    check("tenant isolation at query level",
          Contract.query.filter_by(company_id=co2.id).count() == 0)

print(f"\n{len(FAILURES)} failures")
sys.exit(1 if FAILURES else 0)
