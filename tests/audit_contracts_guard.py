#!/usr/bin/env python3
"""MARSOUD-CONTRACTS-GUARD-01 (Abdelhamid 2026-12-17) — manual-action
guard + automation audit: no silent one-click external/financial
effect (confirm + documented reason server-side), payment due is
automatic on acceptance/implicit acceptance and emails exactly
once, safe revert of a mistaken manual due."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-contracts-guard-audit-")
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
        ContractPayment, ContractEmailLog, SprintStatus, PaymentStatus,
        Invoice, InvoiceStatus, Plan,
    )
    from app.models.user import user_companies
    from app.services import contracts as svc
    from app.services.legal import get_terms_version

    plan = Plan(code="__guard_wide__", name="Wide", name_ar="كاملة",
                allowed_subitems=None)
    plan.set_modules(["accounting", "sales", "purchases", "crm", "hr",
                      "reports", "settings", "contracts"])
    db.session.add(plan)
    db.session.flush()
    co = Company(name="منصتي", base_currency="EGP", weekend_days="4,5",
                 plan_id=plan.id, intended_plan_id=plan.id)
    db.session.add(co)
    db.session.flush()
    owner = User(email="owner@x.test", full_name="Owner", is_active=True,
                 status=UserStatus.ACTIVE.value,
                 email_verified_at=datetime.utcnow(), password_hash="x",
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
    db.session.add(owner)
    db.session.flush()
    db.session.execute(user_companies.insert().values(
        user_id=owner.id, company_id=co.id, role="owner"))
    cust = Customer(company_id=co.id, name="بلاك صن",
                    email="client@x.test")
    db.session.add(cust)
    db.session.flush()
    start = date.today()
    while start.weekday() != 0:
        start += timedelta(days=1)
    c = Contract(company_id=co.id, customer_id=cust.id, title="وايت مون",
                 value=Decimal("200000"), currency="EGP",
                 start_date=start, created_by_id=owner.id)
    db.session.add(c)
    db.session.flush()
    svc.ensure_project(c, owner.id)
    s1 = ContractSprint(company_id=co.id, contract_id=c.id, seq=1,
                        title="سبرنت 1 — الأساس", duration_days=5,
                        created_by_id=owner.id)
    s2 = ContractSprint(company_id=co.id, contract_id=c.id, seq=2,
                        title="سبرنت 2 — الأدوار", duration_days=5,
                        created_by_id=owner.id)
    db.session.add_all([s1, s2])
    db.session.flush()
    pay = ContractPayment(company_id=co.id, contract_id=c.id,
                          title="دفعة قبول السبرنت 1",
                          amount=Decimal("20000"),
                          trigger="on_acceptance",
                          created_by_id=owner.id)
    signing = ContractPayment(company_id=co.id, contract_id=c.id,
                              title="دفعة التوقيع",
                              amount=Decimal("40000"),
                              trigger="fixed_date", due_date=date.today(),
                              created_by_id=owner.id)
    db.session.add_all([pay, signing])
    db.session.commit()
    svc.link_payment_sprints(c, pay, [s1.id])
    svc.activate_contract(c, owner.id)
    db.session.commit()

    def due_emails():
        return ContractEmailLog.query.filter_by(
            contract_id=c.id, event_type="payment_due").count()

    # Signing payment auto-due at activation, exactly one email.
    check("signing payment auto due + draft invoice",
          signing.status == PaymentStatus.INVOICED
          and signing.invoice_id is not None)
    check("signing due email once", due_emails() == 1)
    svc.mark_payment_due(c, signing, start, reason="تفعيل العقد")
    db.session.commit()
    check("mark_payment_due idempotent (no second email)",
          due_emails() == 1)

    # Guard: manual due before acceptance refused without confirm,
    # and with confirm but no reason.
    for label, kw in [("no confirm", {}),
                      ("confirm no reason", {"confirm": True})]:
        try:
            svc.manual_payment_status(c, pay, PaymentStatus.DUE, **kw)
            check(f"manual due refused ({label})", False)
        except svc.ContractError:
            db.session.rollback()
            check(f"manual due refused ({label})", True)
    check("payment still scheduled + no email",
          pay.status == PaymentStatus.SCHEDULED and due_emails() == 1)
    met, warning = svc.payment_trigger_met(c, pay)
    check("trigger not met warning", not met and "لم يُقبل" in warning)

    # Documented override works, is labelled manual, emails once.
    svc.manual_payment_status(c, pay, PaymentStatus.DUE, confirm=True,
                              reason="اتفاق شفهي موثق مع العميل")
    db.session.commit()
    check("manual override due + draft invoice + email",
          pay.status == PaymentStatus.INVOICED
          and pay.invoice_id is not None and due_emails() == 2)
    origin = svc.payment_origin(c, pay)
    check("origin badge manual with reason",
          origin["origin"] == "manual"
          and "اتفاق شفهي" in origin["reason"])

    # Safe revert: back to scheduled, draft invoice cancelled.
    inv_id = pay.invoice_id
    try:
        svc.revert_payment(c, pay)
        check("revert refused without confirm", False)
    except svc.ContractError:
        db.session.rollback()
        check("revert refused without confirm", True)
    svc.revert_payment(c, pay, confirm=True, reason="استحقاق بالخطأ")
    db.session.commit()
    check("revert to scheduled + draft cancelled",
          pay.status == PaymentStatus.SCHEDULED
          and pay.invoice_id is None
          and db.session.get(Invoice, inv_id).status
          == InvoiceStatus.CANCELLED)

    # Automation: explicit acceptance makes it due + one email.
    svc.start_sprint(c, s1)
    svc.deliver_sprint(c, s1, force=True)
    db.session.commit()
    before = due_emails()
    svc.record_client_reply(c, s1, "accepted")
    db.session.commit()
    check("acceptance auto due + invoice + one email",
          pay.status == PaymentStatus.INVOICED
          and pay.invoice_id is not None
          and due_emails() == before + 1)
    check("origin automatic after acceptance",
          svc.payment_origin(c, pay)["origin"] == "automatic")
    svc.accept_sprint(c, s1)
    db.session.commit()
    check("re-accept does not re-email", due_emails() == before + 1)

    # Posted invoice cannot be reverted.
    pay.invoice.status = InvoiceStatus.SENT
    db.session.commit()
    try:
        svc.revert_payment(c, pay, confirm=True, reason="x")
        check("revert refused for posted invoice", False)
    except svc.ContractError:
        db.session.rollback()
        check("revert refused for posted invoice", True)
    pay.invoice.status = InvoiceStatus.DRAFT
    db.session.commit()

    # Implicit acceptance via cron: deliver s2, jump past deadline+3.
    pay2 = ContractPayment(company_id=co.id, contract_id=c.id,
                           title="دفعة قبول السبرنت 2",
                           amount=Decimal("20000"),
                           trigger="on_acceptance",
                           created_by_id=owner.id)
    db.session.add(pay2)
    db.session.commit()
    svc.link_payment_sprints(c, pay2, [s2.id])
    svc.start_sprint(c, s2)
    delivery = svc.deliver_sprint(c, s2, force=True)
    db.session.commit()
    rest = svc._rest(c)
    implicit_day = svc.add_business_days(delivery.review_deadline, 4, rest)
    before = due_emails()
    svc.process_contract_reminders(today=implicit_day)
    db.session.expire_all()
    check("implicit acceptance after deadline+3 business days",
          db.session.get(ContractSprint, s2.id).status
          == SprintStatus.ACCEPTED
          and db.session.get(ContractSprint, s2.id).accepted_by
          == "implicit")
    check("implicit acceptance auto due + one email",
          db.session.get(ContractPayment, pay2.id).status
          == PaymentStatus.INVOICED and due_emails() == before + 1)
    svc.process_contract_reminders(today=implicit_day)
    check("cron rerun does not re-email", due_emails() == before + 1)

    # HTTP guard: manual status POST without confirm -> 422, no change.
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(owner.id)
        sess["active_company_id"] = co.id
    hdr = {"X-Requested-With": "XMLHttpRequest"}
    from flask import url_for
    with app.test_request_context():
        url = url_for("contracts.payment_status", contract_id=c.id,
                      payment_id=pay2.id)
        digest_url = url_for("contracts.weekly_digest", contract_id=c.id)
        detail_url = url_for("contracts.detail", contract_id=c.id)
    resp = client.post(url, data={"status": "paid"}, headers=hdr)
    check("http manual paid without confirm refused 422",
          resp.status_code == 422 and not resp.get_json()["ok"])
    resp = client.post(digest_url, headers=hdr)
    check("http digest without confirm refused 422",
          resp.status_code == 422)
    resp = client.get(detail_url)
    html = resp.get_data(as_text=True)
    check("detail shows guard modal + origin badge + revert",
          resp.status_code == 200 and "cx-guard" in html
          and "يدوي" in html
          and "تراجع عن الاستحقاق" in html)

print(f"\n{len(FAILURES)} failures")
sys.exit(1 if FAILURES else 0)
