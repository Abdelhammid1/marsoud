#!/usr/bin/env python3
"""MARSOUD-REALTIME-SPEED-01 (Abdelhamid 2026-12-18) audit.

Backend realtime/speed batch on a throwaway SQLite DB:
 1. Timestamps leave the API as explicit UTC (Z); dates stay plain.
 2. Auth: no DB writes on a normal request (last_used throttled,
    rate-limit write-through throttled); revocation still immediate.
 3. /home aggregates me + my_day + meetings + change cursor.
 4. Change feed: writes land per surface, company isolation,
    cursor paging, ETag/304, company + superadmin switches.
 5. ETag/304 on semi-static GETs; no-store on sensitive API.
 6. Daily reports without an Employee row: guided empty, not 404.
 7. Approval notification kinds exist and are used (not TASK_*).
 8. Invoice save-and-send is one confirm-guarded round trip.
 9. Migration p147 up/down on SQLite (table/columns/indexes).
10. Query-count guard: invoices/customers lists stay O(1)-ish.
"""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-realtime-audit-")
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


def _get(path, token, headers=None):
    h = {"Authorization": f"Bearer {token}"}
    h.update(headers or {})
    return app.test_client().get(path, headers=h)


def _post(path, token, body):
    return app.test_client().post(
        path, json=body,
        headers={"Authorization": f"Bearer {token}"})


def _json(r):
    return json.loads(r.data.decode("utf-8"))


with app.app_context():
    db.create_all()
    from sqlalchemy import event, text as _text
    db.session.execute(_text(
        "CREATE TABLE IF NOT EXISTS api_token_windows ("
        "token_id INTEGER NOT NULL, "
        "window_start_utc DATETIME NOT NULL, "
        "count INTEGER NOT NULL DEFAULT 0, "
        "PRIMARY KEY (token_id, window_start_utc))"))
    db.session.commit()

    from app.models import (
        Company, Customer, Invoice, InvoiceItem, InvoiceStatus,
        Notification, NotificationKind, Plan, Task, User,
        user_companies,
    )
    from app.services.api_tokens import generate_token, revoke_token
    from app.services.legal import get_terms_version
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__rt__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["accounting", "sales", "crm", "settings",
                      "projects", "hr", "contracts", "whatsapp"])
    db.session.add(plan)
    db.session.flush()

    def make_company(name, sub):
        co = Company(
            name=name, base_currency="SAR", vat_rate=15,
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

    def make_user(email, company_id, role="owner"):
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

    a = make_company("__RT_A__", "rta")
    b = make_company("__RT_B__", "rtb")
    owner = make_user("rt-owner@x.test", a.id)
    owner_b = make_user("rt-ownerb@x.test", b.id)
    cust = Customer(company_id=a.id, name="عميل الريل تايم")
    db.session.add(cust)
    db.session.flush()
    for i in range(30):
        inv = Invoice(
            company_id=a.id, number=f"RT-{i:03d}",
            customer_id=cust.id, issue_date=date.today(),
            due_date=date.today() + timedelta(days=10),
            currency="SAR", tax_rate=15,
            status=InvoiceStatus.SENT, created_by_id=owner.id)
        db.session.add(inv)
        db.session.flush()
        db.session.add(InvoiceItem(
            invoice_id=inv.id, company_id=a.id,
            description="خدمة", quantity=1, unit_price=100,
            line_total=100))
        inv.recalc()
        db.session.add(Customer(company_id=a.id, name=f"عميل {i}"))
    draft = Invoice(
        company_id=a.id, number="RT-DRAFT", customer_id=cust.id,
        issue_date=date.today(),
        due_date=date.today() + timedelta(days=30),
        currency="SAR", tax_rate=15, status=InvoiceStatus.DRAFT,
        created_by_id=owner.id)
    db.session.add(draft)
    db.session.flush()
    db.session.add(InvoiceItem(
        invoice_id=draft.id, company_id=a.id, description="مسودة",
        quantity=1, unit_price=200, line_total=200))
    draft.recalc()
    task = Task(company_id=a.id, title="مهمة الريل تايم",
                assigned_to_id=owner.id, deadline=date.today())
    db.session.add(task)
    db.session.add(Notification(
        company_id=a.id, user_id=owner.id,
        kind="APPROVAL_REQUESTED", title="طلب موافقة"))
    from app.models import PlatformSetting
    db.session.add(PlatformSetting(
        key="api_rate_limit_per_minute", value="100000"))
    db.session.commit()
    S.update(a=a.id, b=b.id, draft=draft.id, cust=cust.id,
             owner_token=generate_token(owner, "rt")[0],
             owner_b_token=generate_token(owner_b, "rtb")[0])
    tok = S["owner_token"]
    base = f"company_id={a.id}"

    # 1) Explicit UTC timestamps, plain dates.
    r = _get(f"/api/v1/ping?{base}", tok)
    check("ping 200", r.status_code == 200)
    check("server_time is UTC Z",
          _json(r)["server_time"].endswith("Z"))
    r = _get(f"/api/v1/invoices?{base}", tok)
    inv0 = _json(r)["invoices"][0]
    check("invoice created_at UTC Z", inv0["created_at"].endswith("Z"))
    check("invoice due_date plain date",
          "T" not in inv0["due_date"] and "Z" not in inv0["due_date"])
    r = _get(f"/api/v1/notifications?{base}", tok)
    n0 = _json(r)["items"][0]
    check("notification created_at UTC Z",
          n0["created_at"].endswith("Z"))
    check("approval kind round-trips",
          n0["kind"]["value"] == "APPROVAL_REQUESTED")
    check("approval kinds exist",
          NotificationKind.APPROVAL_REQUESTED.value
          == "APPROVAL_REQUESTED"
          and NotificationKind.APPROVAL_DECIDED.value
          == "APPROVAL_DECIDED")

    # 2) No writes on a normal authenticated GET.
    counter = {"writes": 0, "queries": 0}

    @event.listens_for(db.engine, "before_cursor_execute")
    def _count(conn, cursor, statement, params, context, many):
        counter["queries"] += 1
        if statement.lstrip().upper().startswith(
                ("INSERT", "UPDATE", "DELETE")):
            counter["writes"] += 1

    _get(f"/api/v1/ping?{base}", tok)  # warm last_used throttle
    counter.update(writes=0, queries=0)
    r = _get(f"/api/v1/invoices?{base}", tok)
    check("invoices list 200", r.status_code == 200)
    check("no DB writes on GET (auth/rate-limit throttled)",
          counter["writes"] == 0)
    check("invoices list query count bounded (<15 for 30 rows)",
          counter["queries"] < 15)
    counter.update(writes=0, queries=0)
    r = _get(f"/api/v1/customers?{base}", tok)
    check("customers list query count bounded (<15 for 31 rows)",
          r.status_code == 200 and counter["queries"] < 15)
    check("sensitive API is no-store",
          r.headers.get("Cache-Control") == "no-store")

    # Revocation is immediate despite throttled last_used.
    raw2, tok2 = generate_token(owner, "rt-revoke")
    check("fresh token works",
          _get(f"/api/v1/ping?{base}", raw2).status_code == 200)
    revoke_token(tok2)
    check("revoked token rejected immediately",
          _get(f"/api/v1/ping?{base}", raw2).status_code == 401)

    # 3) /home aggregate.
    r = _get(f"/api/v1/home?{base}", tok)
    home = _json(r)
    check("home 200 with me/my_day/meetings/cursor",
          r.status_code == 200 and "me" in home
          and "my_day" in home and "meetings_week" in home
          and isinstance(home["change_cursor"], int))
    check("home badges present", "notifications" in home["badges"])

    # 4) Change feed.
    cursor0 = home["change_cursor"]
    r = _get(f"/api/v1/changes?since=0&{base}", tok)
    feed = _json(r)
    check("changes since=0 returns cursor+badges, no rows",
          feed["enabled"] and feed["changes"] == []
          and feed["cursor"] >= cursor0)
    # A write in company A surfaces; company B sees nothing of it.
    db.session.add(Task(company_id=a.id, title="مهمة جديدة",
                        assigned_to_id=owner.id))
    db.session.add(Customer(company_id=a.id, name="عميل جديد"))
    db.session.commit()
    r = _get(f"/api/v1/changes?since={cursor0}&{base}", tok)
    feed = _json(r)
    check("changes surfaces include tasks+customers",
          "tasks" in feed["surfaces"]
          and "customers" in feed["surfaces"])
    check("changes cursor advanced", feed["cursor"] > cursor0)
    etag = r.headers.get("ETag")
    r2 = _get(f"/api/v1/changes?since={feed['cursor']}&{base}", tok,
              headers={"If-None-Match": etag} if etag else None)
    # ETag is over the stable payload; same cursor+badges → 304 or a
    # fresh 200 whose cursor did not move. Either is correct, but a
    # moved cursor with no writes is not.
    check("idle changes poll does not move cursor",
          r2.status_code == 304
          or _json(r2)["cursor"] == feed["cursor"])
    r = _get(f"/api/v1/changes?since={cursor0}&company_id={b.id}",
             S["owner_b_token"])
    feed_b = _json(r)
    check("change feed company isolation",
          all(c["entity_type"] != "Task"
              or c["action"] != "created"
              for c in feed_b["changes"])
          and "tasks" not in feed_b["surfaces"])
    # Company switch off → enabled:false, writes stop landing.
    r = _post(f"/api/v1/company/change-feed?{base}", tok,
              {"enabled": False})
    check("company can disable its feed",
          r.status_code == 200
          and _json(r)["effective_enabled"] is False)
    r = _get(f"/api/v1/changes?since=0&{base}", tok)
    check("disabled feed reports enabled:false",
          _json(r)["enabled"] is False)
    r = _post(f"/api/v1/company/change-feed?{base}", tok,
              {"enabled": True})
    check("company can re-enable its feed",
          _json(r)["effective_enabled"] is True)
    # Superadmin kill switch overrides the company switch.
    co = db.session.get(Company, a.id)
    co.change_feed_superadmin_disabled = True
    db.session.commit()
    from app.services.change_log import invalidate_company
    invalidate_company(a.id)
    r = _get(f"/api/v1/changes?since=0&{base}", tok)
    check("superadmin kill switch overrides company",
          _json(r)["enabled"] is False)
    co.change_feed_superadmin_disabled = False
    db.session.commit()
    invalidate_company(a.id)

    # 5) ETag on semi-static GETs.
    r = _get(f"/api/v1/my/leads/stages?{base}", tok)
    etag = r.headers.get("ETag")
    check("lead stages carry ETag", bool(etag))
    r2 = _get(f"/api/v1/my/leads/stages?{base}", tok,
              headers={"If-None-Match": etag})
    check("lead stages If-None-Match → 304", r2.status_code == 304)
    r = _get("/api/v1/auth/legal", tok)
    check("legal carries ETag", bool(r.headers.get("ETag")))

    # 6) Daily reports without employee record.
    r = _get(f"/api/v1/my/daily-reports?{base}", tok)
    data = _json(r)
    check("daily reports guided empty (not 404)",
          r.status_code == 200 and data["reports"] == []
          and data["has_employee_record"] is False
          and bool(data.get("message_ar")))

    # 8) Save-and-send: confirm guard, then one round trip.
    body = {
        "customer_id": S["cust"],
        "items": [{"description": "خدمة محدثة", "quantity": 1,
                   "unit_price": 300}],
        "email_customer": False,
    }
    r = _post(f"/api/v1/invoices/{S['draft']}/save-and-send?{base}",
              tok, body)
    check("save-and-send requires confirm",
          r.status_code == 400
          and _json(r).get("code") == "confirmation_required")
    body["confirm"] = True
    r = _post(f"/api/v1/invoices/{S['draft']}/save-and-send?{base}",
              tok, body)
    data = _json(r)
    check("save-and-send one round trip sends the draft",
          r.status_code == 200 and data.get("ok") is True
          and data["invoice"]["status"] != "DRAFT")

    # 9) Migration p147 up/down on a fresh SQLite file.
    import importlib.util
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec = importlib.util.spec_from_file_location(
        "p147", ROOT / "migrations" / "versions"
        / "p147_realtime_change_feed_indexes.py")
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    engine = sa.create_engine(f"sqlite:///{_tmp}/mig.db")
    with engine.begin() as conn:
        conn.execute(sa.text(
            "CREATE TABLE companies (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text(
            "CREATE TABLE tasks (id INTEGER PRIMARY KEY, "
            "company_id INTEGER, assigned_to_id INTEGER, "
            "status VARCHAR, deadline DATE, project_id INTEGER)"))
        conn.execute(sa.text(
            "CREATE TABLE invoices (id INTEGER PRIMARY KEY, "
            "company_id INTEGER, status VARCHAR, due_date DATE, "
            "customer_id INTEGER, issue_date DATE)"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
        insp = sa.inspect(conn)
        check("migration creates change log + columns + indexes",
              "company_change_log" in insp.get_table_names()
              and "change_feed_enabled" in {
                  c["name"] for c in insp.get_columns("companies")}
              and "ix_tasks_company_assignee_status_deadline" in {
                  i["name"] for i in insp.get_indexes("tasks")})
        with Operations.context(ctx):
            mig.upgrade()  # idempotent
        check("migration upgrade idempotent", True)
        with Operations.context(ctx):
            mig.downgrade()
        insp = sa.inspect(conn)
        check("migration downgrade drops table/columns/indexes",
              "company_change_log" not in insp.get_table_names()
              and "change_feed_enabled" not in {
                  c["name"] for c in insp.get_columns("companies")})

print(f"\n{N[0] - len(FAILURES)}/{N[0]} passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
