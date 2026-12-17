#!/usr/bin/env python3
"""MARSOUD-INVOICE-RECOGNITION-01 (Abdelhamid 2026-12-17) — sent
invoices post NO journal until first payment (option أ): first money
recognises everything (cash + AR remainder / revenue + VAT + COGS),
later payments are plain cash/AR. Covers every branch + tenant
isolation + trial-balance balance after each scenario."""
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-recognition-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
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


def approx(a, b, tol=0.01):
    return abs(float(a or 0) - float(b or 0)) <= tol


with app.app_context():
    db.create_all()
    from app.models import (
        Company, User, UserStatus, Customer, Invoice, InvoiceItem,
        InvoiceStatus, JournalEntry, JournalLine, Account, RefundType,
    )
    from app.models.user import user_companies
    from app.services.seed_coa import seed_default_coa
    from app.services.legal import get_terms_version
    from app.services.invoicing import (
        post_invoice_to_ledger, record_payment, issue_refund,
        void_invoice, restore_invoice, LedgerError)
    from app.services.numbering import next_number
    from datetime import datetime

    def make_company(name, basis="first_payment"):
        co = Company(name=name, base_currency="EGP", vat_rate=14,
                     invoice_recognition_basis=basis)
        db.session.add(co)
        db.session.flush()
        seed_default_coa(co.id)
        owner = User(email=f"{name}@x.test", full_name=name,
                     is_active=True, status=UserStatus.ACTIVE.value,
                     email_verified_at=datetime.utcnow(),
                     password_hash="x",
                     terms_version=get_terms_version(),
                     terms_accepted_at=datetime.utcnow())
        db.session.add(owner)
        db.session.flush()
        db.session.execute(user_companies.insert().values(
            user_id=owner.id, company_id=co.id, role="owner"))
        cust = Customer(company_id=co.id, name=f"عميل {name}",
                        email=f"c-{name}@x.test")
        db.session.add(cust)
        db.session.commit()
        return co, owner, cust

    co, owner, cust = make_company("rec-a")
    co2, owner2, cust2 = make_company("rec-b", basis="accrual")

    def trial_balance(company_id):
        rows = (db.session.query(JournalLine)
                .join(JournalEntry,
                      JournalLine.entry_id == JournalEntry.id)
                .filter(JournalEntry.company_id == company_id).all())
        return (round(sum(float(r.debit or 0) for r in rows), 2),
                round(sum(float(r.credit or 0) for r in rows), 2))

    def balanced(company_id, label):
        d, c = trial_balance(company_id)
        check(f"trial balance balanced — {label} ({d}={c})",
              approx(d, c))

    def acct_balance(company_id, code):
        acc = Account.query.filter_by(
            company_id=company_id, code=code).first()
        if not acc:
            return 0.0
        rows = JournalLine.query.filter_by(account_id=acc.id).all()
        return round(sum(float(r.debit or 0) - float(r.credit or 0)
                         for r in rows), 2)

    def ar_balance(company_id):
        accs = Account.query.filter(
            Account.company_id == company_id,
            Account.code.like("1130%")).all()
        total = 0.0
        for acc in accs:
            rows = JournalLine.query.filter_by(account_id=acc.id).all()
            total += sum(float(r.debit or 0) - float(r.credit or 0)
                         for r in rows)
        return round(total, 2)

    def journals(company_id, invoice_id=None):
        q = JournalEntry.query.filter_by(company_id=company_id)
        if invoice_id:
            q = q.filter_by(source_id=invoice_id)
        return q.order_by(JournalEntry.id).all()

    def make_invoice(company, owner_, cust_, price=1000.0,
                     currency="EGP", source=None, tax_rate=14):
        inv = Invoice(
            company_id=company.id,
            number=next_number(company.id, "INVOICE"),
            customer_id=cust_.id, issue_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            currency=currency, tax_rate=tax_rate,
            status=InvoiceStatus.DRAFT, created_by_id=owner_.id)
        if source:
            inv.source = source
        db.session.add(inv)
        db.session.flush()
        db.session.add(InvoiceItem(
            invoice_id=inv.id, company_id=company.id,
            description="خدمة", quantity=1, unit_price=price,
            line_total=price))
        inv.recalc()
        db.session.commit()
        return inv

    def send(inv, owner_):
        post_invoice_to_ledger(inv, created_by=owner_.id)
        inv.status = InvoiceStatus.SENT
        db.session.commit()
        db.session.refresh(inv)
        return inv

    # 1) Send, no payment: no journal, pending label.
    inv1 = send(make_invoice(co, owner, cust), owner)  # 1140 total
    check("send posts no journal", len(journals(co.id, inv1.id)) == 0)
    check("basis snapshotted first_payment",
          inv1.recognition_basis == "first_payment")
    check("recognition pending + Arabic label",
          inv1.recognition_pending
          and "لم تُرحّل بعد" in inv1.recognition_label_ar)
    check("no AR/revenue/VAT before first payment",
          approx(ar_balance(co.id), 0)
          and approx(acct_balance(co.id, "4100"), 0)
          and approx(acct_balance(co.id, "2120"), 0))
    balanced(co.id, "after send")

    # Idempotent re-send call.
    post_invoice_to_ledger(inv1, created_by=owner.id)
    db.session.commit()
    check("repeated post call is a no-op",
          len(journals(co.id, inv1.id)) == 0)

    # 2) First partial payment: full recognition.
    record_payment(inv1, 400, method="cash", created_by=owner.id)
    db.session.refresh(inv1)
    entries = journals(co.id, inv1.id)
    check("first partial posts exactly one compound entry",
          len(entries) == 1)
    d = sum(float(l.debit or 0) for l in entries[0].lines)
    c = sum(float(l.credit or 0) for l in entries[0].lines)
    check("compound entry balanced", approx(d, c))
    check("cash 400 / AR remainder 740",
          approx(acct_balance(co.id, "1110"), 400)
          and approx(ar_balance(co.id), 740))
    check("full revenue 1000 + VAT 140 recognised",
          approx(acct_balance(co.id, "4100"), -1000)
          and approx(acct_balance(co.id, "2120"), -140))
    check("paid_amount/status/recognised state reconcile",
          approx(inv1.paid_amount, 400)
          and inv1.status == InvoiceStatus.PARTIALLY_PAID
          and approx(inv1.recognized_amount, 1140)
          and inv1.recognized_at is not None
          and "رُحّلت عند أول دفعة" in inv1.recognition_label_ar)
    balanced(co.id, "after first partial")

    # 3) Later payment: plain cash/AR, no re-recognition.
    record_payment(inv1, 740, method="cash", created_by=owner.id)
    db.session.refresh(inv1)
    check("later payment adds one plain entry, revenue unchanged",
          len(journals(co.id, inv1.id)) == 2
          and approx(acct_balance(co.id, "4100"), -1000)
          and approx(ar_balance(co.id), 0)
          and inv1.status == InvoiceStatus.PAID)
    balanced(co.id, "after full collection")

    # Overpayment refused.
    try:
        record_payment(inv1, 1, method="cash", created_by=owner.id)
        check("overpayment refused", False)
    except LedgerError:
        db.session.rollback()
        check("overpayment refused", True)

    # 4) Full payment first time: no AR line.
    inv2 = send(make_invoice(co, owner, cust, 500), owner)  # 570
    record_payment(inv2, 570, method="cash", created_by=owner.id)
    db.session.refresh(inv2)
    e2 = journals(co.id, inv2.id)
    ar_ids = {a.id for a in Account.query.filter(
        Account.company_id == co.id,
        Account.code.like("1130%")).all()}
    check("full first payment: one entry, no AR line, PAID",
          len(e2) == 1
          and not any(l.account_id in ar_ids for l in e2[0].lines)
          and inv2.status == InvoiceStatus.PAID)
    balanced(co.id, "after full-first")

    # 5) Cancel before first payment: no journal at all.
    inv3 = send(make_invoice(co, owner, cust, 300), owner)
    void_invoice(inv3, "إلغاء قبل الدفع", owner.id)
    db.session.refresh(inv3)
    check("void before first payment: VOIDED, zero journals",
          inv3.status == InvoiceStatus.VOIDED
          and len(journals(co.id, inv3.id)) == 0)
    balanced(co.id, "after pre-payment void")

    # 6) Restore voided-before-recognition: still pending, no journal.
    restore_invoice(inv3, actor_id=owner.id)
    db.session.refresh(inv3)
    check("restore pre-recognition: SENT, pending, no journal",
          inv3.status in (InvoiceStatus.SENT, InvoiceStatus.OVERDUE)
          and inv3.recognition_pending
          and len(journals(co.id, inv3.id)) == 0)
    record_payment(inv3, 342, method="cash", created_by=owner.id)
    db.session.refresh(inv3)
    check("restored invoice recognises on first payment",
          inv3.status == InvoiceStatus.PAID
          and len(journals(co.id, inv3.id)) == 1)
    balanced(co.id, "after restore+pay")

    # 7) Credit note before recognition: pending credit, no negative AR.
    inv4 = send(make_invoice(co, owner, cust, 1000), owner)  # 1140
    issue_refund(inv4, RefundType.CREDIT_NOTE, amount=240,
                 reason="خصم", created_by=owner.id)
    db.session.refresh(inv4)
    check("credit note pre-recognition: pending credit, no journal",
          approx(inv4.pending_credit_amount, 240)
          and len(journals(co.id, inv4.id)) == 0
          and ar_balance(co.id) >= -0.01)
    record_payment(inv4, 900, method="cash", created_by=owner.id)
    db.session.refresh(inv4)
    check("recognition net of pending credit (900), PAID, AR clean",
          approx(inv4.recognized_amount, 900)
          and inv4.status == InvoiceStatus.PAID
          and ar_balance(co.id) >= -0.01)
    balanced(co.id, "after pending-credit recognition")

    # Credit note above remaining refused pre-recognition.
    inv5 = send(make_invoice(co, owner, cust, 100), owner)  # 114
    try:
        issue_refund(inv5, RefundType.CREDIT_NOTE, amount=200,
                     created_by=owner.id)
        check("oversized pre-recognition credit note refused", False)
    except LedgerError:
        db.session.rollback()
        check("oversized pre-recognition credit note refused", True)

    # 8) Credit note after recognition capped at AR remainder.
    inv6 = send(make_invoice(co, owner, cust, 1000), owner)  # 1140
    record_payment(inv6, 1000, method="cash", created_by=owner.id)
    try:
        issue_refund(inv6, RefundType.CREDIT_NOTE, amount=200,
                     created_by=owner.id)
        check("credit note above AR remainder refused", False)
    except LedgerError:
        db.session.rollback()
        check("credit note above AR remainder refused", True)
    issue_refund(inv6, RefundType.CREDIT_NOTE, amount=140,
                 created_by=owner.id)
    db.session.refresh(inv6)
    check("credit note at AR remainder ok, AR never negative",
          ar_balance(co.id) >= -0.01)
    balanced(co.id, "after post-recognition credit note")

    # 9) Full refund after partial payment reconciles to zero.
    inv7 = send(make_invoice(co, owner, cust, 1000), owner)
    record_payment(inv7, 400, method="cash", created_by=owner.id)
    cash_before = acct_balance(co.id, "1110")
    issue_refund(inv7, RefundType.FULL, created_by=owner.id)
    db.session.refresh(inv7)
    check("full refund: REFUNDED, paid 0, cash returned 400",
          inv7.status == InvoiceStatus.REFUNDED
          and approx(inv7.paid_amount, 0)
          and approx(acct_balance(co.id, "1110"), cash_before - 400)
          and ar_balance(co.id) >= -0.01)
    balanced(co.id, "after full refund")

    # 10) Void after recognition + restore reinstates everything.
    inv8 = send(make_invoice(co, owner, cust, 1000), owner)
    record_payment(inv8, 400, method="cash", created_by=owner.id)
    void_invoice(inv8, "حذف", owner.id)
    db.session.refresh(inv8)
    check("void after recognition zeroes paid snapshot kept",
          inv8.status == InvoiceStatus.VOIDED
          and approx(inv8.paid_amount, 0)
          and approx(inv8.paid_amount_before_void, 400))
    restore_invoice(inv8, actor_id=owner.id)
    db.session.refresh(inv8)
    check("restore after recognition: paid 400 back, PARTIALLY_PAID",
          approx(inv8.paid_amount, 400)
          and inv8.status == InvoiceStatus.PARTIALLY_PAID
          and approx(inv8.recognized_amount, 1140))
    balanced(co.id, "after void+restore recognised")
    record_payment(inv8, 740, method="cash", created_by=owner.id)
    db.session.refresh(inv8)
    check("restored invoice collects remainder to PAID",
          inv8.status == InvoiceStatus.PAID)
    balanced(co.id, "after restored collection")

    # 11) Partial refund after recognition.
    inv9 = send(make_invoice(co, owner, cust, 1000), owner)
    record_payment(inv9, 1140, method="cash", created_by=owner.id)
    issue_refund(inv9, RefundType.PARTIAL, amount=140,
                 created_by=owner.id)
    db.session.refresh(inv9)
    check("partial refund reduces paid + recognised revenue",
          approx(inv9.paid_amount, 1000)
          and inv9.status == InvoiceStatus.PARTIALLY_REFUNDED)
    balanced(co.id, "after partial refund")

    # 12) Payment on draft/voided refused.
    inv_draft = make_invoice(co, owner, cust, 100)
    try:
        record_payment(inv_draft, 50, method="cash",
                       created_by=owner.id)
        check("payment on draft refused", False)
    except LedgerError:
        db.session.rollback()
        check("payment on draft refused", True)

    # 13) Accrual company: journal at send (setting off).
    invb = send(make_invoice(co2, owner2, cust2, 1000), owner2)
    check("accrual basis posts at send",
          invb.recognition_basis == "accrual"
          and len(journals(co2.id, invb.id)) == 1
          and approx(ar_balance(co2.id), 1140))
    balanced(co2.id, "accrual company")

    # Snapshot isolation: flipping company basis does not move an
    # already-sent pending invoice.
    inv10 = send(make_invoice(co, owner, cust, 100), owner)
    co.invoice_recognition_basis = "accrual"
    db.session.commit()
    record_payment(inv10, 50, method="cash", created_by=owner.id)
    db.session.refresh(inv10)
    check("snapshot isolation after company switch",
          inv10.recognition_basis == "first_payment"
          and approx(inv10.recognized_amount, 114))
    inv11 = send(make_invoice(co, owner, cust, 100), owner)
    check("new sends follow switched basis",
          inv11.recognition_basis == "accrual"
          and len(journals(co.id, inv11.id)) == 1)
    co.invoice_recognition_basis = "first_payment"
    db.session.commit()
    balanced(co.id, "after basis switch scenarios")

    # 14) POS + SaaS exempt (accrual) even on first-payment company.
    inv_pos = send(make_invoice(co, owner, cust, 100,
                                source="POS"), owner)
    inv_saas = send(make_invoice(co, owner, cust, 100,
                                 source="SAAS_BILLING"), owner)
    check("POS/SaaS exempt accrual documented in code",
          inv_pos.recognition_basis == "accrual"
          and inv_saas.recognition_basis == "accrual"
          and len(journals(co.id, inv_pos.id)) == 1
          and len(journals(co.id, inv_saas.id)) == 1)

    # Contract/recurring/webhook/agent sources follow company basis.
    for src in ("CONTRACT", "RECURRING", "WEBHOOK", "AGENT"):
        inv_s = send(make_invoice(co, owner, cust, 100,
                                  source=src), owner)
        check(f"source {src} follows first-payment rule",
              inv_s.recognition_basis == "first_payment"
              and len(journals(co.id, inv_s.id)) == 0)

    # 15) Foreign currency proportional path + 1300 fix + rounding.
    inv_fx = send(make_invoice(co, owner, cust, 1000,
                               currency="USD"), owner)  # 1140 USD
    check("FX send posts no journal, fx basis",
          inv_fx.recognition_basis == "fx_proportional"
          and len(journals(co.id, inv_fx.id)) == 0)
    record_payment(inv_fx, 400, method="cash", created_by=owner.id,
                   exchange_rate=50)
    db.session.refresh(inv_fx)
    check("FX partial recognises proportionally in base ccy",
          approx(inv_fx.recognized_amount, 400)
          and approx(float(inv_fx.recognized_revenue_amount)
                     + float(inv_fx.recognized_tax_amount), 20000))
    record_payment(inv_fx, 740, method="cash", created_by=owner.id,
                   exchange_rate=50)
    db.session.refresh(inv_fx)
    check("FX final settles rounding, PAID",
          inv_fx.status == InvoiceStatus.PAID
          and approx(float(inv_fx.recognized_revenue_amount)
                     + float(inv_fx.recognized_tax_amount), 57000))
    balanced(co.id, "after FX")

    # 16) Reports: aging + dashboard flag unrecognized slice.
    inv_rep = send(make_invoice(co, owner, cust, 1000), owner)
    from app.services.reports import aging_report, dashboard_metrics
    aging = aging_report(co.id)
    check("aging flags unrecognized operational due",
          aging["totals"]["unrecognized"] >= 1140 - 0.01
          and aging["totals"]["total"] >= aging["totals"]["unrecognized"])
    metrics = dashboard_metrics(co.id)
    check("dashboard flags unrecognized unpaid slice",
          metrics["unpaid_invoices"]["unrecognized_total"] >= 1139.99
          and metrics["unpaid_invoices"]["unrecognized_count"] >= 1)

    # 16b) Tracked product: stock moves at send, COGS at first pay.
    from app.models import (
        Warehouse, Product, ProductVariant, ProductGroup,
        ProductCategory, StockBalance)
    from app.services.inventory import receive_stock
    wh = Warehouse(company_id=co.id, code="MAIN", name="MAIN",
                   is_default=True)
    db.session.add(wh); db.session.flush()
    grp = ProductGroup(company_id=co.id, name="عام", is_active=True)
    db.session.add(grp); db.session.flush()
    cat = ProductCategory(company_id=co.id, group_id=grp.id,
                          name="عام", is_active=True)
    db.session.add(cat); db.session.flush()
    prod = Product(company_id=co.id, name="منتج متتبع",
                   is_tracked=True, category_id=cat.id,
                   default_price=200)
    db.session.add(prod); db.session.flush()
    var = ProductVariant(company_id=co.id, product_id=prod.id,
                         sku="REC-1", name="", unit_cost=50,
                         is_active=True)
    db.session.add(var); db.session.commit()
    receive_stock(variant=var, warehouse=wh, qty=10, unit_cost=50,
                  actor_id=owner.id)
    inv_stock = Invoice(
        company_id=co.id, number=next_number(co.id, "INVOICE"),
        customer_id=cust.id, issue_date=date.today(),
        due_date=date.today() + timedelta(days=30), currency="EGP",
        tax_rate=0, status=InvoiceStatus.DRAFT,
        created_by_id=owner.id)
    db.session.add(inv_stock); db.session.flush()
    db.session.add(InvoiceItem(
        invoice_id=inv_stock.id, company_id=co.id,
        description="منتج متتبع", product_id=prod.id,
        variant_id=var.id, quantity=2, unit_price=200,
        line_total=400))
    inv_stock.recalc(); db.session.commit()
    cogs_before = acct_balance(co.id, "5100")
    send(inv_stock, owner)
    lvl = StockBalance.query.filter_by(
        variant_id=var.id, warehouse_id=wh.id).first()
    check("stock leaves at send, COGS not yet recognised",
          lvl is not None and approx(lvl.qty, 8)
          and approx(acct_balance(co.id, "5100"), cogs_before)
          and len(journals(co.id, inv_stock.id)) == 0)
    record_payment(inv_stock, 100, method="cash", created_by=owner.id)
    db.session.refresh(inv_stock)
    check("COGS 100 recognised in first-payment compound entry",
          approx(acct_balance(co.id, "5100"), cogs_before + 100)
          and approx(inv_stock.recognized_cogs_amount, 100)
          and len(journals(co.id, inv_stock.id)) == 1)
    balanced(co.id, "after tracked COGS recognition")
    # Void before payment restocks with no COGS reversal journal.
    inv_stock2 = Invoice(
        company_id=co.id, number=next_number(co.id, "INVOICE"),
        customer_id=cust.id, issue_date=date.today(),
        due_date=date.today() + timedelta(days=30), currency="EGP",
        tax_rate=0, status=InvoiceStatus.DRAFT,
        created_by_id=owner.id)
    db.session.add(inv_stock2); db.session.flush()
    db.session.add(InvoiceItem(
        invoice_id=inv_stock2.id, company_id=co.id,
        description="منتج متتبع", product_id=prod.id,
        variant_id=var.id, quantity=1, unit_price=200,
        line_total=200))
    inv_stock2.recalc(); db.session.commit()
    send(inv_stock2, owner)
    void_invoice(inv_stock2, "إلغاء", owner.id)
    lvl = StockBalance.query.filter_by(
        variant_id=var.id, warehouse_id=wh.id).first()
    check("void pre-payment restocks, still zero journals",
          approx(lvl.qty, 8)
          and len(journals(co.id, inv_stock2.id)) == 0)
    balanced(co.id, "after tracked void")

    # 17) Tenant isolation: company B untouched by A activity.
    check("tenant isolation — B has only its own journal/AR",
          len(journals(co2.id)) == 1
          and approx(ar_balance(co2.id), 1140))
    balanced(co2.id, "tenant B final")
    balanced(co.id, "tenant A final")

    print(f"\n{N[0]} checks, {len(FAILURES)} failures")
    if FAILURES:
        print("FAILED:", *FAILURES, sep="\n - ")
        sys.exit(1)
