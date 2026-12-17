"""Shared audit teardown helper.

Each audit script builds a fixture company + a mountain of children.
The company-scoped tables (accounts, invoices, journal_entries, etc.)
get wiped by iterating `db.metadata.sorted_tables` and matching on
`company_id`. But GRANDCHILDREN like invoice_items (keyed on
invoice_id, no company_id) get skipped by that loop, leaving orphans.

SQLite reuses IDs. Orphans stick around and — when the next audit
run creates a fresh invoice/BOM/work_order that happens to grab a
recycled id — the old grandchildren wire themselves back to the new
parent. The symptom is stock balances that grow by "300 + 300" across
runs, or a BOM whose `bom.lines` mysteriously has 8 lines instead of 2.

`teardown_company(cid)` here:
  1. Grabs the doomed parents' IDs (invoices, vendor_bills,
     journal_entries, boms, work_orders, products).
  2. Deletes their grandchildren by that id list.
  3. Runs the company-scoped sweep.
  4. Deletes the Company row via raw SQL — sidesteps SQLAlchemy's
     cascade attempts to null out NOT NULL FKs on tracked objects.
  5. Sweeps any residual orphans across the DB (defensive).

Every audit script should call this instead of rolling its own.
"""
from sqlalchemy import text, inspect

from app import db


# (child_table, parent_id_column, parent_table). We look up parent_ids
# with WHERE company_id = :c on parent_table, then wipe children.
_GRANDCHILD_MAP = [
    ("invoice_items",           "invoice_id",       "invoices"),
    ("payments",                "invoice_id",       "invoices"),
    ("vendor_bill_items",       "bill_id",          "vendor_bills"),
    ("vendor_bill_payments",    "bill_id",          "vendor_bills"),
    ("journal_lines",           "entry_id",         "journal_entries"),
    ("bom_lines",               "bom_id",           "bill_of_materials"),
    ("work_order_consumption",  "work_order_id",    "work_orders"),
    ("product_units",           "product_id",       "products"),
    # employee history / accruals / leave — keyed on employee_id
    ("employee_history",        "employee_id",      "employees"),
    ("employee_accruals",       "employee_id",      "employees"),
    ("leave_balances",          "employee_id",      "employees"),
    ("leave_requests",          "employee_id",      "employees"),
    ("attendance_exceptions",   "employee_id",      "employees"),
    ("payroll_lines",           "employee_id",      "employees"),
    # invoice reminders (per company via invoice)
    ("invoice_reminders_sent",  "invoice_id",       "invoices"),
]


def teardown_company(company_id):
    """Wipe every trace of `company_id` from the DB. Safe on partial
    schemas — tables that don't exist in the current DB are skipped.

    MARSOUD-TESTS-PORTAL-SEC-01 (Abdelhamid 2026-12-17) — the old
    hand-maintained grandchild list + sorted-tables sweep broke once
    SQLite FK enforcement was switched on (2026-09-30): any
    grandchild missing from _GRANDCHILD_MAP (role_permissions,
    invoice_installments children, …) or self-referential company
    table (accounts.parent_id) failed the DELETE mid-sweep. Now the
    doomed row set is computed from the metadata FK graph itself —
    every company-scoped row, plus (transitively) every row in a
    non-company table that FK-references a doomed row — and the
    deletes run in one transaction with FK checks deferred to
    commit, so delete order no longer matters. The final state is
    still fully FK-consistent or the commit fails loudly.
    """
    db.session.rollback()
    db.session.close()
    insp = inspect(db.engine)
    live = set(insp.get_table_names())
    live_cols = {name: {c["name"] for c in insp.get_columns(name)}
                 for name in live}
    meta = {t.name: t for t in db.metadata.tables.values()
            if t.name in live}
    with db.engine.begin() as conn:
        # 1. Doomed ids: company-scoped rows first…
        doomed = {}          # table name -> set of ids
        if "companies" in live:
            doomed["companies"] = {company_id}
        for name, tbl in meta.items():
            if "company_id" in live_cols[name] and "id" in live_cols[name]:
                ids = {r[0] for r in conn.execute(text(
                    f"SELECT id FROM {name} WHERE company_id = :c"),
                    {"c": company_id})}
                if ids:
                    doomed[name] = ids
        # …then transitively, rows in tables WITHOUT company_id that
        # reference a doomed row (grandchildren of any depth).
        changed = True
        while changed:
            changed = False
            for name, tbl in meta.items():
                if "company_id" in live_cols[name] or "id" not in live_cols[name]:
                    continue
                known = doomed.get(name, set())
                for col in tbl.columns:
                    for fk in col.foreign_keys:
                        parent = fk.column.table.name
                        parent_ids = doomed.get(parent)
                        if not parent_ids or col.name not in live_cols[name]:
                            continue
                        for chunk in _chunks(sorted(parent_ids)):
                            ids = {r[0] for r in conn.execute(text(
                                f"SELECT id FROM {name} "
                                f"WHERE {col.name} IN ({_id_list(chunk)})"))}
                            if not ids <= known:
                                known |= ids
                                doomed[name] = known
                                changed = True
        # Legacy explicit map (covers anything metadata can't see).
        for child, fk, parent in _GRANDCHILD_MAP:
            if child not in live or parent not in live:
                continue
            if "company_id" not in live_cols.get(parent, set()):
                continue
            ids = {r[0] for r in conn.execute(text(
                f"SELECT id FROM {child} WHERE {fk} IN "
                f"(SELECT id FROM {parent} WHERE company_id = :c)"),
                {"c": company_id})}
            if ids:
                doomed.setdefault(child, set()).update(ids)

        # 2. Delete doomed rows by id (order-free: FK checks deferred).
        # NOTE: the pragma must be set here, after the SELECTs above —
        # pysqlite runs them outside a transaction and that resets
        # defer_foreign_keys to OFF before the first DELETE begins one.
        if conn.dialect.name == "sqlite":
            conn.execute(text("PRAGMA defer_foreign_keys=ON"))
        for name, ids in doomed.items():
            if name == "companies" or not ids:
                continue
            for chunk in _chunks(sorted(ids)):
                conn.execute(text(
                    f"DELETE FROM {name} WHERE id IN ({_id_list(chunk)})"))
        # 3. Company-scoped sweep for live tables metadata doesn't know
        #    (raw-SQL tables like task_templates) + any id-less tables.
        for name in live:
            if "company_id" in live_cols[name] and name not in doomed:
                conn.execute(text(
                    f"DELETE FROM {name} WHERE company_id = :c"),
                    {"c": company_id})
        # 4. The Company row itself.
        if "companies" in live:
            conn.execute(text(
                "DELETE FROM companies WHERE id = :c"
            ), {"c": company_id})

        # Belt-and-braces: sweep any residual orphans anywhere in the DB.
        _sweep_orphans(conn, live)


def _chunks(ids, size=500):
    for i in range(0, len(ids), size):
        yield ids[i:i + size]


def _id_list(ids):
    return ",".join(str(int(i)) for i in ids)


def _sweep_orphans(conn, live):
    """Delete rows whose FK no longer resolves. Guards the next test
    run from lingering pollution."""
    if "invoice_items" in live:
        conn.execute(text(
            "DELETE FROM invoice_items WHERE invoice_id NOT IN (SELECT id FROM invoices)"
        ))
    if "payments" in live:
        conn.execute(text(
            "DELETE FROM payments WHERE invoice_id NOT IN (SELECT id FROM invoices)"
        ))
    if "vendor_bill_items" in live:
        conn.execute(text(
            "DELETE FROM vendor_bill_items WHERE bill_id NOT IN (SELECT id FROM vendor_bills)"
        ))
    if "journal_lines" in live:
        conn.execute(text(
            "DELETE FROM journal_lines WHERE entry_id NOT IN (SELECT id FROM journal_entries)"
        ))
    if "bom_lines" in live:
        conn.execute(text(
            "DELETE FROM bom_lines WHERE bom_id NOT IN (SELECT id FROM bill_of_materials)"
        ))
    if "work_order_consumption" in live:
        conn.execute(text(
            "DELETE FROM work_order_consumption WHERE work_order_id NOT IN (SELECT id FROM work_orders)"
        ))
    if "product_units" in live:
        conn.execute(text(
            "DELETE FROM product_units WHERE product_id NOT IN (SELECT id FROM products)"
        ))
    if "stock_balances" in live:
        conn.execute(text(
            "DELETE FROM stock_balances WHERE variant_id NOT IN (SELECT id FROM product_variants)"
        ))
        # MARSOUD-STOCK-BALANCE-CASCADE — the warehouse half, never swept
        # before. stock_balances has two FKs; only one was checked.
        if "warehouses" in live:
            conn.execute(text(
                "DELETE FROM stock_balances WHERE warehouse_id NOT IN (SELECT id FROM warehouses)"
            ))
    if "stock_movements" in live:
        conn.execute(text(
            "DELETE FROM stock_movements WHERE variant_id NOT IN (SELECT id FROM product_variants)"
        ))
    # User-scoped activity/notification tables. These caused a false
    # regression in audit_daily_reports where a fresh "empty" employee
    # inherited leftover activity rows from a prior audit's actor user
    # after SQLite recycled the user_id.
    if "user_activity_log" in live:
        conn.execute(text(
            "DELETE FROM user_activity_log WHERE user_id NOT IN (SELECT id FROM users)"
        ))
    if "task_activity_logs" in live:
        conn.execute(text(
            "DELETE FROM task_activity_logs WHERE user_id NOT IN (SELECT id FROM users)"
        ))
    if "lead_activities" in live:
        conn.execute(text(
            "DELETE FROM lead_activities WHERE created_by_id NOT IN (SELECT id FROM users)"
        ))
    if "lead_status_events" in live:
        conn.execute(text(
            "DELETE FROM lead_status_events WHERE changed_by_id NOT IN (SELECT id FROM users)"
        ))
    if "notifications" in live:
        conn.execute(text(
            "DELETE FROM notifications WHERE user_id NOT IN (SELECT id FROM users)"
        ))
    if "employee_daily_reports" in live:
        conn.execute(text(
            "DELETE FROM employee_daily_reports WHERE employee_id NOT IN (SELECT id FROM employees)"
        ))
    if "stock_lots" in live:
        conn.execute(text(
            "DELETE FROM stock_lots WHERE variant_id NOT IN (SELECT id FROM product_variants)"
        ))


def teardown_users(email_like):
    """Delete fixture users matching an email LIKE pattern, plus rows
    that FK-reference them (platform_audit_logs.actor_id, sessions,
    notifications, …) — with FK enforcement on, a bare
    DELETE FROM users fails once e.g. a void writes an audit row.
    MARSOUD-TESTS-PORTAL-SEC-01 (Abdelhamid 2026-12-17)."""
    db.session.rollback()
    db.session.close()
    insp = inspect(db.engine)
    live = set(insp.get_table_names())
    if "users" not in live:
        return
    with db.engine.begin() as conn:
        uids = [r[0] for r in conn.execute(text(
            "SELECT id FROM users WHERE email LIKE :p"),
            {"p": email_like})]
        if not uids:
            return
        id_list = _id_list(uids)
        # Collect (table, column) pairs FK-referencing users first —
        # SELECTs before the pragma (see teardown_company note).
        refs = []
        for tbl in db.metadata.tables.values():
            if tbl.name not in live or tbl.name == "users":
                continue
            for col in tbl.columns:
                if any(fk.column.table.name == "users"
                       for fk in col.foreign_keys):
                    refs.append((tbl.name, col.name))
        if conn.dialect.name == "sqlite":
            conn.execute(text("PRAGMA defer_foreign_keys=ON"))
        for name, col in refs:
            conn.execute(text(
                f"DELETE FROM {name} WHERE {col} IN ({id_list})"))
        conn.execute(text(
            f"DELETE FROM users WHERE id IN ({id_list})"))
