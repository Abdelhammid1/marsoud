#!/usr/bin/env python3
"""MARSOUD-MOBILE-INVOICES-01 (Abdelhamid 2026-12-17) audit.

Batch 1: mobile invoices + collection. Backend: /api/v1/invoices
list/search/status filters (pending recognition / partial /
overdue / paid / draft), detail with items+payments, tenant
isolation, permission+plan access via can_access, recording a
first payment (full recognition, option A) and a later partial
through the existing record_payment path, explicit-confirmation
guard, and safe refusal of undocumented/documented overrides
(cancelled invoice, more than the remainder). Mobile static:
real routes, prototype chips/labels, developer footer link, no
emoji icons in the invoices surface. Runs on a throwaway SQLite
DB; no real sends (notify defaults off)."""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-mobile-invoices-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []
N = [0]
S = {}


def check(label, cond):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def approx(a, b, tol=0.01):
    return abs(float(a or 0) - float(b or 0)) <= tol


def _get(path, token):
    return app.test_client().get(
        path, headers={"Authorization": f"Bearer {token}"})


def _post(path, token, body):
    return app.test_client().post(
        path, json=body,
        headers={"Authorization": f"Bearer {token}"})


def _json(r):
    return json.loads(r.data.decode("utf-8"))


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

    from app.models import (
        Account, Company, Customer, Invoice, InvoiceItem,
        InvoiceStatus, JournalEntry, JournalLine, Payment,
        PaymentMethod, Plan, User, UserActivityLog, user_companies,
    )
    from app.services.api_tokens import generate_token
    from app.services.invoicing import (
        post_invoice_to_ledger, record_payment, void_invoice)
    from app.services.legal import get_terms_version
    from app.services.numbering import next_number
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__mobinv__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["accounting", "sales", "crm", "settings"])
    plan_no_sales = Plan(code="__mobinv_nosales__", name="P2",
                         name_ar="P2", allowed_subitems=None)
    plan_no_sales.set_modules(["crm", "settings"])
    db.session.add_all([plan, plan_no_sales])
    db.session.flush()

    def make_company(name, sub, plan_row):
        co = Company(
            name=name, base_currency="EGP", vat_rate=14,
            subdomain=sub, plan_id=plan_row.id,
            intended_plan_id=plan_row.id, timezone="Asia/Riyadh",
            weekend_days="4,5",
            invoice_recognition_basis="first_payment",
            subscription_started_at=datetime.utcnow(),
            subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(co)
        db.session.flush()
        seed_default_coa(co.id)
        ensure_roles_ready_for_company(co.id)
        return co

    def make_user(email, company_id, role):
        u = User(email=email, full_name=email.split("@")[0],
                 is_active=True,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        u.set_password("x-password-123")
        db.session.add(u)
        db.session.flush()
        db.session.execute(user_companies.insert().values(
            user_id=u.id, company_id=company_id, role=role))
        return u

    a = make_company("__MOBINV_A__", "mobinva", plan)
    b = make_company("__MOBINV_B__", "mobinvb", plan)
    c = make_company("__MOBINV_C__", "mobinvc", plan_no_sales)
    owner = make_user("mobinv-owner@x.test", a.id, "owner")
    employee = make_user("mobinv-emp@x.test", a.id, "employee")
    owner_b = make_user("mobinv-ownerb@x.test", b.id, "owner")
    owner_c = make_user("mobinv-ownerc@x.test", c.id, "owner")
    cust_a = Customer(company_id=a.id, name="عميل ألفا للفواتير")
    cust_b = Customer(company_id=b.id, name="عميل بيتا للفواتير")
    db.session.add_all([cust_a, cust_b])
    db.session.flush()
    cash = Account.query.filter_by(company_id=a.id, code="1110").first()
    db.session.add(PaymentMethod(
        company_id=a.id, name="cash", name_ar="نقدي",
        account_id=cash.id, is_active=True, is_default=True))
    db.session.commit()
    S.update(
        a=a.id, b=b.id, c=c.id,
        owner_token=generate_token(owner, "mobinv-owner")[0],
        emp_token=generate_token(employee, "mobinv-emp")[0],
        owner_c_token=generate_token(owner_c, "mobinv-ownerc")[0],
    )

    def make_invoice(company, cust, price=1000.0, due_days=30,
                     send=True):
        inv = Invoice(
            company_id=company.id,
            number=next_number(company.id, "INVOICE"),
            customer_id=cust.id, issue_date=date.today(),
            due_date=date.today() + timedelta(days=due_days),
            currency="EGP", tax_rate=14,
            status=InvoiceStatus.DRAFT, created_by_id=owner.id)
        db.session.add(inv)
        db.session.flush()
        db.session.add(InvoiceItem(
            invoice_id=inv.id, company_id=company.id,
            description="خدمة تنفيذ", quantity=1,
            unit_price=price, line_total=price))
        inv.recalc()
        db.session.commit()
        if send:
            post_invoice_to_ledger(inv, created_by=owner.id)
            inv.status = InvoiceStatus.SENT
            db.session.commit()
            db.session.refresh(inv)
        return inv

    inv_pending = make_invoice(a, cust_a)                 # 1140
    inv_overdue = make_invoice(a, cust_a, 500, due_days=-5)  # 570
    inv_partial = make_invoice(a, cust_a, 1000)           # 1140
    record_payment(inv_partial, 400, method="cash",
                   created_by=owner.id, notify=False)
    inv_paid = make_invoice(a, cust_a, 500)               # 570
    record_payment(inv_paid, 570, method="cash",
                   created_by=owner.id, notify=False)
    inv_draft = make_invoice(a, cust_a, 200, send=False)
    inv_cancelled = make_invoice(a, cust_a, 300)
    void_invoice(inv_cancelled, "إلغاء للاختبار", owner.id)
    inv_b = make_invoice(b, cust_b, 700)
    db.session.commit()
    for inv in (inv_pending, inv_overdue, inv_partial, inv_paid,
                inv_draft, inv_cancelled, inv_b):
        db.session.refresh(inv)

    def journals(company_id, invoice_id=None):
        q = JournalEntry.query.filter_by(company_id=company_id)
        if invoice_id:
            q = q.filter_by(source_id=invoice_id)
        return q.order_by(JournalEntry.id).all()

    def trial_balance(company_id):
        rows = (db.session.query(JournalLine)
                .join(JournalEntry,
                      JournalLine.entry_id == JournalEntry.id)
                .filter(JournalEntry.company_id == company_id).all())
        return (round(sum(float(r.debit or 0) for r in rows), 2),
                round(sum(float(r.credit or 0) for r in rows), 2))

    def acct_balance(company_id, code):
        acc = Account.query.filter_by(
            company_id=company_id, code=code).first()
        rows = JournalLine.query.filter_by(account_id=acc.id).all()
        return round(sum(float(r.debit or 0) - float(r.credit or 0)
                         for r in rows), 2)

    base = f"/api/v1/invoices?company_id={a.id}"

    # 1) List is company-scoped, with summary + filter counts.
    r = _get(base, S["owner_token"])
    check("list 200 for owner", r.status_code == 200)
    data = _json(r)
    ids = {i["id"] for i in data["invoices"]}
    check("list shows only company A invoices",
          inv_b.id not in ids and inv_pending.id in ids
          and data["total"] == 6)
    summary = {s["currency"]: s
               for s in data["summary_by_currency"]}["EGP"]
    check("summary outstanding/collected/overdue reconcile",
          approx(summary["outstanding"], 1140 + 570 + 740)
          and approx(summary["collected"], 400 + 570)
          and approx(summary["overdue"], 570))
    counts = data["filter_counts"]
    check("filter counts", counts["pending_recognition"] == 2
          and counts["partial"] == 1 and counts["overdue"] == 1
          and counts["paid"] == 1 and counts["draft"] == 1)
    pending_row = next(i for i in data["invoices"]
                       if i["id"] == inv_pending.id)
    check("pending row labelled لم تُرحّل بعد — بانتظار أول دفعة",
          pending_row["recognition_pending"] is True
          and "لم تُرحّل بعد" in pending_row["status_label_ar"]
          and pending_row["can_record_payment"] is True)

    # 2) Each status filter.
    def filtered(key):
        rr = _get(f"{base}&filter={key}", S["owner_token"])
        return {i["id"] for i in _json(rr)["invoices"]}

    check("filter pending_recognition",
          filtered("pending_recognition")
          == {inv_pending.id, inv_overdue.id})
    check("filter partial", filtered("partial") == {inv_partial.id})
    check("filter overdue", filtered("overdue") == {inv_overdue.id})
    check("filter paid", filtered("paid") == {inv_paid.id})
    check("filter draft", filtered("draft") == {inv_draft.id})
    r = _get(f"{base}&filter=nope", S["owner_token"])
    check("unknown filter refused", r.status_code == 400)

    # 3) Search by number and customer name.
    r = _get(f"{base}&q={inv_pending.number}", S["owner_token"])
    check("search by number", _json(r)["total"] == 1)
    r = _get(f"{base}&q=ألفا", S["owner_token"])
    check("search by customer", _json(r)["total"] == 6)
    r = _get(f"{base}&customer_id={cust_b.id}", S["owner_token"])
    check("customer filter stays tenant-scoped",
          _json(r)["total"] == 0)

    # 4) Detail: items, payments, methods; cross-tenant 404.
    r = _get(f"/api/v1/invoices/{inv_partial.id}?company_id={a.id}",
             S["owner_token"])
    detail = _json(r)["invoice"]
    check("detail has items + payments + payment methods",
          len(detail["items"]) == 1
          and len(detail["payments"]) == 1
          and approx(detail["payments"][0]["amount"], 400)
          and detail["payment_methods"][0]["name"] == "نقدي"
          and approx(detail["remaining"], 740))
    r = _get(f"/api/v1/invoices/{inv_b.id}?company_id={a.id}",
             S["owner_token"])
    check("cross-tenant detail is 404", r.status_code == 404)
    r = _post(f"/api/v1/invoices/{inv_b.id}/payments"
              f"?company_id={a.id}", S["owner_token"],
              {"amount": 10, "confirm": True})
    check("cross-tenant payment is 404", r.status_code == 404)

    # 5) Permission + plan gates.
    r = _get(base, S["emp_token"])
    check("employee without invoices permission denied list",
          r.status_code == 403)
    r = _post(f"/api/v1/invoices/{inv_pending.id}/payments"
              f"?company_id={a.id}", S["emp_token"],
              {"amount": 10, "confirm": True})
    check("employee denied recording payment", r.status_code == 403)
    r = _get(f"/api/v1/invoices?company_id={c.id}",
             S["owner_c_token"])
    check("plan without sales module denied (can_access)",
          r.status_code == 403)

    # 6) Explicit-confirmation guard: no confirm, no payment.
    pay_url = (f"/api/v1/invoices/{inv_pending.id}/payments"
               f"?company_id={a.id}")
    r = _post(pay_url, S["owner_token"], {"amount": 400})
    body = _json(r)
    check("payment without confirm refused with summary",
          r.status_code == 400
          and body.get("code") == "confirmation_required"
          and body["summary"]["will_recognize_on_first_payment"]
          is True
          and approx(body["summary"]["remaining_after"], 740))
    check("no payment/journal created before confirmation",
          Payment.query.filter_by(
              invoice_id=inv_pending.id).count() == 0
          and len(journals(a.id, inv_pending.id)) == 0)

    # 7) First partial payment via API: full recognition (option A).
    revenue_before = acct_balance(a.id, "4100")
    r = _post(pay_url, S["owner_token"],
              {"amount": 400, "method": "cash", "confirm": True})
    body = _json(r)
    check("first payment 201 + recognized_now",
          r.status_code == 201 and body["recognized_now"] is True
          and body["invoice"]["status"] == "PARTIALLY_PAID"
          and approx(body["invoice"]["remaining"], 740))
    entries = journals(a.id, inv_pending.id)
    check("exactly one compound recognition entry, balanced",
          len(entries) == 1
          and approx(sum(float(l.debit or 0) for l in entries[0].lines),
                     sum(float(l.credit or 0)
                         for l in entries[0].lines)))
    check("full revenue recognised at first payment",
          approx(acct_balance(a.id, "4100") - revenue_before, -1000))
    db.session.refresh(inv_pending)
    check("invoice recognised state stamped",
          inv_pending.recognized_at is not None
          and approx(inv_pending.recognized_amount, 1140))

    # 8) Later payment settles AR only, to PAID; books balance.
    r = _post(pay_url, S["owner_token"],
              {"amount": 740, "method": "bank", "confirm": True})
    body = _json(r)
    check("second payment completes invoice",
          r.status_code == 201
          and body["recognized_now"] is False
          and body["invoice"]["status"] == "PAID"
          and approx(body["invoice"]["remaining"], 0))
    check("revenue not recognised twice",
          approx(acct_balance(a.id, "4100") - revenue_before, -1000)
          and len(journals(a.id, inv_pending.id)) == 2)
    d, cr = trial_balance(a.id)
    check(f"trial balance balanced ({d}={cr})", approx(d, cr))

    # 9) Overrides refused safely: undocumented and documented.
    over_url = (f"/api/v1/invoices/{inv_overdue.id}/payments"
                f"?company_id={a.id}")
    r = _post(over_url, S["owner_token"],
              {"amount": 9999, "confirm": True})
    check("over-remaining without reason refused (undocumented)",
          r.status_code == 422
          and _json(r).get("code") == "override_reason_required")
    cancel_url = (f"/api/v1/invoices/{inv_cancelled.id}/payments"
                  f"?company_id={a.id}")
    r = _post(cancel_url, S["owner_token"],
              {"amount": 10, "confirm": True})
    check("paying cancelled invoice without reason refused",
          r.status_code == 422
          and _json(r).get("code") == "override_reason_required")
    draft_url = (f"/api/v1/invoices/{inv_draft.id}/payments"
                 f"?company_id={a.id}")
    r = _post(draft_url, S["owner_token"],
              {"amount": 10, "confirm": True})
    check("paying never-sent draft refused", r.status_code == 422)
    journals_before = len(journals(a.id))
    r = _post(cancel_url, S["owner_token"],
              {"amount": 10, "confirm": True,
               "override_reason": "العميل دفع بالخطأ بعد الإلغاء"})
    check("documented override still refused safely",
          r.status_code == 422
          and _json(r).get("code") == "override_not_allowed")
    check("override attempts created no payment and no journal",
          Payment.query.filter_by(
              invoice_id=inv_cancelled.id).count() == 0
          and Payment.query.filter_by(
              invoice_id=inv_overdue.id).count() == 0
          and len(journals(a.id)) == journals_before)
    logged = [row for row in UserActivityLog.query.filter_by(
        company_id=a.id, entity_type="invoice").all()
        if "override_reason" in str(row.extra_data or "")]
    check("documented override reason recorded in activity log",
          len(logged) >= 1)

    # 10) Mobile static surface.
    live = "\n".join(
        p.read_text() for p in (ROOT / "mobile/lib").rglob("*.dart")
        if "features_new" not in str(p))
    inv_dart = (ROOT / "mobile/lib/features/invoices/"
                "invoices_screen.dart").read_text()
    repo_dart = (ROOT / "mobile/lib/data/"
                 "invoices_repository.dart").read_text()
    check("real invoice routes wired",
          "'/invoices'" in live and "'/invoices/:id'" in live
          and "InvoicesScreen" in live
          and "InvoiceDetailScreen" in live)
    check("prototype chips + recognition label present",
          all(label in inv_dart for label in (
              "لم تُرحّل بعد", "مدفوعة جزئيًا", "متأخرة",
              "مدفوعة", "مسودة", "مستحق التحصيل",
              "تسجيل أول دفعة وترحيل الفاتورة",
              "تأكيد تسجيل الدفعة")))
    check("repository sends explicit confirm",
          "'confirm': true" in repo_dart
          and "/api/v1/invoices" in repo_dart)
    check("developer footer link verbatim",
          "تطوير " in live and "منصتي" in live
          and "https://manasety.ai/business?utm_source=Marsoudapp"
          in live)
    emoji = [ch for ch in inv_dart + repo_dart if ord(ch) >= 0x1F300]
    check("no emoji icons in invoices surface", not emoji)
    check("guided invoices placeholder removed",
          "الفواتير تعمل على الويب الآن" not in live)

    print(f"\n{N[0]} checks, {len(FAILURES)} failures")
    if FAILURES:
        print("FAILED:", *FAILURES, sep="\n - ")
        sys.exit(1)
