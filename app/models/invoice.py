import enum
from datetime import datetime, date
from app import db


class InvoiceStatus(enum.Enum):
    DRAFT = "DRAFT"
    SENT = "SENT"
    PARTIALLY_PAID = "PARTIALLY_PAID"
    PAID = "PAID"
    OVERDUE = "OVERDUE"
    CANCELLED = "CANCELLED"
    REFUNDED = "REFUNDED"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    VOIDED = "VOIDED"   # ERP-02 — POS order fully reversed
    # MARSOUD-OPS-FOUNDATION §5.3 (2026-08-05) — the debt is forgiven, not
    # collected. Distinct from CANCELLED (the sale never happened) and
    # from REFUNDED (the money came back): the customer keeps the goods
    # and we stop expecting payment.
    #
    # The write-off OPERATION is not in this ticket. This member and its
    # aging exclusion are, because the aging tuples are EXCLUSION lists —
    # a status added later without touching them keeps ageing forever,
    # which is precisely the lying report the ticket describes.
    WRITTEN_OFF = "WRITTEN_OFF"


# MARSOUD-OPS-FOUNDATION §5.3 (2026-08-05) — statuses that owe nothing.
#
# The AR aging report used an inline tuple. Inline exclusion lists are how
# a new status ends up ageing forever: nothing fails, the report simply
# keeps claiming money that will never arrive. Naming the set gives the
# next status one obvious place to be considered.
#
# STILL INLINE ELSEWHERE, and worth revisiting when the write-off
# OPERATION is built (it is not part of this ticket): app/routes/
# invoices.py:107, app/routes/reports.py:185, app/services/export.py:1585,
# app/services/reminders.py:134, app/services/installments.py:77 and the
# agent tools. A written-off invoice must stop counting as revenue and as
# receivable in every one of them.
NON_RECEIVABLE_STATUSES = (
    InvoiceStatus.PAID,          # collected
    InvoiceStatus.CANCELLED,     # the sale never happened
    InvoiceStatus.REFUNDED,      # the money went back
    InvoiceStatus.VOIDED,        # reversed by a JE, ledger balance is zero
    InvoiceStatus.WRITTEN_OFF,   # forgiven — the balance stays, the claim
                                 # does not
)


class DiscountType(enum.Enum):
    NONE = "NONE"
    PERCENT = "PERCENT"
    FIXED = "FIXED"


class Invoice(db.Model):
    __tablename__ = "invoices"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False, index=True)
    number = db.Column(db.String(20), nullable=False)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=True)
    shift_id = db.Column(db.Integer, db.ForeignKey("cashier_shifts.id"), nullable=True, index=True)
    issue_date = db.Column(db.Date, default=date.today, nullable=False)
    due_date = db.Column(db.Date, nullable=False)
    currency = db.Column(db.String(3), default="SAR")
    subtotal = db.Column(db.Numeric(15, 4), default=0)
    invoice_discount_type = db.Column(db.Enum(DiscountType), default=DiscountType.NONE)
    invoice_discount_value = db.Column(db.Numeric(15, 4), default=0)
    invoice_discount_amount = db.Column(db.Numeric(15, 4), default=0)  # resolved value
    taxable_base = db.Column(db.Numeric(15, 4), default=0)
    tax_rate = db.Column(db.Numeric(5, 2), default=15.00)
    tax_amount = db.Column(db.Numeric(15, 4), default=0)
    total = db.Column(db.Numeric(15, 4), default=0)
    paid_amount = db.Column(db.Numeric(15, 4), default=0)
    # Snapshot at void/full-refund so restore can reinstate the
    # collected slice exactly (MARSOUD-INVOICE-RECOGNITION-01).
    paid_amount_before_void = db.Column(db.Numeric(15, 4), nullable=True)
    # MARSOUD-INVOICE-FX-01 (2026-09-08) — the exchange rate the
    # cashier entered when the LAST collection landed. Only ever set
    # for foreign-currency invoices (currency != company.base_currency);
    # NULL for every EGP invoice. Kept for audit + reports; not read
    # by any balance math (invoice.total / invoice.paid_amount stay in
    # the invoice's currency, whatever it is).
    fx_rate_at_receipt = db.Column(db.Numeric(15, 6), nullable=True)
    # MARSOUD-INVOICE-RECOGNITION-01 (Abdelhamid 2026-12-17) —
    # recognition basis snapshotted at send: "accrual" (journal at
    # send, legacy), "first_payment" (no journal until first money,
    # then full recognition: cash + AR remainder / revenue + VAT,
    # COGS in the same entry), "fx_proportional" (foreign currency,
    # proportional per collection). NULL = sent before this ticket
    # (already recognised at send — never touched retroactively).
    recognition_basis = db.Column(db.String(20), nullable=True, index=True)
    # Gross invoice total recognised in the ledger so far (full total
    # for accrual/first_payment once recognised; cumulative share
    # for fx). 0 while a first_payment invoice awaits first money.
    recognized_amount = db.Column(
        db.Numeric(15, 4), default=0, nullable=False)
    recognized_at = db.Column(db.DateTime, nullable=True)
    recognized_cogs_amount = db.Column(
        db.Numeric(15, 4), default=0, nullable=False)
    # Base-currency revenue/VAT actually recognised — the cap any
    # refund/credit-note reversal may debit, so a reversal can never
    # exceed what was recognised (FX partial recognition included).
    recognized_revenue_amount = db.Column(
        db.Numeric(15, 4), default=0, nullable=False)
    recognized_tax_amount = db.Column(
        db.Numeric(15, 4), default=0, nullable=False)
    # Credit notes issued BEFORE recognition: no journal yet, they
    # reduce the amount recognised at first payment instead of
    # crediting a non-existent AR balance.
    pending_credit_amount = db.Column(
        db.Numeric(15, 4), default=0, nullable=False)
    # MARSOUD-INVOICE-INSTALLMENTS-DISPLAY-01 (2026-09-08) — the
    # down-payment the cashier collected the moment they created the
    # invoice. Kept purely for the audit trail + the invoice view's
    # "دفعة مقدّمة عند الإصدار: X" line. Not read by any balance math
    # (the down-payment lives in the Payment table like any other
    # collection; this column is the metadata bit that says "yes, this
    # was the up-front slice"). NULL for plain invoices without one.
    down_payment_amount = db.Column(db.Numeric(15, 2), nullable=True)
    # MARSOUD-INVOICE-CUSTOM-INSTALLMENTS-01 (2026-10-10) — holds the
    # serialized {down_payment_amount, down_payment_method_id,
    # mode, rows:[{due_date, amount}]} payload when "Save as quote"
    # lands with an installments schedule (custom OR equal).  Lets
    # the operator author a plan at quote time, email the quote, and
    # convert to invoice later without re-entering dates/amounts.
    # Cleared on Send after the plan + down-payment are applied via
    # `app/services/installments.py::apply_pending_plan`.  NULL for
    # every existing invoice; `apply_pending_plan` treats absence as
    # "no stored plan" and returns silently.
    pending_plan_json = db.Column(db.Text, nullable=True)
    status = db.Column(db.Enum(InvoiceStatus), default=InvoiceStatus.DRAFT, nullable=False)
    notes = db.Column(db.Text)              # customer-facing
    internal_notes = db.Column(db.Text)     # private to the company
    send_reminders = db.Column(db.Boolean, default=True)

    # ERP-02 — POS-specific fields. Columns exist in DB from migration
    # n2b8f5d4e1a9 (POS phase 2).
    source = db.Column(db.String(20), default="MANUAL", nullable=False, index=True)
    cashier_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    cash_received = db.Column(db.Numeric(15, 4))
    voided_at = db.Column(db.DateTime)
    voided_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    void_reason = db.Column(db.Text)

    # MARSOUD-INVOICE-CANCEL-EMAIL-01 (2026-10-18) — stamp when the
    # cancellation notification landed in the customer's inbox, so a
    # retry / double-POST through /resend-cancel-email cannot fire a
    # second notification for the same void.  NULL = never sent (no
    # customer email on file, SMTP down, or still DRAFT).
    cancel_email_sent_at = db.Column(db.DateTime, nullable=True)

    # MARSOUD-LOYALTY-POINTS-01 — cache for display + the anchor
    # `reverse_points_for_invoice` reads on void. `loyalty_points_awarded_at`
    # doubles as the idempotency guard for `award_points_for_invoice`
    # so re-calling it on the same invoice is a no-op.
    loyalty_points_earned = db.Column(db.Integer, default=0, nullable=False)
    loyalty_points_redeemed = db.Column(db.Integer, default=0, nullable=False)
    loyalty_points_awarded_at = db.Column(db.DateTime, nullable=True)

    # MARSOUD-51 — optional PDF fields
    po_reference = db.Column(db.String(100))
    sales_rep_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    payment_terms_days = db.Column(db.Integer)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # MARSOUD-INVOICE-CREATOR (Abdelhamid 2026-07-13) — the user who
    # authored this invoice. Backfilled from cashier_id for POS rows;
    # NULL for legacy manual invoices where no creator was recorded.
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                              nullable=True)

    cashier = db.relationship("User", foreign_keys=[cashier_id])
    voided_by = db.relationship("User", foreign_keys=[voided_by_id])
    sales_rep = db.relationship("User", foreign_keys=[sales_rep_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])

    company = db.relationship("Company", backref=db.backref("invoices", lazy="dynamic"))
    customer = db.relationship("Customer", backref=db.backref("invoices", lazy="dynamic"))
    items = db.relationship("InvoiceItem", backref="invoice", cascade="all, delete-orphan")
    payments = db.relationship("Payment", backref="invoice", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_company_invoice_number"),
    )

    @property
    def balance(self):
        return float(self.total or 0) - float(self.paid_amount or 0)

    # MARSOUD-INVOICE-RECOGNITION-01 — recognition state for UI/reports.
    @property
    def recognition_pending(self):
        """Sent under first_payment, no money yet: operationally due
        but with NO ledger AR/revenue/VAT/COGS yet."""
        return (self.recognition_basis == "first_payment"
                and not self.recognized_at
                and self.status not in (InvoiceStatus.DRAFT,
                                        InvoiceStatus.VOIDED,
                                        InvoiceStatus.CANCELLED,
                                        InvoiceStatus.REFUNDED))

    @property
    def recognition_label_ar(self):
        if self.recognition_basis == "first_payment":
            if self.recognized_at:
                return ("رُحّلت عند أول دفعة بتاريخ "
                        + self.recognized_at.strftime("%Y-%m-%d"))
            if self.status == InvoiceStatus.DRAFT:
                return "مسودة — لم تُرسل بعد"
            return "لم تُرحّل بعد — بانتظار أول دفعة"
        if self.recognition_basis == "fx_proportional":
            if float(self.recognized_amount or 0) > 0.005:
                return "تُرحّل نسبيًا مع كل تحصيل (عملة أجنبية)"
            return "لم تُرحّل بعد — تُرحّل نسبيًا عند التحصيل (عملة أجنبية)"
        if self.status == InvoiceStatus.DRAFT:
            return "مسودة — لم تُرسل بعد"
        return "رُحّلت عند الإرسال (أساس الاستحقاق)"

    @property
    def is_pos(self):
        return self.source == "POS"

    @property
    def is_voided(self):
        return self.status == InvoiceStatus.VOIDED

    @property
    def change_due(self):
        if self.cash_received is None:
            return None
        return float(self.cash_received) - float(self.total or 0)

    def recalc(self):
        """Compute totals respecting line-level and invoice-level discounts.
        Tax is applied AFTER discounts (per Saudi/Egyptian VAT law).

        Flow: line_subtotal → line_discount → items_total → invoice_discount
              → taxable_base → tax_amount → total
        """
        items_total = 0.0
        for item in self.items:
            line_sub = float(item.quantity or 0) * float(item.unit_price or 0)
            line_disc = _resolve_discount(item.discount_type, item.discount_value, line_sub)
            item.line_total = line_sub - line_disc
            items_total += item.line_total
        self.subtotal = items_total

        inv_disc = _resolve_discount(self.invoice_discount_type, self.invoice_discount_value, items_total)
        self.invoice_discount_amount = inv_disc
        self.taxable_base = items_total - inv_disc
        self.tax_amount = float(self.taxable_base) * float(self.tax_rate or 0) / 100.0
        self.total = float(self.taxable_base) + float(self.tax_amount)


def _resolve_discount(dtype, value, base):
    """Convert a discount spec to an absolute amount, clamped to [0, base]."""
    if not dtype or dtype == DiscountType.NONE or not value:
        return 0.0
    v = float(value)
    if dtype == DiscountType.PERCENT:
        amt = base * v / 100.0
    else:
        amt = v
    return max(0.0, min(amt, base))


class InvoiceItem(db.Model):
    __tablename__ = "invoice_items"
    id = db.Column(db.Integer, primary_key=True)
    # MARSOUD-POS-ORPHAN-CASCADE (Abdelhamid 2026-07-22) — CASCADE
    # at the DB level so bulk-SQL invoice deletes (hard_delete_company,
    # DBA cleanup, backup restore) don't leave orphan items behind
    # that get re-adopted by SQLAlchemy's relationship loader when a
    # PK is reused.
    invoice_id = db.Column(
        db.Integer,
        db.ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False)
    # MARSOUD-POS-ORPHAN-CASCADE — denormalized company_id so company-
    # scoped bulk deletes + zombie sweeps don't need the invoice join.
    company_id = db.Column(db.Integer,
                           db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"))
    description = db.Column(db.String(255), nullable=False)
    quantity = db.Column(db.Numeric(10, 3), default=1)
    unit_price = db.Column(db.Numeric(15, 4), default=0)
    discount_type = db.Column(db.Enum(DiscountType), default=DiscountType.NONE)
    discount_value = db.Column(db.Numeric(15, 4), default=0)
    line_total = db.Column(db.Numeric(15, 4), default=0)

    # ERP-01 — inventory line targets + frozen-at-sale cost basis.
    # Columns exist in DB from migration m1a4e7c9b3f6.
    variant_id = db.Column(db.Integer, db.ForeignKey("product_variants.id"))
    warehouse_id = db.Column(db.Integer, db.ForeignKey("warehouses.id"))
    unit_cost_at_sale = db.Column(db.Numeric(15, 4), default=0, nullable=False)

    # MARSOUD-UNIT-CONVERSION-01 — unit the cashier picked at sale time
    # + the resulting quantity in base units. Both nullable for
    # backward-compat: an item with unit_id=NULL is treated as already
    # being in the base unit (base_quantity = quantity).
    unit_id = db.Column(db.Integer, db.ForeignKey("product_units.id"))
    lot_number = db.Column(db.String(80), nullable=True)
    expiry_date = db.Column(db.Date, nullable=True)
    serial_numbers_text = db.Column(db.Text, nullable=True)
    base_quantity = db.Column(db.Numeric(15, 4))

    # MARSOUD-COST-CENTERS-01 — dimension stored on the item so a
    # future refactor of `post_invoice_to_ledger` (which today emits
    # ONE aggregate revenue credit) can split per cost center. Not
    # threaded into the current JE this ticket.
    cost_center_id = db.Column(
        db.Integer, db.ForeignKey("cost_centers.id"),
        nullable=True, index=True)

    # MARSOUD-PRODUCT-BUNDLES-01 — visual-grouping markers. Every
    # component expanded from the same bundle sale carries the same
    # bundle_ref (a short UUID hex) so receipt + invoice PDF can
    # group them under a single "bundle name × qty — total" line
    # without persisting a wrapper row that would break Invoice.recalc
    # or post_invoice_to_ledger. NULL for every non-bundle line.
    bundle_ref = db.Column(db.String(20), nullable=True, index=True)
    bundle_product_id = db.Column(
        db.Integer, db.ForeignKey("products.id"), nullable=True)

    # MARSOUD-DUAL-UOM-WEIGHT-01 pt 2 (Abdelhamid 2026-07-25) — for
    # products with tracks_piece_count=True (gold, silver, meat…),
    # this records how many DISCRETE pieces the customer took. The
    # weight (grams) still lives in `quantity`. Both flow through
    # the inventory service in ONE transaction so avg_cost stays
    # weight-based and the piece counter stays exact. NULL for
    # every other product (backward-compatible default).
    sold_pieces = db.Column(db.Numeric(15, 2), nullable=True)

    # MARSOUD-PRODUCT-BUNDLES-01 — two FKs to `products.id` now exist
    # (product_id + bundle_product_id). Explicit foreign_keys keeps
    # the existing `.product` accessor pointing at the actual product.
    product = db.relationship("Product", foreign_keys=[product_id])
    bundle_product = db.relationship(
        "Product", foreign_keys=[bundle_product_id])
    variant = db.relationship("ProductVariant", foreign_keys=[variant_id])
    warehouse = db.relationship("Warehouse", foreign_keys=[warehouse_id])
    unit = db.relationship("ProductUnit", foreign_keys=[unit_id])

    @property
    def gross(self):
        return float(self.quantity or 0) * float(self.unit_price or 0)

    @property
    def total(self):
        # Backward-compat — pre-discount gross
        return self.gross


class InvoiceReminderSent(db.Model):
    """Tracks which reminder thresholds have already fired for an invoice.

    threshold_kind: 'before' (days before due) or 'overdue' (days after due).
    threshold_days: integer. Together with kind they uniquely identify a reminder
    type so it doesn't fire twice.
    """
    __tablename__ = "invoice_reminders_sent"
    id = db.Column(db.Integer, primary_key=True)
    # MARSOUD-POS-ORPHAN-CASCADE (Abdelhamid 2026-07-22) — same
    # CASCADE + company_id shape as invoice_items.
    invoice_id = db.Column(
        db.Integer,
        db.ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False, index=True)
    company_id = db.Column(db.Integer,
                           db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    threshold_kind = db.Column(db.String(10), nullable=False)
    threshold_days = db.Column(db.Integer, nullable=False)
    sent_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    invoice = db.relationship("Invoice", backref=db.backref("reminders_sent", cascade="all, delete-orphan"))

    __table_args__ = (
        db.UniqueConstraint("invoice_id", "threshold_kind", "threshold_days",
                            name="uq_invoice_reminder_threshold"),
    )


class Payment(db.Model):
    __tablename__ = "payments"
    id = db.Column(db.Integer, primary_key=True)
    # MARSOUD-POS-ORPHAN-CASCADE (Abdelhamid 2026-07-22).
    invoice_id = db.Column(
        db.Integer,
        db.ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False)
    company_id = db.Column(db.Integer,
                           db.ForeignKey("companies.id"),
                           nullable=False, index=True)
    amount = db.Column(db.Numeric(15, 4), nullable=False)
    payment_date = db.Column(db.Date, default=date.today, nullable=False)
    payment_method_id = db.Column(db.Integer, db.ForeignKey("payment_methods.id"))
    method = db.Column(db.String(30), default="cash")  # historical fallback
    notes = db.Column(db.Text)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    # MARSOUD-INVOICE-FX-01 — foreign-currency payment: the rate the
    # cashier entered at collection time. NULL for base-currency
    # payments (every EGP payment on an EGP-tenant EGP invoice).
    fx_rate = db.Column(db.Numeric(15, 6), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    payment_method = db.relationship("PaymentMethod")


# MARSOUD-POS-ORPHAN-CASCADE (Abdelhamid 2026-07-22) — defence-in-depth
# auto-fill of company_id for the three child models that gained it in
# migration a6c9f2e5b8d1. Every real caller has been updated to pass
# company_id explicitly, but many test fixtures + any future caller
# who forgets would trip the NOT NULL. This listener resolves it from
# invoice_id at INSERT time so a forgotten company_id is never fatal —
# same pattern as Company.subdomain's auto-fill listener.
from sqlalchemy import event as _sa_event


def _fill_company_id_from_invoice(mapper, connection, target):
    if getattr(target, "company_id", None):
        return
    inv_id = getattr(target, "invoice_id", None)
    if not inv_id:
        return
    row = connection.execute(
        Invoice.__table__.select().with_only_columns(
            Invoice.__table__.c.company_id
        ).where(Invoice.__table__.c.id == inv_id)
    ).first()
    if row and row[0]:
        target.company_id = row[0]


for _cls in (InvoiceItem, InvoiceReminderSent, Payment):
    _sa_event.listen(
        _cls, "before_insert", _fill_company_id_from_invoice)
