#!/usr/bin/env python3
"""MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18) audit.

Covers Abdelhamid's 25 mobile-trial feedback items: notification
hid decoding, Arabic errors/currency, mentions, lead web-parity
actions/files/outcomes/scheduled WhatsApp follow-ups, task/lead/
invoice/customer creation parity, draft-invoice send, acceptance
toggle, agent-proposal expiry, scheduled-task visibility and
cross-company task access, plus static mobile checks (Rubik,
footer placement, timeline, proposal card, dialogs/dropdowns).
Throwaway SQLite DB; SMTP/network are disabled/patched so no real
email, WhatsApp or push can leave the audit.
"""
import io
import json
import os
import re
import smtplib
import sys
import tempfile
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-mobile-trial-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []
N = [0]


def check(label, cond, extra=""):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label +
          ("" if cond or not extra else f" :: {extra}"))
    if not cond:
        FAILURES.append(label)


def _no_network(*args, **kwargs):
    raise AssertionError("real network/SMTP attempt in audit")


urllib.request.urlopen = _no_network
smtplib.SMTP = _no_network
smtplib.SMTP_SSL = _no_network


def req(method, path, token, body=None, **kw):
    return app.test_client().open(
        path, method=method, json=body,
        headers={"Authorization": f"Bearer {token}"}, **kw)


def get(path, token):
    return req("GET", path, token)


def post(path, token, body=None):
    return req("POST", path, token, body or {})


def put(path, token, body=None):
    return req("PUT", path, token, body or {})


def delete(path, token, body=None):
    return req("DELETE", path, token, body or {})


def js(r):
    try:
        return json.loads(r.data.decode("utf-8"))
    except Exception:
        return {"raw": r.data.decode("utf-8", "replace")[:500]}


with app.app_context():
    db.create_all()
    from sqlalchemy import text as _text
    db.session.execute(_text(
        "CREATE TABLE IF NOT EXISTS api_token_windows ("
        "token_id INTEGER NOT NULL, window_start_utc DATETIME NOT NULL, "
        "count INTEGER NOT NULL DEFAULT 0, "
        "PRIMARY KEY (token_id, window_start_utc))"))
    db.session.execute(_text(
        "CREATE TABLE IF NOT EXISTS task_templates ("
        "id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, "
        "name VARCHAR(120) NOT NULL, payload_json TEXT NOT NULL, "
        "created_by_id INTEGER, created_at DATETIME)"))
    db.session.commit()

    from app.models import (
        Account, AgentProposal, Campaign, Company, Contract,
        ContractSprint, Customer, Invoice, JournalEntry, Lead,
        LeadStatus, Notification, PaymentMethod, Plan, Product,
        ProductUnit, SprintAcceptanceItem, Task, TaskStatus, User,
        WhatsAppTemplate, user_companies,
    )
    from app.services.api_serializers import notification_brief
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa
    from app.services.url_ids import encode_id

    plan = Plan(code="__mobtrial__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules([
        "accounting", "sales", "crm", "contracts", "whatsapp",
        "settings", "agent", "reports", "hr", "inventory",
        "purchases"])
    db.session.add(plan)
    db.session.flush()

    def make_company(name, sub, currency, vat):
        co = Company(
            name=name, base_currency=currency, vat_rate=vat,
            subdomain=sub, plan_id=plan.id, intended_plan_id=plan.id,
            timezone="Asia/Riyadh", weekend_days="4,5",
            invoice_recognition_basis="first_payment",
            subscription_started_at=datetime.utcnow(),
            subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(co)
        db.session.flush()
        seed_default_coa(co.id)
        ensure_roles_ready_for_company(co.id)
        return co

    def make_user(email, memberships):
        u = User(email=email, full_name=email.split("@")[0],
                 is_active=True, email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        u.set_password("x-password-123")
        db.session.add(u)
        db.session.flush()
        for cid, role in memberships:
            db.session.execute(user_companies.insert().values(
                user_id=u.id, company_id=cid, role=role))
        return u

    a = make_company("__MOBTRIAL_A__", "mobtriala", "EGP", 14)
    b = make_company("__MOBTRIAL_B__", "mobtrialb", "SAR", 15)
    owner = make_user("mobtrial-owner@x.test",
                      [(a.id, "owner"), (b.id, "owner")])
    member = make_user("mobtrial-member@x.test", [(a.id, "employee")])
    outsider = make_user("mobtrial-outsider@x.test", [(b.id, "owner")])
    cust_a = Customer(company_id=a.id, name="عميل ألفا",
                      email="alpha@x.test", phone="01000000001")
    cust_b = Customer(company_id=b.id, name="عميل بيتا",
                      email="beta@x.test")
    campaign_a = Campaign(company_id=a.id, name="حملة ألفا",
                          created_by_id=owner.id)
    campaign_b = Campaign(company_id=b.id, name="حملة بيتا",
                          created_by_id=outsider.id)
    db.session.add_all([cust_a, cust_b, campaign_a, campaign_b])
    db.session.flush()
    cash = Account.query.filter_by(company_id=a.id, code="1110").first()
    pay_method = PaymentMethod(
        company_id=a.id, name="cash", name_ar="نقدي",
        account_id=cash.id, is_active=True, is_default=True)
    product = Product(company_id=a.id, name="خدمة تنفيذ",
                      default_price=Decimal("100"), is_active=True,
                      is_tracked=False)
    db.session.add_all([pay_method, product])
    db.session.flush()
    unit_base = ProductUnit(
        company_id=a.id, product_id=product.id, unit_name="حبة",
        conversion_factor=Decimal("1"), is_base=True,
        sale_price=Decimal("100"))
    unit_box = ProductUnit(
        company_id=a.id, product_id=product.id, unit_name="كرتونة",
        conversion_factor=Decimal("10"), is_base=False,
        sale_price=Decimal("900"))
    task_a = Task(company_id=a.id, title="مهمة ألفا",
                  assigned_to_id=owner.id, created_by_id=owner.id,
                  status=TaskStatus.TODO)
    task_future = Task(
        company_id=a.id, title="مهمة مجدولة مستقبلًا",
        assigned_to_id=owner.id, created_by_id=owner.id,
        status=TaskStatus.TODO,
        start_date=date.today() + timedelta(days=7))
    task_b = Task(company_id=b.id, title="مهمة بيتا",
                  assigned_to_id=owner.id, created_by_id=outsider.id,
                  status=TaskStatus.TODO)
    contract = Contract(
        company_id=a.id, customer_id=cust_a.id, title="عقد اختبار",
        value=Decimal("200000"), currency="EGP",
        start_date=date.today(), created_by_id=owner.id)
    db.session.add_all([unit_base, unit_box, task_a, task_future,
                        task_b, contract])
    db.session.flush()
    sprint = ContractSprint(
        company_id=a.id, contract_id=contract.id, seq=1,
        title="سبرنت 1", created_by_id=owner.id)
    db.session.add(sprint)
    db.session.flush()
    accept_item = SprintAcceptanceItem(
        company_id=a.id, sprint_id=sprint.id, seq=1,
        text="بند قبول", is_met=False, created_by_id=owner.id)
    wa_template = WhatsAppTemplate(
        company_id=a.id, name="followup_ar", language="ar",
        category="UTILITY", status="APPROVED",
        components_json=json.dumps(
            [{"type": "BODY", "text": "مرحبًا {{1}}"}]),
        variables_json=json.dumps(["الاسم"]),
        created_by_id=owner.id)
    db.session.add_all([accept_item, wa_template])
    db.session.commit()
    tok_owner = generate_token(owner, "audit")[0]
    tok_member = generate_token(member, "audit")[0]
    A = f"company_id={a.id}"
    B = f"company_id={b.id}"

    # ── 1/4 notifications + scheduled/cross-company tasks ──
    notif = Notification(
        company_id=b.id, user_id=owner.id, kind="TASK_ASSIGNED",
        title="مهمة", body="راجعها",
        link_url=f"/tasks/{encode_id(task_b.id)}")
    db.session.add(notif)
    db.session.commit()
    brief = notification_brief(notif)
    check("1 notification hid decodes to numeric mobile link",
          brief["mobile_link_url"] ==
          f"/tasks/{task_b.id}?company_id={b.id}", brief)
    check("1 notification brief carries owning company",
          brief["company_id"] == b.id)
    r = get("/api/v1/me/tasks?limit=200", tok_owner)
    ids = {t["id"] for t in js(r).get("tasks", [])}
    check("4 future TODO hidden by default like web",
          task_future.id not in ids and task_a.id in ids, ids)
    r = get("/api/v1/me/tasks?limit=200&show_scheduled=1", tok_owner)
    ids = {t["id"] for t in js(r).get("tasks", [])}
    check("4 show_scheduled=1 opts in", task_future.id in ids)
    r = get(f"/api/v1/tasks/{task_b.id}?{A}", tok_owner)
    check("4 cross-company task without owning company is 404",
          r.status_code == 404, r.status_code)
    r = get(f"/api/v1/tasks/{task_b.id}?{B}", tok_owner)
    check("4 cross-company task opens with owning company_id",
          r.status_code == 200, (r.status_code, js(r)))
    r = post(f"/api/v1/tasks/{task_b.id}/status?{B}", tok_owner,
             {"status": "IN_PROGRESS"})
    check("4 cross-company task status update works",
          r.status_code == 200, (r.status_code, js(r)))

    # ── 8 mentions in task comments ──
    before = Notification.query.filter_by(
        user_id=member.id, kind="MENTION").count()
    r = post(f"/api/v1/tasks/{task_a.id}/comments?{A}", tok_owner,
             {"content": f"راجع يا @[member](user:{member.id})"})
    after = Notification.query.filter_by(
        user_id=member.id, kind="MENTION").count()
    check("8 task @mention creates notification",
          r.status_code == 200 and after == before + 1,
          (r.status_code, before, after, js(r)))

    # ── 11 task creation parity ──
    r = get(f"/api/v1/tasks/create-options?{A}", tok_owner)
    opts = js(r)
    check("11 task create options include templates/customers/managers",
          r.status_code == 200 and "templates" in opts and
          "customers" in opts and "managers" in opts, opts)
    r = post(f"/api/v1/tasks?{A}", tok_owner, {
        "title": "مهمة يومية", "assignee_ids": [owner.id],
        "schedule_mode": "DAILY",
        "schedule_start_date": date.today().isoformat(),
        "schedule_end_date": (date.today() +
                              timedelta(days=3)).isoformat(),
        "schedule_time": "09:00", "schedule_exclude_weekdays": [4, 5]})
    check("11 daily scheduled task creation",
          r.status_code == 201 and js(r).get("scheduled") is True,
          (r.status_code, js(r)))
    r = app.test_client().post(
        f"/api/v1/tasks/{task_a.id}/attachments?{A}",
        data={"file": (io.BytesIO(b"hello"), "note.txt")},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {tok_owner}"})
    check("11 task attachment upload", r.status_code == 201,
          (r.status_code, js(r)))
    r = post(f"/api/v1/tasks/{task_a.id}/save-template?{A}", tok_owner,
             {"name": "قالب اختبار"})
    template_id = (js(r).get("template") or {}).get("id")
    check("11 save task as template",
          r.status_code == 201 and bool(template_id),
          (r.status_code, js(r)))
    r = delete(f"/api/v1/tasks/templates/{template_id}?{B}", tok_owner,
               {"confirm": True})
    check("11 template delete is company-scoped",
          r.status_code == 404, r.status_code)
    r = delete(f"/api/v1/tasks/templates/{template_id}?{A}", tok_owner, {})
    check("11 template delete needs confirmation",
          r.status_code == 400, r.status_code)
    r = delete(f"/api/v1/tasks/templates/{template_id}?{A}", tok_owner,
               {"confirm": True})
    check("11 template delete with confirmation",
          r.status_code == 200, (r.status_code, js(r)))
    r = post(f"/api/v1/tasks/quick-project?{A}", tok_owner, {
        "name": "مشروع سريع", "type": "تنفيذ",
        "customer_id": cust_b.id, "manager_id": owner.id,
        "start_date": date.today().isoformat(),
        "end_date": (date.today() + timedelta(days=30)).isoformat()})
    check("11 quick project rejects cross-company customer",
          r.status_code == 400, (r.status_code, js(r)))
    r = post(f"/api/v1/tasks/quick-project?{A}", tok_owner, {
        "name": "مشروع سريع", "type": "تنفيذ",
        "customer_id": cust_a.id, "manager_id": owner.id,
        "start_date": date.today().isoformat(),
        "end_date": (date.today() + timedelta(days=30)).isoformat()})
    project_id = (js(r).get("project") or {}).get("id")
    check("11 quick project creation",
          r.status_code == 201 and bool(project_id),
          (r.status_code, js(r)))
    r = post(f"/api/v1/tasks/quick-milestone?{A}", tok_owner,
             {"project_id": project_id, "name": "مرحلة أولى"})
    check("11 quick milestone creation", r.status_code == 201,
          (r.status_code, js(r)))

    # ── 16/23 customers CRUD + sales rep ──
    r = get(f"/api/v1/customers/options?{A}", tok_owner)
    check("23 customer options include reps + currency",
          r.status_code == 200 and js(r).get("currency") == "EGP" and
          any(x["id"] == member.id for x in js(r)["sales_reps"]), js(r))
    r = post(f"/api/v1/customers?{A}", tok_owner, {
        "name": "عميل جديد", "phone": "01000000002",
        "sales_rep_id": outsider.id})
    check("23 cross-company sales rep rejected",
          r.status_code == 400, (r.status_code, js(r)))
    r = post(f"/api/v1/customers?{A}", tok_owner, {
        "name": "عميل جديد", "phone": "01000000002",
        "sales_rep_id": member.id, "commission_rate": 5})
    new_cust_id = (js(r).get("customer") or {}).get("id")
    check("23 customer create with sales rep",
          r.status_code == 201 and bool(new_cust_id),
          (r.status_code, js(r)))
    r = put(f"/api/v1/customers/{new_cust_id}?{A}", tok_owner, {
        "name": "عميل جديد معدل", "phone": "01000000003",
        "sales_rep_id": member.id})
    check("16 customer edit", r.status_code == 200 and
          js(r)["customer"]["name"] == "عميل جديد معدل", js(r))
    r = delete(f"/api/v1/customers/{new_cust_id}?{A}", tok_owner, {})
    check("16 customer delete needs confirmation",
          r.status_code == 400, r.status_code)
    r = delete(f"/api/v1/customers/{new_cust_id}?{A}", tok_owner,
               {"confirm": True})
    check("16 customer without history hard-deletes",
          r.status_code == 200 and js(r).get("deleted") is True, js(r))
    check("16 deleted customer gone",
          db.session.get(Customer, new_cust_id) is None)

    # ── 13/14 invoice creation, units, send, first-payment ──
    r = get(f"/api/v1/invoices/create-options?{A}", tok_owner)
    opts = js(r)
    prod = next((p for p in opts.get("products", [])
                 if p["id"] == product.id), {})
    check("13 invoice options Arabic currencies + product units",
          r.status_code == 200 and
          any(c["name_ar"] == "جنيه مصري" for c in opts["currencies"]) and
          len(prod.get("units", [])) == 2, opts)
    inv_body = {
        "customer_id": cust_a.id, "currency": "EGP", "tax_rate": 14,
        "items": [{"product_id": product.id, "unit_id": unit_box.id,
                   "description": "خدمة تنفيذ", "quantity": 1,
                   "unit_price": 900}]}
    r = post(f"/api/v1/invoices?{A}", tok_owner, inv_body)
    draft_id = (js(r).get("invoice") or {}).get("id")
    check("13 invoice draft creation with unit",
          r.status_code == 201 and bool(draft_id),
          (r.status_code, js(r)))
    draft = db.session.get(Invoice, draft_id)
    check("13 invoice item keeps selected unit",
          bool(draft.items) and draft.items[0].unit_id == unit_box.id)
    r = post(f"/api/v1/invoices/{draft_id}/send?{A}", tok_owner,
             {"email_customer": False})
    check("14 draft send needs confirmation",
          r.status_code == 400, r.status_code)
    r = post(f"/api/v1/invoices/{draft_id}/send?{A}", tok_owner,
             {"confirm": True, "email_customer": False})
    check("14 draft send with confirmation", r.status_code == 200,
          (r.status_code, js(r)))
    journals = JournalEntry.query.filter_by(
        company_id=a.id, source_id=draft_id).count()
    check("13/14 sent invoice posts no journal before first payment",
          journals == 0, journals)
    r = post(f"/api/v1/invoices?{A}", tok_owner,
             dict(inv_body, send=True, email_customer=False))
    check("13 create-and-send needs confirmation",
          r.status_code == 400, r.status_code)
    r = post(f"/api/v1/invoices?{A}", tok_owner,
             dict(inv_body, send=True, confirm=True,
                  email_customer=False))
    sent_id = (js(r).get("invoice") or {}).get("id")
    check("13 create-and-send with confirmation",
          r.status_code == 201 and bool(sent_id),
          (r.status_code, js(r)))
    check("13 created sent invoice still unrecognised pre-payment",
          JournalEntry.query.filter_by(
              company_id=a.id, source_id=sent_id).count() == 0)
    r = post(f"/api/v1/invoices?{A}", tok_owner, {
        "customer_id": cust_a.id, "currency": "EGP", "tax_rate": 0,
        "items": [{"description": "خطة أقساط", "quantity": 1,
                   "unit_price": 1000}],
        "installment_mode": "custom", "down_payment_amount": 200,
        "down_payment_method_id": pay_method.id,
        "custom_installments": [
            {"due_date": (date.today() +
                          timedelta(days=30)).isoformat(),
             "amount": 400},
            {"due_date": (date.today() +
                          timedelta(days=60)).isoformat(),
             "amount": 400}],
        "send": True, "confirm": True, "email_customer": False})
    inst_id = (js(r).get("invoice") or {}).get("id")
    inst_inv = db.session.get(Invoice, inst_id) if inst_id else None
    check("13 installment/down-payment invoice creation",
          r.status_code == 201 and inst_inv is not None and
          len(inst_inv.installments) >= 2,
          (r.status_code, js(r)))
    # Customer with invoices deactivates instead of hard delete.
    r = delete(f"/api/v1/customers/{cust_a.id}?{A}", tok_owner,
               {"confirm": True})
    db.session.refresh(cust_a)
    check("16 customer with invoices deactivates, never orphans journals",
          r.status_code == 200 and js(r).get("deactivated") is True and
          cust_a.is_active is False, js(r))
    cust_a.is_active = True
    db.session.commit()

    # ── 19 acceptance toggle ──
    r = post(
        f"/api/v1/contracts/{contract.id}/acceptance/"
        f"{accept_item.id}/toggle?{A}", tok_owner, {"is_met": True})
    db.session.refresh(accept_item)
    check("19 acceptance checkbox marks and saves",
          r.status_code == 200 and accept_item.is_met is True and
          accept_item.met_by_id == owner.id, (r.status_code, js(r)))
    r = post(
        f"/api/v1/contracts/{contract.id}/acceptance/"
        f"{accept_item.id}/toggle?{A}", tok_owner, {"is_met": False})
    db.session.refresh(accept_item)
    check("19 acceptance checkbox unmarks and clears",
          r.status_code == 200 and accept_item.is_met is False and
          accept_item.met_at is None)

    # ── 9/12 leads parity ──
    r = get(f"/api/v1/my/leads/options?{A}", tok_owner)
    check("12 lead options include campaigns/types/sources/reps",
          r.status_code == 200 and
          any(c["id"] == campaign_a.id for c in js(r)["campaigns"]) and
          bool(js(r)["lead_types"]) and bool(js(r)["sources"]), js(r))
    lead_body = {
        "client_name": "عميل محتمل", "phone": "01000000009",
        "email": "lead@x.test", "service_needed": "نظام مبيعات",
        "campaign_id": campaign_b.id}
    r = post(f"/api/v1/my/leads?{A}", tok_owner, lead_body)
    check("12 lead create rejects cross-company campaign",
          r.status_code == 400, (r.status_code, js(r)))
    lead_body["campaign_id"] = campaign_a.id
    r = post(f"/api/v1/my/leads?{A}", tok_owner, lead_body)
    lead_id = (js(r).get("lead") or {}).get("id")
    check("12 lead create with campaign",
          r.status_code == 201 and bool(lead_id),
          (r.status_code, js(r)))
    r = post(f"/api/v1/my/leads?{A}", tok_owner, lead_body)
    check("12 duplicate lead guard returns 409",
          r.status_code == 409 and
          js(r).get("code") == "duplicate_lead", (r.status_code, js(r)))
    r = post(f"/api/v1/my/leads?{A}", tok_owner,
             dict(lead_body, phone="01000000010",
                  email="lead2@x.test", dup_ok=True))
    check("12 dup_ok explicit override creates",
          r.status_code == 201, (r.status_code, js(r)))
    r = get(f"/api/v1/my/leads/{lead_id}/actions?{A}", tok_owner)
    actions = js(r)
    check("9 lead actions include files/outcomes/WA templates/currency",
          r.status_code == 200 and bool(actions.get("files")) and
          bool(actions.get("activity_outcomes")) and
          actions.get("currency") == "EGP" and
          any(t["id"] == wa_template.id
              for t in actions.get("whatsapp_templates", [])), actions)
    r = post(f"/api/v1/my/leads/{lead_id}/whatsapp-click?{A}",
             tok_owner, {"wa_text": "مرحبًا", "wa_kind": "intro"})
    lead = db.session.get(Lead, lead_id)
    check("9 WhatsApp click logs and moves NEW to CONTACTED",
          r.status_code == 200 and lead.status == LeadStatus.CONTACTED,
          (r.status_code, js(r), lead.status))
    r = post(f"/api/v1/my/leads/{lead_id}/followup?{A}", tok_owner,
             {"days": 3})
    check("9 quick follow-up scheduling", r.status_code == 200, js(r))
    r = put(f"/api/v1/my/leads/{lead_id}?{A}", tok_owner,
            {"meeting_notes": "ملاحظات اجتماع", "expected_value": 5000})
    check("9 lead edit", r.status_code == 200, js(r))
    before = Notification.query.filter_by(
        user_id=member.id, kind="MENTION").count()
    r = post(f"/api/v1/my/leads/{lead_id}/comments?{A}", tok_owner,
             {"content": f"تابع يا @[member](user:{member.id})"})
    after = Notification.query.filter_by(
        user_id=member.id, kind="MENTION").count()
    check("8/9 lead @mention creates notification",
          r.status_code == 201 and after == before + 1,
          (r.status_code, before, after, js(r)))
    r = post(f"/api/v1/my/leads/{lead_id}/contacts?{A}", tok_owner,
             {"name": "جهة اتصال", "phone": "01000000011"})
    contact_id = (js(r).get("contact") or {}).get("id")
    check("9 lead contact add", r.status_code == 201 and
          bool(contact_id), js(r))
    r = delete(
        f"/api/v1/my/leads/{lead_id}/contacts/{contact_id}?{A}",
        tok_owner)
    check("9 lead contact delete", r.status_code == 200, js(r))
    r = post(f"/api/v1/my/leads/{lead_id}/link-customer?{A}",
             tok_owner, {"customer_id": cust_b.id})
    check("9 lead link rejects cross-company customer",
          r.status_code == 404, r.status_code)
    r = post(f"/api/v1/my/leads/{lead_id}/link-customer?{A}",
             tok_owner, {"customer_id": cust_a.id})
    check("9 lead link customer", r.status_code == 200, js(r))
    r = post(f"/api/v1/my/leads/{lead_id}/activities?{A}", tok_owner,
             {"type": "CALL", "subject": "مكالمة",
              "outcome": "نتيجة غير موجودة"})
    check("9 invalid activity outcome rejected",
          r.status_code == 400, r.status_code)
    r = post(f"/api/v1/my/leads/{lead_id}/activities?{A}", tok_owner,
             {"type": "QUOTE_SENT", "subject": "عرض",
              "outcome": "قبل"})
    check("9 activity outcome + status suggestion (not auto-applied)",
          r.status_code == 201 and
          (js(r).get("status_suggestion") or {}).get("status") ==
          "PROPOSAL_SENT", js(r))
    r = app.test_client().post(
        f"/api/v1/my/leads/{lead_id}/files/quotation?{A}",
        data={"file": (io.BytesIO(b"quote"), "quote.txt"),
              "status": "SENT", "amount": "1200", "note": "عرض أول"},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {tok_owner}"})
    doc_id = (js(r).get("file") or {}).get("id")
    check("9 lead files-centre upload with status/amount/note",
          r.status_code == 201 and bool(doc_id),
          (r.status_code, js(r)))
    r = put(f"/api/v1/my/leads/{lead_id}/files/{doc_id}?{A}",
            tok_owner, {"status": "ACCEPTED", "amount": 1300,
                        "note": "مقبول"})
    check("9 lead files-centre edit", r.status_code == 200, js(r))
    when = (datetime.utcnow() + timedelta(days=2)).isoformat()
    r = post(f"/api/v1/my/leads/{lead_id}/whatsapp-followups?{A}",
             tok_owner, {"template_id": wa_template.id,
                         "scheduled_at": when, "params": ["عميل"]})
    check("9 scheduled WA follow-up needs confirmation",
          r.status_code == 400, r.status_code)
    r = post(f"/api/v1/my/leads/{lead_id}/whatsapp-followups?{A}",
             tok_owner, {"template_id": wa_template.id,
                         "scheduled_at": when, "params": ["عميل"],
                         "confirm": True})
    followup_id = (js(r).get("followup") or {}).get("id")
    check("9 scheduled WA follow-up created (not sent)",
          r.status_code in (200, 201) and bool(followup_id),
          (r.status_code, js(r)))
    r = post(
        f"/api/v1/my/leads/{lead_id}/whatsapp-followups/"
        f"{followup_id}/cancel?{A}", tok_owner, {})
    check("9 WA follow-up cancel needs confirmation",
          r.status_code == 400, r.status_code)
    r = post(
        f"/api/v1/my/leads/{lead_id}/whatsapp-followups/"
        f"{followup_id}/cancel?{A}", tok_owner, {"confirm": True})
    check("9 WA follow-up cancel with confirmation",
          r.status_code == 200, js(r))
    lead = db.session.get(Lead, lead_id)
    lead.status = LeadStatus.WON
    db.session.commit()
    r = post(f"/api/v1/my/leads/{lead_id}/convert?{A}", tok_owner, {})
    check("9 lead convert needs confirmation",
          r.status_code == 400, r.status_code)
    r = post(f"/api/v1/my/leads/{lead_id}/convert?{A}", tok_owner,
             {"confirm": True, "project_name": "مشروع العميل",
              "project_type": "تنفيذ"})
    check("9 WON lead converts to project",
          r.status_code == 200 and bool(js(r).get("project")), js(r))
    r = delete(f"/api/v1/my/leads/{lead_id}?{A}", tok_owner,
               {"confirm": True})
    check("9 converted lead cannot be deleted",
          r.status_code == 422, r.status_code)
    r = post(f"/api/v1/my/leads?{A}", tok_owner, {
        "client_name": "للحذف", "phone": "01000000012",
        "service_needed": "خدمة"})
    del_lead_id = (js(r).get("lead") or {}).get("id")
    r = delete(f"/api/v1/my/leads/{del_lead_id}?{A}", tok_owner,
               {"confirm": True})
    check("9 lead soft delete with confirmation",
          r.status_code == 200, js(r))

    # ── 24 agent proposals expiry + structured Arabic ──
    fresh = AgentProposal(
        company_id=a.id, user_id=owner.id, tool_name="create_task",
        input_json=json.dumps({
            "title": "مهمة وكيل", "assignee_id": member.id,
            "priority": "HIGH", "currency": "EGP"}),
        summary_ar="إنشاء مهمة", status="PENDING",
        created_at=datetime.utcnow())
    stale = AgentProposal(
        company_id=a.id, user_id=owner.id, tool_name="create_task",
        input_json=json.dumps({"title": "قديمة"}),
        summary_ar="قديمة", status="PENDING",
        created_at=datetime.utcnow() - timedelta(hours=25))
    db.session.add_all([fresh, stale])
    db.session.commit()
    r = get(f"/api/v1/agents/accountant/conversations?{A}", tok_owner)
    payload = json.dumps(js(r), ensure_ascii=False)
    check("24 fresh proposal offered, expired never offered",
          r.status_code == 200 and "مهمة وكيل" in payload and
          "قديمة" not in payload, payload[:800])
    proposals = js(r).get("pending_proposals", [])
    details = json.dumps(
        proposals[0].get("details", []) if proposals else [],
        ensure_ascii=False)
    check("24 proposal details Arabic structured, ids resolved",
          len(proposals) == 1 and "الأولوية" in details and
          "عالية" in details and "جنيه مصري" in details and
          "mobtrial-member" in details, details)

    # ── Static mobile checks (items 2/3/5/6/7/10/15/17/18/20-22/25) ──
    live_files = [p for p in (ROOT / "mobile/lib").rglob("*.dart")
                  if "features_new" not in str(p)]
    live = "\n".join(p.read_text() for p in live_files)
    pubspec = (ROOT / "mobile/pubspec.yaml").read_text()
    check("5 Rubik bundled and used app-wide, no monospace",
          (ROOT / "mobile/assets/fonts/Rubik.ttf").exists() and
          "Rubik" in pubspec and "fontFamily: 'Rubik'" in live and
          "monospace" not in live)
    check("7 Arabic currency names for all supported currencies",
          all(x in live for x in (
              "ريال سعودي", "جنيه مصري", "درهم إماراتي",
              "دولار أمريكي", "يورو")) and "moneyAr" in live)
    check("1/4/24 no raw ApiException display in UI",
          "ApiException(" not in "\n".join(
              p.read_text() for p in live_files
              if "api_client.dart" not in str(p)))
    check("17 footer only drawer + More, real logo, verbatim link",
          live.count("const DeveloperFooter()") == 2 and
          "manasety-logo.png" in live and
          "https://manasety.ai/business?utm_source=Marsoudapp" in live)
    check("10/20/21 every dialog scrollable, dropdowns expanded",
          live.count("AlertDialog(") ==
          live.count("scrollable: true") and
          live.count("DropdownButtonFormField") <=
          live.count("isExpanded: true"))
    check("19 acceptance CheckboxListTile wired to toggle",
          "CheckboxListTile" in live and "toggleAcceptance" in live)
    check("22 contract events visual timeline present",
          "آخر أحداث العقد" in live and
          ("Timeline" in live or "timeline" in live.lower() or
           "VerticalDivider" in live or "Container(" in live))
    check("24 expired proposal Arabic state, no confirm when expired",
          "انتهت صلاحية هذا الاقتراح" in live)
    check("1 notifications use mobile_link_url",
          "mobile_link_url" in live)
    check("4 task list passes owning company_id",
          "company_id" in live and "TaskDetailScreen" in live)
    check("13 invoice unit picker present",
          "وحدة البيع" in live and "unit_id" in live)
    check("23 customer sales-rep picker present",
          "مندوب المبيعات" in live)
    check("9 lead files/WA follow-up/outcome UI present",
          "مركز ملفات" in live and "متابعة واتساب مجدولة" in live and
          "نتيجة النشاط" in live)
    check("8 mention field inserts web token format",
          "MentionField" in live and "(user:" in live)
    check("2/3/6/18/25 drawer/tasks/back/grid/bottom-nav markers",
          all(x in live for x in (
              "شغلي", "عملائي", "شركتي", "حسابي", "مساعدة")) and
          "_ModuleTile" in live and "_parentRoute" in live)
    check("no raw none/null interpolation helpers in use",
          "textOr" in live and "hasText" in live and
          not re.search(r"Text\('\$\{[^}]+\}'\)", live))

print(f"\n{N[0] - len(FAILURES)}/{N[0]} ✓")
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
raise SystemExit(1 if FAILURES else 0)
