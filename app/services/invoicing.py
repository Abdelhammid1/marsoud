"""Invoice posting logic — when an invoice is sent or paid, post journals automatically."""
from datetime import date, datetime
from app import db
from app.models import Invoice, InvoiceStatus, Payment, Account, Refund, RefundType, CreditNote, PaymentMethod
from app.services.ledger import post_journal, reverse_journal, get_account_by_code, LedgerError


def send_invoice_notification(invoice):
    """Wrapper: emails customer when invoice is sent. Safe — logs on failure."""
    try:
        from app.services.email import send_invoice_email
        return send_invoice_email(invoice, attach_pdf=True)
    except Exception:
        import logging
        logging.getLogger("ledgeros.invoicing").exception("Failed to send invoice email")
        return False


# MARSOUD-INVOICE-RECOGNITION-01 (Abdelhamid 2026-12-17) — sent
# invoices post NO journal until first money arrives; first payment
# (partial or full) recognises everything at once: Dr cash (collected)
# + Dr AR (remainder) / Cr revenue + Cr VAT, COGS in the same entry.
# Physical stock still moves at send. Exempt sources keep accrual:
# POS (completed cash sale, paid in the same transaction) and
# SAAS_BILLING (platform subscription books). Everything else —
# manual, contract, recurring, webhook, agent — follows the company
# setting, snapshotted onto the invoice at send.
RECOGNITION_EXEMPT_SOURCES = {"POS", "SAAS_BILLING"}
RECOGNITION_BASES = ("first_payment", "accrual")


def _capture_recognition_basis(invoice, is_foreign):
    """Snapshot the basis at send. Returns the basis. Idempotent:
    an already-captured invoice keeps its basis forever."""
    if invoice.recognition_basis:
        return invoice.recognition_basis
    if is_foreign:
        invoice.recognition_basis = "fx_proportional"
    elif (invoice.source or "MANUAL") in RECOGNITION_EXEMPT_SOURCES:
        invoice.recognition_basis = "accrual"
    else:
        basis = getattr(invoice.company, "invoice_recognition_basis",
                        None) or "first_payment"
        invoice.recognition_basis = (
            basis if basis in RECOGNITION_BASES else "first_payment")
    return invoice.recognition_basis


def _invoice_cogs_total(invoice):
    """Frozen tracked-item cost basis (unit_cost_at_sale × base qty)."""
    total = 0.0
    for it in invoice.items:
        ucs = float(getattr(it, "unit_cost_at_sale", 0) or 0)
        if ucs <= 0:
            continue
        base_qty = it.base_quantity if it.base_quantity is not None \
            else it.quantity
        total += ucs * float(base_qty or 0)
    return round(total, 2)


def _net_recognizable_total(invoice):
    """Total minus pre-recognition credit notes."""
    return round(float(invoice.total or 0)
                 - float(invoice.pending_credit_amount or 0), 2)


def _revenue_lines_by_cost_center(invoice, revenue_account_id,
                                  revenue_credit_override=None):
    """MARSOUD-COST-CENTERS-03-REVENUE-SPLIT (2026-09-03) — split the
    single aggregate revenue credit into one line per distinct
    InvoiceItem.cost_center_id bucket. Weight by item.line_total
    (post-line-discount, pre-invoice-discount — matches subtotal
    exactly). The last bucket in insertion order absorbs the rounding
    residue so Σ bucket_credits == float(taxable_base) TO THE CENT,
    matching what post_journal expects for AR = Σ Revenue + VAT.

    Zero-behaviour-change guarantee: when every item.cost_center_id
    is None (every historic invoice + every POS invoice today), the
    grouping collapses to one bucket → one credit line, byte-
    identical to the pre-ticket shape.

    Two revenue lines with the same (account, cost_center_id) are
    never emitted — items sharing a CC accumulate into one bucket by
    the dict.
    """
    revenue_credit = (float(revenue_credit_override)
                      if revenue_credit_override is not None else
                      float(invoice.taxable_base
                            if invoice.taxable_base
                            else invoice.subtotal))
    # cost_center_id (int or None) -> Σ line_total. Iteration order
    # is invoice.items order, i.e. deterministic.
    groups = {}
    for item in invoice.items:
        key = item.cost_center_id
        groups[key] = groups.get(key, 0.0) + float(item.line_total or 0)
    if not groups:
        # Defensive — invoice.recalc runs first so items_total > 0
        # normally, but a caller could hand us an empty invoice.
        return [{
            "account_id": revenue_account_id, "debit": 0,
            "credit": revenue_credit,
            "memo": "إيراد (صافي بعد الخصم)",
            "cost_center_id": None,
        }]
    items_total = sum(groups.values()) or 1.0
    lines = []
    running = 0.0
    keys = list(groups.keys())
    for i, cc_id in enumerate(keys):
        if i < len(keys) - 1:
            val = round(revenue_credit * groups[cc_id]
                        / items_total, 2)
            running += val
        else:
            # Last bucket carries the rounding residue so the
            # invariant Σ credits == taxable_base holds exactly.
            val = round(revenue_credit - running, 2)
        lines.append({
            "account_id": revenue_account_id, "debit": 0,
            "credit": val,
            "memo": "إيراد (صافي بعد الخصم)",
            "cost_center_id": cc_id,
        })
    return lines


def _first_payment_recognition_journal(
        invoice, *, amount, receiving_account, method_label,
        payment_date, created_by, ar):
    """MARSOUD-INVOICE-RECOGNITION-01 — the ONE compound entry at
    first money: Dr cash/bank (collected) + Dr AR (remainder, if
    any) + Dr COGS / Cr revenue (per cost center) + Cr VAT +
    Cr inventory. Posted with commit=False so it lands in the same
    transaction as the Payment row and the invoice state — all or
    nothing. Pre-recognition credit notes shrink revenue/VAT
    proportionally; rounding residue lands on revenue so the entry
    balances to the cent. Caller must have row-locked the invoice
    and checked recognized_at is None (no double recognition)."""
    total = float(invoice.total or 0)
    net_total = _net_recognizable_total(invoice)
    if net_total <= 0.005:
        raise LedgerError(
            "الفاتورة مغطاة بالكامل بإشعارات دائنة — لا مبلغ للتحصيل")
    amount = round(float(amount), 2)
    remainder = round(net_total - amount, 2)
    if remainder < -0.005:
        raise LedgerError("المبلغ أكبر من المستحق بعد الإشعارات الدائنة")
    ratio = net_total / total if total > 0 else 1.0
    net_tax = round(float(invoice.tax_amount or 0) * ratio, 2)
    net_taxable = round(net_total - net_tax, 2)
    cogs_total = _invoice_cogs_total(invoice)

    revenue = get_account_by_code(invoice.company_id, "4100")
    vat_payable = get_account_by_code(invoice.company_id, "2120")
    if not revenue:
        raise LedgerError("حساب الإيرادات (4100) غير موجود")
    if net_tax > 0.005 and not vat_payable:
        raise LedgerError("حساب ضريبة المخرجات (2120) غير موجود")
    cogs_acc = stock_acc = None
    if cogs_total > 0.005:
        cogs_acc = get_account_by_code(invoice.company_id, "5100")
        stock_acc = get_account_by_code(invoice.company_id, "1300")
        if not cogs_acc or not stock_acc:
            raise LedgerError("حسابات COGS/المخزون (5100/1300) غير موجودة")

    lines = [{
        "account_id": receiving_account.id, "debit": amount,
        "credit": 0, "memo": f"تحصيل أول دفعة ({method_label})",
    }]
    if remainder > 0.005:
        lines.append({
            "account_id": ar.id, "debit": remainder, "credit": 0,
            "memo": f"باقي فاتورة {invoice.number} — عملاء مديونون",
        })
    if cogs_total > 0.005:
        lines.append({
            "account_id": cogs_acc.id, "debit": cogs_total,
            "credit": 0, "memo": "تكلفة البضاعة المباعة",
        })
    if net_taxable > 0.005:
        lines.extend(_revenue_lines_by_cost_center(
            invoice, revenue.id, revenue_credit_override=net_taxable))
    if net_tax > 0.005:
        lines.append({
            "account_id": vat_payable.id, "debit": 0,
            "credit": net_tax, "memo": "ضريبة قيمة مضافة",
        })
    if cogs_total > 0.005:
        lines.append({
            "account_id": stock_acc.id, "debit": 0,
            "credit": cogs_total, "memo": "خصم من المخزون",
        })
    # Drop zero lines; a full first payment has no AR line at all.
    lines = [l for l in lines
             if float(l.get("debit") or 0) > 0.005
             or float(l.get("credit") or 0) > 0.005]
    customer_label = invoice.customer.name if invoice.customer else "زبون نقدي"
    entry = post_journal(
        company_id=invoice.company_id,
        description=(f"اعتراف عند أول دفعة — فاتورة #{invoice.number} "
                     f"— {customer_label} ({method_label})"),
        lines=lines,
        entry_date=payment_date,
        reference=f"PMT-{invoice.number}",
        currency=invoice.currency,
        created_by=created_by,
        source_type="payment",
        source_id=invoice.id,
        commit=False,
    )
    invoice.recognized_amount = net_total
    invoice.recognized_revenue_amount = net_taxable
    invoice.recognized_tax_amount = net_tax
    invoice.recognized_cogs_amount = cogs_total
    invoice.recognized_at = datetime.utcnow()
    return entry


def post_invoice_to_ledger(invoice, created_by=None):
    """Dr Accounts Receivable / Cr Revenue (split per cost center)
    + Cr VAT Payable. See _revenue_lines_by_cost_center for the
    split logic; VAT + AR stay aggregate.

    MARSOUD-INVOICE-FX-01 (2026-09-08) — foreign-currency invoices
    (currency != company.base_currency) take a completely different
    path: no ledger entry at issue AT ALL. Physical stock still
    moves so the warehouse stays accurate, and the CoGS + AR +
    Revenue + VAT are posted in one EGP-denominated JE by
    `record_payment` once the cashier types the collection-day
    exchange rate. Existing EGP invoices are byte-identical to the
    pre-ticket flow.
    """
    # MARSOUD-INVOICE-FX-01 — foreign-currency invoices defer the JE
    # entirely. Runs BEFORE the AR/revenue-account lookups so a
    # tenant without a fully-set-up CoA can still raise a SAR
    # invoice (they can't collect it without 1110/4100/2120 either
    # way, but that failure surfaces at the payment form).
    company = invoice.company
    base_ccy = ((company.base_currency if company else None) or "EGP").upper()
    inv_ccy = (invoice.currency or "").upper()
    is_foreign = inv_ccy != base_ccy
    # MARSOUD-INVOICE-RECOGNITION-01 — basis captured once at send;
    # a second call is a no-op (stock already moved, journal already
    # posted or deliberately deferred) so retries can never
    # double-move stock or double-recognise.
    # Legacy invoice already posted before this ticket (NULL basis
    # but a sale journal exists / money collected): never touch it.
    if not invoice.recognition_basis and invoice.id:
        from app.models import JournalEntry
        existing = JournalEntry.query.filter(
            JournalEntry.company_id == invoice.company_id,
            JournalEntry.source_type.in_(("invoice", "payment")),
            JournalEntry.source_id == invoice.id).first()
        if existing or float(invoice.paid_amount or 0) > 0.005:
            return None
    # MARSOUD-ACCOUNTING-PERIOD-CLOSE-01 — pre-check BEFORE capturing
    # the basis / moving stock, so a backdated invoice into a locked
    # period fails cleanly with no partial state (even on the
    # first-payment basis, which posts no journal at send).
    if invoice.recognition_basis:
        return None  # already sent once — retry stays a no-op
    from app.services.accounting_period import assert_date_open
    assert_date_open(invoice.company_id, invoice.issue_date,
                     what="فاتورة")
    basis = _capture_recognition_basis(invoice, is_foreign)
    if is_foreign or basis == "first_payment":
        # No journal at send. Physical stock still leaves now and
        # unit cost freezes; COGS waits for first money.
        _move_stock_only_for_invoice(invoice, created_by=created_by)
        db.session.flush()
        _log_invoice_activity(invoice)
        return None

    # MARSOUD-COA-REBUILD — AR debit lands on the customer's own
    # sub-account (auto-created the first time we need it) rather than
    # the parent header. Without this we'd trip post_journal's
    # is_postable guard because 1130 is now a header.
    from app.services.subsidiary import party_ar_account
    ar = party_ar_account(invoice)
    revenue = get_account_by_code(invoice.company_id, "4100")
    vat_payable = get_account_by_code(invoice.company_id, "2120")
    if not ar or not revenue:
        raise LedgerError("شجرة الحسابات الافتراضية ناقصة (1130 / 4100)")

    # MARSOUD-COST-CENTERS-03-REVENUE-SPLIT — the AR debit stays
    # aggregate; revenue splits per CC bucket via the helper.
    lines = [
        {"account_id": ar.id, "debit": float(invoice.total),
         "credit": 0, "memo": f"فاتورة {invoice.number}"},
    ]
    lines.extend(
        _revenue_lines_by_cost_center(invoice, revenue.id))

    if float(invoice.tax_amount or 0) > 0.001 and vat_payable:
        lines.append({
            "account_id": vat_payable.id,
            "debit": 0,
            "credit": float(invoice.tax_amount),
            "memo": "ضريبة قيمة مضافة",
        })

    customer_label = invoice.customer.name if invoice.customer else "زبون نقدي"
    entry = post_journal(
        company_id=invoice.company_id,
        description=f"فاتورة مبيعات #{invoice.number} — {customer_label}",
        lines=lines,
        entry_date=invoice.issue_date,
        reference=f"INV-{invoice.number}",
        currency=invoice.currency,
        created_by=created_by,
        source_type="invoice",
        source_id=invoice.id,
        commit=False,
    )

    # ERP-01 — drop stock + post the COGS journal for every tracked item.
    # Runs inside the same transaction as the revenue journal so a stock
    # error (e.g. overdraw) rolls both back together.
    cogs_total = _apply_inventory_side_for_invoice(
        invoice, entry, created_by)
    # MARSOUD-INVOICE-RECOGNITION-01 — accrual snapshot of what was
    # recognised, so refunds cap reversals at recognised amounts.
    invoice.recognized_amount = float(invoice.total or 0)
    invoice.recognized_revenue_amount = float(
        invoice.taxable_base or invoice.subtotal or 0)
    invoice.recognized_tax_amount = float(invoice.tax_amount or 0)
    invoice.recognized_cogs_amount = float(cogs_total or 0)
    invoice.recognized_at = datetime.utcnow()
    db.session.commit()

    # MARSOUD-COMM-CASH-BASIS-01 (2026-09-20) — the accrual-at-post
    # branch used to sit here (record_commission_accrual_for_invoice).
    # Removed: commissions are now cash-basis, posted per payment in
    # record_payment() via record_commission_for_payment(), and dated
    # to the payment (not the invoice).  No call here on purpose.

    # MARSOUD-ACTLOG-01 — record the invoice posting as a CREATE action.
    _log_invoice_activity(invoice)

    return entry


def _fx_collection_journal(*, invoice, ar, receiving_account,
                            method_label, amount_foreign,
                            exchange_rate, payment_date, created_by):
    """MARSOUD-INVOICE-FX-01 — post the deferred sale-side + the
    collection cash-side + the proportional COGS/Stock as ONE
    EGP-denominated journal entry.

    Since the foreign invoice never posted at issue, the AR sub-
    account has a zero balance — Cr AR here would create a negative.
    Instead we go direct: Dr Cash, Cr Revenue (per CC), Cr VAT, and
    Dr COGS / Cr Stock for the same share of tracked-item cost. The
    proportional share `share = amount_foreign / invoice.total`
    means partial payments each book their own share cleanly with
    no reconciliation needed.

    All lines are EGP because currency=company.base_currency and
    exchange_rate=1.0 on the underlying post_journal call — the
    ledger has no idea a foreign invoice ever existed here, which
    is exactly what "ma tlmesh el compute_balance" needed.
    """
    # Pre-recognition credit notes shrink the collectible total and
    # the recognisable revenue/VAT proportionally.
    gross_foreign = float(invoice.total or 0)
    total_foreign = _net_recognizable_total(invoice)
    if total_foreign <= 0:
        raise LedgerError("إجمالي الفاتورة صفر — لا يمكن تحصيلها")
    net_ratio = total_foreign / gross_foreign if gross_foreign > 0 else 1.0
    share = amount_foreign / total_foreign
    # MARSOUD-INVOICE-RECOGNITION-01 — final collection settles
    # rounding: revenue absorbs the residue so cash == revenue+VAT
    # to the cent, and COGS recognises exactly the unrecognised
    # remainder instead of another rounded share.
    is_final = (float(invoice.paid_amount or 0) + amount_foreign
                >= total_foreign - 0.01)
    paid_egp = round(amount_foreign * exchange_rate, 2)
    vat_egp = round(float(invoice.tax_amount or 0) * net_ratio
                    * share * exchange_rate, 2)
    if is_final:
        taxable_egp = round(paid_egp - vat_egp, 2)
    else:
        taxable_egp = round(float(invoice.taxable_base or 0)
                            * net_ratio * share * exchange_rate, 2)
        # Keep the entry balanced to the cent on partials too.
        vat_egp = round(paid_egp - taxable_egp, 2) \
            if float(invoice.tax_amount or 0) > 0.005 else 0.0
        if vat_egp < 0:
            taxable_egp = paid_egp
            vat_egp = 0.0

    # Cost basis for the tracked items on this invoice — in EGP
    # already (unit_cost_at_sale was frozen at issue via
    # record_sale). Proportional to the share of the sale collected.
    total_cogs_egp = 0.0
    for it in invoice.items:
        ucs = float(getattr(it, "unit_cost_at_sale", 0) or 0)
        if ucs <= 0:
            continue
        base_qty = it.base_quantity if it.base_quantity is not None \
            else it.quantity
        total_cogs_egp += ucs * float(base_qty or 0)
    if is_final:
        cogs_share_egp = round(
            total_cogs_egp
            - float(invoice.recognized_cogs_amount or 0), 2)
        cogs_share_egp = max(0.0, cogs_share_egp)
    else:
        cogs_share_egp = round(total_cogs_egp * share, 2)

    revenue = get_account_by_code(invoice.company_id, "4100")
    vat_payable = get_account_by_code(invoice.company_id, "2120")
    if not revenue:
        raise LedgerError("حساب الإيرادات (4100) غير موجود")

    lines = [
        {"account_id": receiving_account.id,
         "debit": round(paid_egp, 2), "credit": 0,
         "memo": f"تحصيل — سعر الصرف {exchange_rate}"},
    ]
    # Reuse the CC-split helper — for the paid share we synthesise a
    # temporary "shrunk" invoice-like proxy so the same logic works.
    # Simpler: just push a single Revenue credit here; CC-split can
    # be added when the first tenant asks for it (foreign-currency
    # invoices don't set item.cost_center_id in v1).
    lines.append({
        "account_id": revenue.id, "debit": 0,
        "credit": taxable_egp,
        "memo": "إيراد (صافي بعد الخصم) — تحصيل بعملة أجنبية",
    })
    if vat_egp > 0.001 and vat_payable:
        lines.append({
            "account_id": vat_payable.id, "debit": 0,
            "credit": vat_egp,
            "memo": "ضريبة قيمة مضافة",
        })

    # COGS + Stock — only when the invoice actually has tracked
    # items (services-only invoice → cogs_share_egp is 0.0 and we
    # skip both lines cleanly).
    if cogs_share_egp > 0.001:
        cogs_acc = get_account_by_code(invoice.company_id, "5100")
        # MARSOUD-INVOICE-RECOGNITION-01 — was 1140 (notes receivable);
        # inventory is 1300, matching the base-currency COGS journal.
        stock_acc = get_account_by_code(invoice.company_id, "1300")
        if cogs_acc and stock_acc:
            lines.append({
                "account_id": cogs_acc.id,
                "debit": cogs_share_egp, "credit": 0,
                "memo": "تكلفة البضاعة المباعة",
            })
            lines.append({
                "account_id": stock_acc.id, "debit": 0,
                "credit": cogs_share_egp,
                "memo": "خصم من المخزون",
            })

    customer_label = (invoice.customer.name if invoice.customer
                       else "زبون نقدي")
    company = invoice.company
    base_ccy = ((company.base_currency if company else None) or "EGP")
    entry = post_journal(
        company_id=invoice.company_id,
        description=(f"تحصيل من {customer_label} — "
                      f"فاتورة #{invoice.number} "
                      f"({invoice.currency}→{base_ccy}) "
                      f"({method_label})"),
        lines=lines,
        entry_date=payment_date,
        reference=f"PMT-{invoice.number}",
        currency=base_ccy,
        exchange_rate=1.0,
        created_by=created_by,
        source_type="payment",
        source_id=invoice.id,
        commit=False,
    )
    # Cumulative recognised state (foreign gross + base revenue/VAT/
    # COGS) — caps any later refund reversal at what was recognised.
    invoice.recognized_amount = round(
        float(invoice.recognized_amount or 0) + amount_foreign, 4)
    invoice.recognized_revenue_amount = round(
        float(invoice.recognized_revenue_amount or 0) + taxable_egp, 2)
    invoice.recognized_tax_amount = round(
        float(invoice.recognized_tax_amount or 0) + vat_egp, 2)
    invoice.recognized_cogs_amount = round(
        float(invoice.recognized_cogs_amount or 0) + cogs_share_egp, 2)
    if not invoice.recognized_at:
        invoice.recognized_at = datetime.utcnow()
    return entry


def _log_invoice_activity(invoice):
    """Extracted so the EGP path and the FX-deferred path share one
    activity-log call site. Any log failure is swallowed — the audit
    trail is nice-to-have, never a blocker on invoice posting."""
    try:
        from app.services.activity import log_action
        log_action(
            action_type="CREATE", entity_type="invoice",
            entity_id=invoice.id,
            entity_label=f"فاتورة {invoice.number} — "
                          f"{invoice.customer.name if invoice.customer else 'زبون'}",
            company_id=invoice.company_id,
            extra_data={"total": float(invoice.total or 0),
                        "currency": invoice.currency},
        )
    except Exception:
        pass


def _move_stock_only_for_invoice(invoice, created_by):
    """MARSOUD-INVOICE-FX-01 — physical stock movement without the
    COGS journal. Foreign-currency invoices call this at ISSUE time
    (so stock leaves the warehouse immediately) and defer the COGS +
    Revenue + VAT ledger side to the collection JE that
    `record_payment` posts once the cashier has typed the actual
    exchange rate.

    Returns the total cost basis (sum of unit_cost_at_sale × base_qty
    over every tracked line) so the deferred JE can size the COGS
    debit correctly. Returns 0.0 for services-only invoices.
    """
    return _apply_inventory_side_for_invoice(
        invoice, entry=None, created_by=created_by,
        skip_cogs_journal=True)


def _apply_inventory_side_for_invoice(invoice, entry, created_by,
                                       *, skip_cogs_journal=False):
    """For each tracked invoice line:
      - resolve variant + warehouse (default to company's main warehouse)
      - call record_sale() to drop stock + snapshot the cost
      - aggregate the cost basis, then post a single COGS journal
        (Dr 5100 / Cr 1140) covering the whole invoice.

    MARSOUD-INVOICE-FX-01 — when `skip_cogs_journal=True` the stock
    movements still fire but the COGS journal is skipped and NOT
    linked to any entry. The caller (foreign-currency issue path)
    is responsible for posting the collection JE later. Returns the
    aggregated `total_cogs` in EGP so the caller can size that JE.
    """
    from app.services.inventory import (
        record_sale, default_warehouse, post_sale_cogs_journal,
        InventoryError,
    )

    # Pre-flight: catch missing variant/warehouse before mutating anything.
    tracked = []
    for item in invoice.items:
        if not item.product or not item.product.is_tracked:
            continue
        variant = item.variant
        if variant is None and item.product:
            variant = item.product.default_variant
        if not variant:
            raise LedgerError(
                f"الصنف '{item.description}' متتبّع لكن لا يوجد له variant"
            )
        warehouse = item.warehouse or default_warehouse(invoice.company_id)
        if not warehouse:
            raise LedgerError("لا يوجد مخزن افتراضي للشركة")
        tracked.append((item, variant, warehouse))

    # MARSOUD-UNIT-CONVERSION-01 — translate the cashier-entered qty
    # into the base unit BEFORE the inventory engine sees it. The
    # engine (record_sale + weighted-average cost) is untouched — it
    # still operates on a single unit dimension.
    from app.services.units import convert_to_base, UnitError

    total_cogs = 0.0
    for item, variant, warehouse in tracked:
        display_qty = float(item.quantity or 0)
        if display_qty <= 0:
            continue
        try:
            base_qty_dec = convert_to_base(
                item.product, display_qty, unit_id=item.unit_id,
            )
        except UnitError as e:
            raise LedgerError(str(e))
        base_qty = float(base_qty_dec)
        # MARSOUD-DUAL-UOM-WEIGHT-01 pt 2 (Abdelhamid 2026-07-25) —
        # forward the piece count as a negative delta for products
        # opted into piece tracking. sold_pieces NULL / 0 → skipped
        # by the inventory service (guarded on
        # tracks_piece_count too).
        piece_delta = None
        if item.sold_pieces is not None and float(item.sold_pieces or 0) > 0:
            piece_delta = -float(item.sold_pieces)
        try:
            unit_cost = record_sale(
                variant=variant, warehouse=warehouse, qty=base_qty,
                invoice_id=invoice.id, line_id=item.id,
                actor_id=created_by,
                piece_delta=piece_delta,
            )
        except InventoryError as e:
            raise LedgerError(str(e))
        # Backfill the columns on the line so refunds + reports read it later.
        item.variant_id = variant.id
        item.warehouse_id = warehouse.id
        item.unit_cost_at_sale = unit_cost
        # Freeze the base-quantity conversion on the line — same
        # philosophy as unit_cost_at_sale: an edit to the unit's
        # conversion_factor tomorrow must not silently rewrite what
        # was actually taken out of stock today.
        item.base_quantity = base_qty
        raw_sns = (getattr(item, "serial_numbers_text", None) or "").strip()
        if raw_sns:
            from datetime import timedelta as _td
            from app.models.inventory import ProductSerial
            sns = [s.strip() for s in raw_sns.replace(",", "\n").splitlines() if s.strip()]
            w_months = int(getattr(item.product, "warranty_months", 0) or 0)
            w_end = (invoice.issue_date + _td(days=30 * w_months)) if w_months > 0 else None
            for sn_code in sns:
                sn_obj = ProductSerial.query.filter_by(
                    company_id=invoice.company_id, variant_id=variant.id,
                    serial_number=sn_code, status="IN_STOCK"
                ).with_for_update().first()
                if not sn_obj:
                    raise LedgerError(f"الرقم التسلسلي '{sn_code}' غير متاح في المخزن")
                sn_obj.status = "SOLD"
                sn_obj.sale_invoice_id = invoice.id
                if w_end:
                    sn_obj.warranty_ends_at = w_end
        total_cogs += unit_cost * base_qty

    if total_cogs > 0.001 and not skip_cogs_journal:
        cogs_entry = post_sale_cogs_journal(
            company_id=invoice.company_id,
            total_cost=total_cogs, invoice=invoice,
            created_by=created_by,
        )
        # Link the COGS journal back onto each movement so the audit log
        # shows "this sale produced THIS journal entry".
        from app.models import StockMovement
        for item, variant, _ in tracked:
            StockMovement.query.filter_by(
                source_type="invoice_item", source_id=item.id,
                journal_entry_id=None,
            ).update({"journal_entry_id": cogs_entry.id})
    # MARSOUD-INVOICE-FX-01 — the foreign-currency issue path needs
    # the COGS total to size its collection JE later. EGP callers
    # ignore the return value (backward compatible).
    return total_cogs


def record_payment(invoice, amount, payment_date=None, method=None,
                    payment_method_id=None, created_by=None, notify=True,
                    exchange_rate=None):
    """Record a payment posting Dr <method.account> / Cr AR. Resolves the receiving
    account either from a PaymentMethod row (preferred) or from the legacy
    'cash'/'bank' string.

    MARSOUD-INVOICE-FX-01 (2026-09-08) — when invoice.currency !=
    company.base_currency, `exchange_rate` is REQUIRED (raises
    LedgerError otherwise) and the collection JE is a full
    EGP-denominated 5-line entry covering Cash + Revenue + VAT +
    COGS + Stock proportional to this slice of the sale — because
    the AR/Revenue/VAT + COGS side was deferred at issue time. EGP
    invoices are byte-identical to the pre-ticket flow.
    """
    # MARSOUD-ACCOUNTING-PERIOD-CLOSE-01 — refuse a payment dated in a
    # locked period before any state moves (first-payment recognition
    # journals are dated to the payment, so one check covers both).
    from app.services.accounting_period import assert_date_open
    assert_date_open(invoice.company_id, payment_date or date.today(),
                     what="دفعة")
    amount = round(float(amount), 2)
    if amount <= 0:
        raise LedgerError("المبلغ يجب أن يكون أكبر من صفر")
    # MARSOUD-INVOICE-RECOGNITION-01 — row-lock + refresh so two
    # concurrent first payments cannot both recognise; the second
    # sees recognized_at set and posts a plain cash/AR entry.
    try:
        # Flush first so caller-set attributes (e.g.
        # down_payment_amount) survive the refresh.
        db.session.flush()
        db.session.execute(
            Invoice.__table__.select()
            .where(Invoice.__table__.c.id == invoice.id)
            .with_for_update())
        db.session.refresh(invoice)
    except Exception:
        pass
    if invoice.status in (InvoiceStatus.VOIDED,
                          InvoiceStatus.CANCELLED,
                          InvoiceStatus.REFUNDED,
                          InvoiceStatus.WRITTEN_OFF) or (
            invoice.status == InvoiceStatus.DRAFT
            and not invoice.recognition_basis):
        # A DRAFT whose basis was captured was already sent through
        # post_invoice_to_ledger (POS/webhook orderings) — payable.
        # A never-sent draft is not.
        raise LedgerError(
            "لا يمكن تسجيل دفعة على فاتورة مسودة/ملغاة/مستردة")
    # Effective collectible balance nets pre-recognition credit
    # notes, so cash can never over-collect into negative AR.
    effective_balance = round(
        invoice.balance
        - (float(invoice.pending_credit_amount or 0)
           if not invoice.recognized_at else 0.0), 2)
    if amount > effective_balance + 0.01:
        raise LedgerError(
            f"المبلغ ({amount:.2f}) أكبر من الرصيد المتبقي "
            f"({effective_balance:.2f})")

    # ─── MARSOUD-INVOICE-FX-01 — foreign vs base branch ─────────────
    company = invoice.company
    base_ccy = ((company.base_currency if company else None) or "EGP").upper()
    inv_ccy = (invoice.currency or "").upper()
    is_foreign = inv_ccy != base_ccy
    if is_foreign:
        if exchange_rate is None:
            raise LedgerError(
                "سعر الصرف مطلوب لتحصيل فاتورة بعملة أجنبية")
        try:
            exchange_rate = float(exchange_rate)
        except (TypeError, ValueError):
            raise LedgerError("سعر الصرف غير صالح") from None
        if exchange_rate <= 0:
            raise LedgerError("سعر الصرف يجب أن يكون أكبر من صفر")

    pm = None
    receiving_account = None
    if payment_method_id:
        pm = db.session.get(PaymentMethod, int(payment_method_id))
        if not pm or pm.company_id != invoice.company_id or not pm.is_active:
            raise LedgerError("طريقة دفع غير صالحة")
        receiving_account = pm.account
        method_label = pm.name_ar or pm.name
    else:
        # Legacy fallback. 1120 (banks) is now a header — fall back to
        # the first configured bank leaf (1121-1125) when nobody picked
        # a payment method explicitly.
        if (method or "cash") == "cash":
            receiving_account = get_account_by_code(invoice.company_id, "1110")
        else:
            for code in ("1124", "1121", "1122", "1123", "1125"):
                receiving_account = get_account_by_code(invoice.company_id, code)
                if receiving_account:
                    break
        method_label = method or "cash"

    # MARSOUD-COA-REBUILD — AR credit lands on the customer's sub-account.
    from app.services.subsidiary import party_ar_account
    ar = party_ar_account(invoice)
    if not receiving_account or not ar:
        raise LedgerError("حسابات النقدية / العملاء غير موجودة")

    if is_foreign:
        # ─── MARSOUD-INVOICE-FX-01 — deferred EGP collection JE ─────
        # Because post_invoice_to_ledger skipped the sale-side JE at
        # issue, this collection recognises the whole accounting
        # picture in one go: Cash (Dr) + Revenue (Cr) + VAT (Cr) +
        # COGS (Dr) + Stock (Cr), all in EGP at the cashier's rate.
        # Proportional to the paid slice so partial payments each
        # book their own share cleanly.
        entry = _fx_collection_journal(
            invoice=invoice, ar=ar,
            receiving_account=receiving_account,
            method_label=method_label,
            amount_foreign=amount,
            exchange_rate=exchange_rate,
            payment_date=payment_date or date.today(),
            created_by=created_by,
        )
    elif (invoice.recognition_basis == "first_payment"
            and not invoice.recognized_at):
        # MARSOUD-INVOICE-RECOGNITION-01 — first money recognises
        # everything in one compound entry (cash + AR remainder /
        # revenue + VAT + COGS). Later payments fall through to the
        # plain cash/AR entry below.
        entry = _first_payment_recognition_journal(
            invoice, amount=amount,
            receiving_account=receiving_account,
            method_label=method_label,
            payment_date=payment_date or date.today(),
            created_by=created_by, ar=ar)
    else:
        entry = post_journal(
            company_id=invoice.company_id,
            description=f"تحصيل من {invoice.customer.name if invoice.customer else 'زبون نقدي'} — فاتورة #{invoice.number} ({method_label})",
            lines=[
                {"account_id": receiving_account.id, "debit": amount, "credit": 0},
                {"account_id": ar.id, "debit": 0, "credit": amount},
            ],
            entry_date=payment_date or date.today(),
            reference=f"PMT-{invoice.number}",
            currency=invoice.currency,
            created_by=created_by,
            source_type="payment",
            source_id=invoice.id,
            commit=False,
        )

    payment = Payment(
        invoice_id=invoice.id,
        company_id=invoice.company_id,
        amount=amount,
        payment_date=payment_date or date.today(),
        payment_method_id=pm.id if pm else None,
        method=(pm.name if pm else method),
        journal_entry_id=entry.id,
        # MARSOUD-INVOICE-FX-01 — capture the rate on the row; NULL
        # for base-currency payments so historic rows stay untouched.
        fx_rate=(exchange_rate if is_foreign else None),
    )
    db.session.add(payment)

    invoice.paid_amount = round(
        float(invoice.paid_amount or 0) + amount, 2)
    # Full when collected + pre-recognition credit covers the total.
    is_full = (invoice.paid_amount
               + float(invoice.pending_credit_amount or 0)
               >= float(invoice.total or 0) - 0.01)
    # MARSOUD-INVOICE-FX-01 — stamp the last-collection rate on the
    # invoice too, so reports don't have to join through Payment.
    if is_foreign:
        invoice.fx_rate_at_receipt = exchange_rate
    if is_full:
        invoice.status = InvoiceStatus.PAID
        # MARSOUD-LOYALTY-POINTS-01 — award loyalty points on the
        # first full-paid transition. Idempotent (guarded by
        # invoice.loyalty_points_awarded_at). Wrapped so any loyalty
        # bug never blocks a real payment.
        try:
            from app.services.loyalty import award_points_for_invoice
            award_points_for_invoice(invoice, actor_id=created_by)
        except Exception:
            import logging
            logging.getLogger("ledgeros.invoicing").exception(
                "loyalty award failed for invoice %s",
                invoice.number)
    else:
        invoice.status = InvoiceStatus.PARTIALLY_PAID

    # MARSOUD-COMM-CASH-BASIS-01 (2026-09-20) — commission is now
    # posted per real customer payment.  For a foreign invoice we
    # thread the same `exchange_rate` the payment-side JE used so
    # the commission amount lands in the company's base currency
    # (which is what the rep will be paid in via payroll).  Wrapped
    # + try/except so a commission posting failure never blocks the
    # actual payment.
    try:
        from app.services.sales_commissions import record_commission_for_payment
        # payment was added but not flushed yet; flush so we have payment.id
        db.session.flush()
        record_commission_for_payment(
            invoice, payment, amount,
            payment_date=payment_date or date.today(),
            exchange_rate=exchange_rate,
            created_by=created_by,
        )
    except Exception:
        import logging
        logging.getLogger("ledgeros.invoicing").exception(
            "Failed to record sales commission for payment on invoice %s",
            invoice.number,
        )

    db.session.commit()

    # MARSOUD-SAAS-BILLING-BACKFILL-01 (Batch 6 Ticket 2, 2026-07-29)
    # — unified payment path. When a SaaS invoice gets fully paid
    # from ANY screen (regular /invoices/<id> payment form, bulk
    # payment, admin/saas mark-paid), run the shared post-payment
    # routine so the tenant's subscription renews + the next
    # invoice gets created + the coupon (if any) is redeemed.
    # Idempotent — _saas_post_payment refuses to double-run on the
    # same invoice.
    if is_full and invoice.source == "SAAS_BILLING":
        try:
            from app.services.saas_billing import _saas_post_payment
            _saas_post_payment(invoice, created_by)
            db.session.commit()
        except Exception:
            db.session.rollback()
            import logging
            logging.getLogger("ledgeros.invoicing").exception(
                "SaaS post-payment hook failed for invoice %s "
                "(payment recorded, renewal skipped)", invoice.number)

    # Email notification — non-blocking, controlled by caller
    if notify:
        try:
            # MARSOUD-INVOICE-INSTALLMENT-EMAILS-01 (2026-09-08) —
            # when the invoice carries a plan, route the payment
            # notification through the installment-flavored template
            # so the customer sees the Tabby-style timeline (paid
            # row struck through + next pending row highlighted).
            # Plain invoices keep the legacy payment_full /
            # payment_partial templates unchanged.
            if invoice.installments:
                from app.services.email import send_installment_email
                send_installment_email(
                    invoice, kind="payment_received",
                    payment=payment)
            else:
                from app.services.email import send_payment_received_email
                send_payment_received_email(
                    invoice, payment, is_full=is_full)
        except Exception:
            import logging
            logging.getLogger("ledgeros.invoicing").exception("Failed to send payment email")

    # MARSOUD-ACTLOG-01 — log the payment as a CREATE action.
    try:
        from app.services.activity import log_action
        log_action(
            action_type="CREATE", entity_type="payment",
            entity_id=payment.id,
            entity_label=f"دفعة على فاتورة {invoice.number} — "
                          f"{float(payment.amount or 0):.2f} {invoice.currency}",
            company_id=invoice.company_id,
            extra_data={"invoice_id": invoice.id,
                        "amount": float(payment.amount or 0)},
        )
    except Exception:
        pass

    return payment


def _apply_inventory_side_for_refund(invoice, refund, created_by,
                                     *, cogs_cap=None):
    """Restock the tracked lines + post a reversing COGS journal.

    cogs_cap (MARSOUD-INVOICE-RECOGNITION-01): reverse at most the
    COGS actually recognised — 0 for a void before first payment
    (physical restock only, no journal), the recognised share for
    FX partial recognition, None = legacy full reversal."""
    from app.services.inventory import (
        record_return, default_warehouse, post_refund_cogs_reversal,
        InventoryError,
    )
    from app.models import StockMovement

    tracked = []
    for item in invoice.items:
        if not item.product or not item.product.is_tracked:
            continue
        variant = item.variant or (item.product.default_variant
                                    if item.product else None)
        if not variant:
            continue
        warehouse = item.warehouse or default_warehouse(invoice.company_id)
        if not warehouse:
            continue
        # No frozen cost on this line? Skip — the original sale didn't
        # post COGS (older data) so reversal would be wrong.
        if not item.unit_cost_at_sale or float(item.unit_cost_at_sale) <= 0:
            continue
        tracked.append((item, variant, warehouse))

    total_restock_cost = 0.0
    for item, variant, warehouse in tracked:
        # MARSOUD-UNIT-CONVERSION-01 — restock in BASE units to match
        # what was originally consumed. Prefer the frozen base_quantity
        # from the sale; fall back to display_qty for old rows that
        # predate this ticket (unit_id + base_quantity = NULL).
        if item.base_quantity is not None:
            base_qty = float(item.base_quantity or 0)
        else:
            base_qty = float(item.quantity or 0)
        if base_qty <= 0:
            continue
        cost = float(item.unit_cost_at_sale or 0)
        try:
            record_return(
                variant=variant, warehouse=warehouse, qty=base_qty,
                unit_cost_at_sale=cost,
                refund_id=refund.id, line_id=item.id,
                actor_id=created_by,
            )
        except InventoryError as e:
            raise LedgerError(str(e))
        total_restock_cost += cost * base_qty

    reversal_cost = total_restock_cost
    if cogs_cap is not None:
        reversal_cost = min(total_restock_cost, float(cogs_cap or 0))
    if reversal_cost > 0.001:
        cogs_reversal = post_refund_cogs_reversal(
            company_id=invoice.company_id,
            total_cost=reversal_cost, refund=refund,
            created_by=created_by,
        )
        if cogs_reversal:
            StockMovement.query.filter_by(
                source_type="refund", source_id=refund.id,
                journal_entry_id=None,
            ).update({"journal_entry_id": cogs_reversal.id})


def issue_refund(invoice, refund_type, amount=None, reason=None, created_by=None, notify=False):
    """3 scenarios: FULL, PARTIAL, CREDIT_NOTE.

    MARSOUD-INVOICE-RECOGNITION-01 — reversals are capped at what was
    actually recognised:
    * first_payment + no money yet: FULL voids with NO journal
      (physical restock only); CREDIT_NOTE becomes a pending credit
      that shrinks the future recognition; PARTIAL is impossible
      (nothing was paid).
    * fx_proportional: FULL reverses only the recognised share;
      PARTIAL converts at the last collection rate; CREDIT_NOTE
      before full collection is a pending credit like above.
    * recognised (accrual / first_payment after money / legacy):
      today's logic, with credit notes capped at the AR remainder
      so AR can never go negative.
    """
    # Row-lock + refresh: refund vs payment races must not both win.
    try:
        # Flush first so caller-set attributes (e.g.
        # down_payment_amount) survive the refresh.
        db.session.flush()
        db.session.execute(
            Invoice.__table__.select()
            .where(Invoice.__table__.c.id == invoice.id)
            .with_for_update())
        db.session.refresh(invoice)
    except Exception:
        pass
    if invoice.status in (InvoiceStatus.VOIDED, InvoiceStatus.REFUNDED,
                          InvoiceStatus.CANCELLED):
        raise LedgerError("الفاتورة ملغاة/مستردة بالفعل")

    company = invoice.company
    base_ccy = ((company.base_currency if company else None) or "EGP").upper()
    is_foreign = (invoice.currency or "").upper() != base_ccy
    basis = invoice.recognition_basis
    pending_recognition = (
        (basis == "first_payment" and not invoice.recognized_at)
        or (basis == "fx_proportional"
            and float(invoice.recognized_amount or 0) <= 0.005))
    paid = round(float(invoice.paid_amount or 0), 2)
    net_total = _net_recognizable_total(invoice)

    if refund_type == RefundType.FULL:
        amount = float(invoice.total or 0)
    elif refund_type == RefundType.PARTIAL:
        if not amount or float(amount) <= 0:
            raise LedgerError("حدد مبلغ الاسترداد الجزئي")
        if float(amount) > paid + 0.01:
            raise LedgerError("لا يمكن استرداد أكبر من المبلغ المدفوع فعلياً")
        amount = round(float(amount), 2)
    elif refund_type == RefundType.CREDIT_NOTE:
        if not amount or float(amount) <= 0:
            raise LedgerError("حدد قيمة الـ Credit Note")
        amount = round(float(amount), 2)
    else:
        raise LedgerError("نوع استرداد غير معروف")

    from app.services.numbering import next_number
    try:
        ref_no = next_number(invoice.company_id, "SALES_REFUND")
    except Exception:
        ref_no = f"REF-{invoice.number}"

    # ── Before any recognition: no journal exists to reverse ──────
    if pending_recognition and refund_type in (
            RefundType.FULL, RefundType.CREDIT_NOTE):
        if refund_type == RefundType.CREDIT_NOTE:
            if amount > net_total - paid + 0.01:
                raise LedgerError(
                    "الإشعار الدائن أكبر من المستحق المتبقي")
            invoice.pending_credit_amount = round(
                float(invoice.pending_credit_amount or 0) + amount, 2)
            cn = CreditNote(
                company_id=invoice.company_id,
                customer_id=invoice.customer_id,
                invoice_id=invoice.id, amount=amount, reason=reason)
            db.session.add(cn)
        refund = Refund(
            company_id=invoice.company_id, number=ref_no,
            invoice_id=invoice.id, type=refund_type, amount=amount,
            reason=reason, journal_entry_id=None)
        db.session.add(refund)
        db.session.flush()
        if refund_type == RefundType.FULL:
            # Physical restock only — COGS was never recognised.
            _apply_inventory_side_for_refund(
                invoice, refund, created_by, cogs_cap=0)
            invoice.paid_amount_before_void = paid
            invoice.paid_amount = 0.0
            invoice.status = InvoiceStatus.REFUNDED
        db.session.commit()
        if notify:
            try:
                from app.services.email import (
                    send_refund_email, send_credit_note_email)
                if refund_type == RefundType.CREDIT_NOTE:
                    cn = CreditNote.query.filter_by(
                        invoice_id=invoice.id).order_by(
                        CreditNote.id.desc()).first()
                    if cn:
                        send_credit_note_email(invoice, cn)
                else:
                    send_refund_email(invoice, refund)
            except Exception:
                import logging
                logging.getLogger("ledgeros.invoicing").exception(
                    "refund email failed")
        return refund

    sales_returns = get_account_by_code(invoice.company_id, "4300")
    if not sales_returns:
        raise LedgerError(
            "حساب مردودات المبيعات (4300) غير موجود — راجع شجرة الحسابات")
    vat_payable = get_account_by_code(invoice.company_id, "2120")
    from app.services.subsidiary import party_ar_account
    ar = party_ar_account(invoice)
    cash = get_account_by_code(invoice.company_id, "1110")
    if not ar or not cash:
        raise LedgerError("حسابات النقدية / العملاء غير موجودة")

    # Recognised revenue/VAT caps (base currency). Legacy invoices
    # (basis NULL) were recognised in full at send.
    if basis:
        rec_revenue = round(float(invoice.recognized_revenue_amount or 0), 2)
        rec_tax = round(float(invoice.recognized_tax_amount or 0), 2)
        rec_cogs = round(float(invoice.recognized_cogs_amount or 0), 2)
    else:
        rec_revenue = round(float(invoice.taxable_base
                                  or invoice.subtotal or 0), 2)
        rec_tax = round(float(invoice.tax_amount or 0), 2)
        rec_cogs = _invoice_cogs_total(invoice)
    rec_gross_base = round(rec_revenue + rec_tax, 2)

    # Split a gross refund amount into returns/VAT at the invoice ratio.
    invoice_total = float(invoice.total or 0)
    invoice_tax = float(invoice.tax_amount or 0)
    if invoice_total > 0 and invoice_tax > 0:
        refund_tax = round(amount * invoice_tax / invoice_total, 2)
        refund_net = round(amount - refund_tax, 2)
    else:
        refund_tax, refund_net = 0.0, amount

    clawback_base = amount
    entry = None
    if refund_type == RefundType.CREDIT_NOTE:
        # Cap at the AR remainder — crediting more would drive the
        # customer sub-account negative. Cash-paid slices go through
        # PARTIAL refund instead.
        ar_remainder = round(net_total - paid, 2) if not is_foreign else 0.0
        if is_foreign:
            # No AR exists on FX invoices; pending-credit path above
            # handles pre-collection, after that use PARTIAL/FULL.
            raise LedgerError(
                "إشعار دائن على فاتورة عملة أجنبية بعد التحصيل غير "
                "متاح — استخدم استردادًا جزئيًا")
        if amount > ar_remainder + 0.01:
            raise LedgerError(
                f"الإشعار الدائن ({amount:.2f}) أكبر من رصيد الذمم "
                f"المتبقي ({ar_remainder:.2f}) — الجزء المحصّل يُسترد "
                "نقديًا باسترداد جزئي")
        refund_net = min(refund_net, rec_revenue)
        refund_tax = round(amount - refund_net, 2)
        cn = CreditNote(
            company_id=invoice.company_id,
            customer_id=invoice.customer_id,
            invoice_id=invoice.id, amount=amount, reason=reason)
        db.session.add(cn)
        debit_lines = [{
            "account_id": sales_returns.id, "debit": refund_net,
            "credit": 0, "memo": "مردودات مبيعات",
        }]
        if refund_tax > 0.005 and vat_payable:
            debit_lines.append({
                "account_id": vat_payable.id, "debit": refund_tax,
                "credit": 0, "memo": "عكس ضريبة المخرجات"})
        entry = post_journal(
            company_id=invoice.company_id,
            description=(f"Credit Note للعميل "
                         f"{invoice.customer.name if invoice.customer else ''}"
                         f" — فاتورة #{invoice.number}"),
            lines=debit_lines + [{
                "account_id": ar.id, "debit": 0, "credit": amount,
                "memo": "رصيد دائن للعميل"}],
            entry_date=date.today(), reference=ref_no,
            currency=invoice.currency, created_by=created_by,
            source_type="credit_note", source_id=invoice.id,
            commit=False)
        invoice.recognized_revenue_amount = round(
            rec_revenue - refund_net, 2)
        invoice.recognized_tax_amount = round(rec_tax - refund_tax, 2)
        invoice.recognized_amount = round(
            float(invoice.recognized_amount or 0) - amount, 2) \
            if basis else invoice.recognized_amount
        clawback_base = 0.0
    elif refund_type == RefundType.FULL:
        if is_foreign:
            # Reverse only what was recognised; cash returns exactly
            # the recognised gross (rounding-settled at collection).
            debit_net, debit_tax = rec_revenue, rec_tax
            cash_credit, ar_credit = rec_gross_base, 0.0
            clawback_base = rec_gross_base
        else:
            debit_net, debit_tax = rec_revenue, rec_tax
            cash_credit = paid
            ar_credit = round(rec_gross_base - paid, 2)
            if ar_credit < -0.01:
                raise LedgerError("رصيد الذمم لا يطابق الاعتراف")
            ar_credit = max(0.0, ar_credit)
            clawback_base = paid
        debit_lines = []
        if debit_net > 0.005:
            debit_lines.append({
                "account_id": sales_returns.id, "debit": debit_net,
                "credit": 0, "memo": "مردودات مبيعات"})
        if debit_tax > 0.005 and vat_payable:
            debit_lines.append({
                "account_id": vat_payable.id, "debit": debit_tax,
                "credit": 0, "memo": "عكس ضريبة المخرجات"})
        credit_lines = []
        if cash_credit > 0.005:
            credit_lines.append({
                "account_id": cash.id, "debit": 0,
                "credit": cash_credit, "memo": "صرف نقدي للعميل"})
        if ar_credit > 0.005:
            credit_lines.append({
                "account_id": ar.id, "debit": 0, "credit": ar_credit,
                "memo": "إلغاء الذمم"})
        if debit_lines and credit_lines:
            desc = (f"استرداد للعميل "
                    f"{invoice.customer.name if invoice.customer else ''}"
                    f" — فاتورة #{invoice.number}") \
                if cash_credit > 0.005 else f"إلغاء فاتورة #{invoice.number}"
            entry = post_journal(
                company_id=invoice.company_id, description=desc,
                lines=debit_lines + credit_lines,
                entry_date=date.today(), reference=ref_no,
                currency=base_ccy if is_foreign else invoice.currency,
                created_by=created_by, source_type="refund",
                source_id=invoice.id, commit=False)
        invoice.paid_amount_before_void = paid
        invoice.paid_amount = 0.0
    else:  # PARTIAL — cash back, capped at recognised share
        if is_foreign:
            rate = float(invoice.fx_rate_at_receipt or 0)
            if rate <= 0:
                raise LedgerError("سعر صرف التحصيل غير مسجل")
            cash_credit = round(amount * rate, 2)
            if rec_gross_base > 0.005:
                refund_tax = round(
                    cash_credit * rec_tax / rec_gross_base, 2)
            else:
                refund_tax = 0.0
            refund_net = round(cash_credit - refund_tax, 2)
            clawback_base = cash_credit
        else:
            cash_credit = amount
        refund_net = min(refund_net, rec_revenue)
        refund_tax = round(cash_credit - refund_net, 2) \
            if is_foreign else min(refund_tax, rec_tax)
        if not is_foreign:
            refund_net = round(cash_credit - refund_tax, 2)
        debit_lines = [{
            "account_id": sales_returns.id, "debit": refund_net,
            "credit": 0, "memo": "مردودات مبيعات"}]
        if refund_tax > 0.005 and vat_payable:
            debit_lines.append({
                "account_id": vat_payable.id, "debit": refund_tax,
                "credit": 0, "memo": "عكس ضريبة المخرجات"})
        entry = post_journal(
            company_id=invoice.company_id,
            description=(f"استرداد جزئي للعميل "
                         f"{invoice.customer.name if invoice.customer else ''}"
                         f" — فاتورة #{invoice.number}"),
            lines=debit_lines + [{
                "account_id": cash.id, "debit": 0,
                "credit": cash_credit, "memo": "صرف نقدي للعميل"}],
            entry_date=date.today(), reference=ref_no,
            currency=base_ccy if is_foreign else invoice.currency,
            created_by=created_by, source_type="refund",
            source_id=invoice.id, commit=False)
        invoice.paid_amount = max(0.0, round(paid - amount, 2))
        invoice.recognized_revenue_amount = round(
            rec_revenue - refund_net, 2)
        invoice.recognized_tax_amount = round(rec_tax - refund_tax, 2)
        if basis and not is_foreign:
            invoice.recognized_amount = round(
                float(invoice.recognized_amount or 0) - amount, 2)
        elif is_foreign:
            invoice.recognized_amount = round(
                float(invoice.recognized_amount or 0) - amount, 4)

    refund = Refund(
        company_id=invoice.company_id, number=ref_no,
        invoice_id=invoice.id, type=refund_type, amount=amount,
        reason=reason,
        journal_entry_id=entry.id if entry else None)
    db.session.add(refund)
    db.session.flush()

    if refund_type == RefundType.FULL:
        _apply_inventory_side_for_refund(
            invoice, refund, created_by, cogs_cap=rec_cogs)
        # Recognition fully reversed; recognized_at stays as history.
        invoice.recognized_amount = 0
        invoice.recognized_revenue_amount = 0
        invoice.recognized_tax_amount = 0
        invoice.recognized_cogs_amount = 0

    try:
        from app.services.sales_commissions import record_commission_refund
        record_commission_refund(
            invoice, refund, clawback_base,
            refund_date=date.today(), created_by=created_by)
    except Exception:
        import logging
        logging.getLogger("ledgeros.invoicing").exception(
            "Failed to record commission clawback for refund on invoice %s",
            invoice.number)

    if refund_type == RefundType.FULL:
        invoice.status = InvoiceStatus.REFUNDED
    elif refund_type == RefundType.PARTIAL:
        invoice.status = InvoiceStatus.PARTIALLY_REFUNDED

    db.session.commit()

    if notify:
        try:
            from app.services.email import send_refund_email, send_credit_note_email
            if refund_type == RefundType.CREDIT_NOTE:
                cn = CreditNote.query.filter_by(invoice_id=invoice.id).order_by(CreditNote.id.desc()).first()
                if cn:
                    send_credit_note_email(invoice, cn)
            else:
                send_refund_email(invoice, refund)
        except Exception:
            import logging
            logging.getLogger("ledgeros.invoicing").exception("refund email failed")
    try:
        from app.services.activity import log_action
        log_action(
            action_type="CREATE", entity_type="refund",
            entity_id=refund.id if refund else None,
            entity_label=f"استرداد على فاتورة {invoice.number}",
            company_id=invoice.company_id,
            extra_data={"invoice_id": invoice.id,
                        "type": str(refund_type),
                        "amount": float(getattr(refund, 'amount', 0) or 0)},
        )
    except Exception:
        pass
    return refund


# ─── MARSOUD-TKT-ADMIN-VOID-SAAS-INVOICE (2026-08-31) ─────────────
# Shared void-invoice service. The tenant-side route
# (`invoices.delete`) and the super-admin shortcut on the SaaS
# subscriptions page both call this so behavior stays byte-identical.
# Before this existed the delete logic lived inline in
# routes/invoices.py:delete — extracted here so the ticket "run the
# same function from the admin page (not a new function)" is
# literally true, not just morally.
def void_invoice(invoice, reason, actor_id):
    """Void an invoice — the "delete" semantic used everywhere.

    * DRAFT (never posted a journal): hard-delete the row (items
      cascade via cascade='all, delete-orphan' on Invoice.items).
    * Anything else: issue a FULL refund (reverses AR/VAT/revenue/
      cash, restocks inventory, claws back commission), then stamp
      status=VOIDED + voided_at + voided_by_id + void_reason so the
      list surfaces it as "deleted" instead of "refunded" — the
      user's intent was delete, not customer-requested refund.

    Idempotent-ish: raises RuntimeError if the invoice is already
    VOIDED or REFUNDED so the caller can flash a friendly message
    without double-reversing the journal.

    Returns "deleted" (hard) or "voided" (soft) — callers can adjust
    the success flash based on the result.
    """
    from datetime import datetime as _dt

    if invoice.status in (InvoiceStatus.REFUNDED, InvoiceStatus.VOIDED):
        raise RuntimeError("الفاتورة معكوسة/ملغاة بالفعل")

    reason = (reason or "").strip() or "حذف الفاتورة"

    if invoice.status == InvoiceStatus.DRAFT:
        db.session.delete(invoice)
        db.session.commit()
        return "deleted"

    # Posted invoice — reverse via FULL refund, then relabel VOIDED.
    issue_refund(
        invoice, RefundType.FULL, reason=reason,
        created_by=actor_id, notify=False,
    )
    from app.models.inventory import ProductSerial
    for sn_obj in ProductSerial.query.filter_by(
        company_id=invoice.company_id, sale_invoice_id=invoice.id, status="SOLD"
    ).all():
        sn_obj.status = "IN_STOCK"
        sn_obj.sale_invoice_id = None
    invoice.status = InvoiceStatus.VOIDED
    invoice.voided_at = _dt.utcnow()
    invoice.voided_by_id = actor_id
    invoice.void_reason = reason
    db.session.commit()

    # MARSOUD-INVOICE-CANCEL-EMAIL-01 (2026-10-18) — notify the
    # customer that the invoice they received is now cancelled.
    # Idempotency guard via `cancel_email_sent_at` so a retry can't
    # re-send.  Non-blocking: a mail failure logs but does NOT roll
    # back the void — the ledger reversal already committed above.
    if invoice.cancel_email_sent_at is None:
        try:
            from app.services.email import send_invoice_cancelled_email
            # MARSOUD-PERF-QUEUE-01 — "queued" means the worker
            # stamps cancel_email_sent_at after the real send.
            if send_invoice_cancelled_email(invoice) is True:
                invoice.cancel_email_sent_at = _dt.utcnow()
                db.session.commit()
        except Exception:
            import logging
            logging.getLogger("ledgeros.invoicing").exception(
                "cancel email failed for invoice %s", invoice.number)
    return "voided"


def update_overdue_statuses(company_id, force=False):
    """Mark invoices as overdue if past due_date and unpaid.

    MARSOUD-REALTIME-SPEED-01 — one bulk UPDATE instead of loading +
    committing every row on each list open, throttled to once per
    10 minutes per company (the brief's is_overdue is computed from
    due_date anyway, so the display never waits for the sweep).
    """
    from app.services import perf_cache
    key = f"overdue_sweep:{company_id}"
    if not force and perf_cache.get(key) is not None:
        return 0
    perf_cache.set(key, True, 600)
    today = date.today()
    updated = Invoice.query.filter(
        Invoice.company_id == company_id,
        Invoice.status.in_([InvoiceStatus.SENT,
                            InvoiceStatus.PARTIALLY_PAID]),
        Invoice.due_date < today,
    ).update({Invoice.status: InvoiceStatus.OVERDUE},
             synchronize_session=False)
    db.session.commit()
    if updated:
        # Bulk UPDATE bypasses mapper events; announce explicitly so
        # the change feed still refreshes invoice surfaces.
        try:
            from app.models.change_log import CompanyChangeLog
            db.session.add(CompanyChangeLog(
                company_id=company_id, surface="invoices",
                entity_type="Invoice", entity_id=None,
                action="updated"))
            db.session.commit()
        except Exception:
            db.session.rollback()
    return updated


def restore_invoice(invoice, actor_id=None):
    """MARSOUD-INVOICE-RECOGNITION-01 — restore a VOIDED invoice.

    * Voided before recognition (no refund journal): re-deduct the
      physical stock, clear void state, back to SENT/OVERDUE. No
      journal — recognition still waits for first payment.
    * Voided after recognition: post the exact compensating entry
      of the full-refund journal, re-deduct stock + re-post COGS,
      reinstate paid_amount from the void snapshot and the
      recognised state, so AR/revenue/VAT/COGS/cash all reconcile.
    """
    if invoice.status != InvoiceStatus.VOIDED:
        raise LedgerError("الفاتورة ليست ملغاة")
    refund = (Refund.query.filter_by(
        invoice_id=invoice.id, type=RefundType.FULL)
        .order_by(Refund.id.desc()).first())
    refund_entry = None
    if refund and refund.journal_entry_id:
        from app.models import JournalEntry
        refund_entry = db.session.get(JournalEntry, refund.journal_entry_id)

    if refund_entry is not None:
        lines = [{
            "account_id": ln.account_id,
            "debit": round(float(ln.credit or 0), 2),
            "credit": round(float(ln.debit or 0), 2),
            "memo": "استرجاع فاتورة ملغاة",
            "cost_center_id": ln.cost_center_id,
        } for ln in refund_entry.lines
            if float(ln.debit or 0) > 0.005 or float(ln.credit or 0) > 0.005]
        if lines:
            post_journal(
                company_id=invoice.company_id,
                description=f"استرجاع فاتورة #{invoice.number} بعد الإلغاء",
                lines=lines, entry_date=date.today(),
                reference=f"RST-{invoice.number}",
                currency=refund_entry.currency, created_by=actor_id,
                source_type="invoice_restore", source_id=invoice.id,
                commit=False)

    # Re-deduct stock (void restocked it). COGS journal only when the
    # sale had been recognised — a pending-recognition invoice goes
    # back to waiting for first payment with stock out, no COGS.
    was_recognized = refund_entry is not None
    cogs_total = _apply_inventory_side_for_invoice(
        invoice, None, actor_id, skip_cogs_journal=not was_recognized)
    db.session.flush()

    paid_before = invoice.paid_amount_before_void
    invoice.paid_amount = round(float(paid_before or 0), 2) \
        if was_recognized else 0.0
    if was_recognized:
        net_total = _net_recognizable_total(invoice)
        total = float(invoice.total or 0)
        tax = float(invoice.tax_amount or 0)
        net_tax = round(net_total * tax / total, 2) if total > 0 else 0.0
        invoice.recognized_amount = net_total
        invoice.recognized_tax_amount = net_tax
        invoice.recognized_revenue_amount = round(net_total - net_tax, 2)
        invoice.recognized_cogs_amount = round(float(cogs_total or 0), 2)
        if not invoice.recognized_at:
            invoice.recognized_at = datetime.utcnow()
    invoice.paid_amount_before_void = None
    invoice.voided_at = None
    invoice.voided_by_id = None
    invoice.void_reason = None
    invoice.cancel_email_sent_at = None
    if (invoice.paid_amount
            + float(invoice.pending_credit_amount or 0)
            >= float(invoice.total or 0) - 0.01
            and float(invoice.total or 0) > 0):
        invoice.status = InvoiceStatus.PAID
    elif invoice.paid_amount > 0.005:
        invoice.status = InvoiceStatus.PARTIALLY_PAID
    elif invoice.due_date and invoice.due_date < date.today():
        invoice.status = InvoiceStatus.OVERDUE
    else:
        invoice.status = InvoiceStatus.SENT
    db.session.commit()
    return invoice
