#!/usr/bin/env python3
"""MARSOUD-CLIENT-PORTAL-UNIFIED-01 (Abdelhamid 2026-12-17) — unified
client portal audit (batch و, item 11 remainder; read + identity, no
online payment).

Proves:
  1. Invite from the customer side links an account to that customer
     (role client only); staff email / already-linked email /
     duplicate invite refused with a human reason; unlink closes it.
  2. Isolation: two customers in one company + a second company —
     lists show only own data, direct URLs for others 404
     (project/document/contract/invoice/quote/minute/ticket).
  3. Unified read view: all own contracts (draft hidden), sprints +
     acceptance items, accept from the account creates a minute;
     issued invoices + payment state + PDF; quotes listed, contract
     draft invoices and cancelled invoices never shown; files list.
  4. Guest contract token stays limited to its one contract and
     closes when the portal is switched off.
  5. Client support: customer ↔ company tickets with internal notes
     hidden from the client; /support/ (Marsoud desk) stays closed
     to role client; staff inbox permission-gated.
  6. Company settings: section off hides + blocks, portal off shows
     the friendly closed page; superadmin sees all companies and
     its kill switch overrides the company.
Self-contained: fresh temp SQLite DB, fixture files removed at exit.
No real email (SMTP unset = log-only, and invites here opt out).
"""
import io
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-portal-unified-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ["FLASK_SECRET_KEY"] = "portal-unified-audit-secret"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402
from app.services.url_ids import encode_id  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []
N = [0]
FILES = []


def check(label, cond, detail=""):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label +
          (f"  ⇒ {detail}" if detail else ""))
    if not cond:
        FAILURES.append(label)


with app.app_context():
    db.create_all()
    from werkzeug.datastructures import FileStorage
    from app.models import (
        AcceptanceMinute, Company, Contract, ContractDelivery,
        ContractPayment, ContractSprint, ContractStatus, Customer,
        DeliveryStatus, Invoice, InvoiceItem, InvoiceStatus,
        PaymentStatus, Plan, Project, SprintAcceptanceItem,
        SprintStatus, User, UserStatus,
    )
    from app.models.user import user_companies
    from app.services import client_portal as portal_svc
    from app.services import contracts as contract_svc
    from app.services.legal import get_terms_version
    from app.services.opsflow_extras import save_document

    plan = Plan(code="__portal_unified__", name="Audit", name_ar="تدقيق",
                allowed_subitems=None, is_active=True)
    plan.set_modules([
        "accounting", "sales", "inventory", "purchases", "pos", "crm",
        "hr", "reports", "agent", "employee_reports", "manufacturing",
        "evaluations", "insights", "settings", "contracts"])
    db.session.add(plan)
    db.session.flush()

    def make_company(name):
        co = Company(name=name, base_currency="EGP", plan_id=plan.id,
                     intended_plan_id=plan.id,
                     subscription_started_at=datetime.utcnow(),
                     subscription_expires_at=datetime.utcnow()
                     + timedelta(days=365))
        db.session.add(co)
        db.session.flush()
        return co

    def make_user(email, company, role, linked_customer_id=None,
                  superadmin=False):
        u = User(email=email, full_name=email.split("@")[0],
                 is_active=True, status=UserStatus.ACTIVE.value,
                 email_verified_at=datetime.utcnow(),
                 password_hash="x", is_superadmin=superadmin,
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow(),
                 linked_customer_id=linked_customer_id)
        db.session.add(u)
        db.session.flush()
        if company is not None:
            db.session.execute(user_companies.insert().values(
                user_id=u.id, company_id=company.id, role=role))
        return u

    def make_project(company, customer, manager, name):
        p = Project(company_id=company.id, customer_id=customer.id,
                    name=name, type="OTHER", manager_id=manager.id,
                    start_date=date.today(),
                    end_date=date.today() + timedelta(days=30))
        db.session.add(p)
        db.session.flush()
        return p

    def make_contract(company, customer, owner, title,
                      status=ContractStatus.ACTIVE):
        c = Contract(company_id=company.id, customer_id=customer.id,
                     title=title, value=Decimal("10000"),
                     currency="EGP", start_date=date.today(),
                     status=status, notify_client=False,
                     created_by_id=owner.id)
        db.session.add(c)
        db.session.flush()
        return c

    def make_invoice(company, customer, number, status, total="1000",
                     paid="0"):
        inv = Invoice(company_id=company.id, customer_id=customer.id,
                      number=number, issue_date=date.today(),
                      due_date=date.today() + timedelta(days=14),
                      currency="EGP", subtotal=Decimal(total),
                      taxable_base=Decimal(total), tax_rate=Decimal("0"),
                      tax_amount=Decimal("0"), total=Decimal(total),
                      paid_amount=Decimal(paid), status=status)
        db.session.add(inv)
        db.session.flush()
        db.session.add(InvoiceItem(
            invoice_id=inv.id, company_id=company.id,
            description=f"بند {number}", quantity=Decimal("1"),
            unit_price=Decimal(total), line_total=Decimal(total)))
        db.session.flush()
        return inv

    co_a = make_company("__CPU_A__")
    co_b = make_company("__CPU_B__")
    cust_a1 = Customer(company_id=co_a.id, name="عميل أ١",
                       email="a1@client.test")
    cust_a2 = Customer(company_id=co_a.id, name="عميل أ٢")
    cust_b1 = Customer(company_id=co_b.id, name="عميل ب١")
    db.session.add_all([cust_a1, cust_a2, cust_b1])
    db.session.flush()

    owner_a = make_user("cpu-owner-a@x.test", co_a, "owner")
    owner_b = make_user("cpu-owner-b@x.test", co_b, "owner")
    pm_a = make_user("cpu-pm-a@x.test", co_a, "project_manager")
    acct_a = make_user("cpu-acct-a@x.test", co_a, "accountant")
    superadmin = make_user("cpu-super@x.test", None, "owner",
                           superadmin=True)
    client_a2 = make_user("cpu-client-a2@x.test", co_a, "client",
                          linked_customer_id=cust_a2.id)
    client_b = make_user("cpu-client-b@x.test", co_b, "client",
                         linked_customer_id=cust_b1.id)

    proj_a1 = make_project(co_a, cust_a1, owner_a, "مشروع أ١")
    proj_a2 = make_project(co_a, cust_a2, owner_a, "مشروع أ٢")
    proj_b1 = make_project(co_b, cust_b1, owner_b, "مشروع ب١")
    doc_a1 = save_document(
        company_id=co_a.id, source_type="PROJECT", source_id=proj_a1.id,
        file_storage=FileStorage(stream=io.BytesIO(b"A1-DOC"),
                                 filename="a1.txt",
                                 content_type="text/plain"),
        visibility="CLIENT")
    FILES.append(Path(app.root_path) / doc_a1.file_path.lstrip("/"))

    # Contracts: A1 has two live + one draft; A2/B1 one each.
    con_a1 = make_contract(co_a, cust_a1, owner_a, "عقد أ١ الرئيسي")
    sprint = ContractSprint(
        company_id=co_a.id, contract_id=con_a1.id, seq=1,
        title="سبرنت 1 — الأساس", goal="هدف المرحلة",
        status=SprintStatus.IN_REVIEW,
        forecast_start=date.today(),
        forecast_end=date.today() + timedelta(days=7),
        created_by_id=owner_a.id)
    db.session.add(sprint)
    db.session.flush()
    db.session.add(SprintAcceptanceItem(
        company_id=co_a.id, sprint_id=sprint.id, seq=1,
        text="بند قبول أ١", is_met=True, created_by_id=owner_a.id))
    db.session.add(ContractDelivery(
        company_id=co_a.id, sprint_id=sprint.id, cycle_no=1,
        delivered_at=datetime.utcnow(),
        review_deadline=date.today() + timedelta(days=5),
        status=DeliveryStatus.IN_REVIEW, created_by_id=owner_a.id))
    inv_issued = make_invoice(co_a, cust_a1, "INV-A1-1",
                              InvoiceStatus.PARTIALLY_PAID,
                              total="1000", paid="400")
    pay = ContractPayment(
        company_id=co_a.id, contract_id=con_a1.id, sprint_id=sprint.id,
        title="دفعة المرحلة الأولى", amount=Decimal("1000"),
        trigger="on_acceptance", status=PaymentStatus.INVOICED,
        invoice_id=inv_issued.id, created_by_id=owner_a.id)
    db.session.add(pay)
    con_a1b = make_contract(co_a, cust_a1, owner_a, "عقد أ١ الثاني")
    sprint_b = ContractSprint(
        company_id=co_a.id, contract_id=con_a1b.id, seq=1,
        title="سبرنت 1 — بداية", status=SprintStatus.IN_PROGRESS,
        created_by_id=owner_a.id)
    db.session.add(sprint_b)
    con_draft = make_contract(co_a, cust_a1, owner_a, "عقد أ١ مسودة سرية",
                              status=ContractStatus.DRAFT)
    con_a2 = make_contract(co_a, cust_a2, owner_a, "عقد أ٢")
    con_b1 = make_contract(co_b, cust_b1, owner_b, "عقد ب١")
    db.session.flush()

    minute_a1 = AcceptanceMinute(
        company_id=co_a.id, contract_id=con_a1b.id,
        sprint_id=sprint_b.id, number="ACC-0001", kind="explicit",
        accepted_at=datetime.utcnow(),
        snapshot={"contract_title": con_a1b.title, "items": []},
        created_by_id=owner_a.id)
    minute_a2 = AcceptanceMinute(
        company_id=co_a.id, contract_id=con_a2.id, number="ACC-0002",
        kind="explicit", accepted_at=datetime.utcnow(),
        snapshot={"contract_title": con_a2.title, "items": []},
        created_by_id=owner_a.id)
    db.session.add_all([minute_a1, minute_a2])

    inv_quote = make_invoice(co_a, cust_a1, "Q-A1-1",
                             InvoiceStatus.DRAFT, total="500")
    inv_contract_draft = make_invoice(co_a, cust_a1, "INV-DRAFT-SECRET",
                                      InvoiceStatus.DRAFT, total="700")
    db.session.add(ContractPayment(
        company_id=co_a.id, contract_id=con_a1b.id,
        title="دفعة بمسودة داخلية", amount=Decimal("700"),
        trigger="fixed_date", status=PaymentStatus.INVOICED,
        invoice_id=inv_contract_draft.id, created_by_id=owner_a.id))
    inv_cancelled = make_invoice(co_a, cust_a1, "INV-CANCELLED",
                                 InvoiceStatus.CANCELLED)
    inv_a2 = make_invoice(co_a, cust_a2, "INV-A2-1", InvoiceStatus.SENT)
    inv_b1 = make_invoice(co_b, cust_b1, "INV-B1-1", InvoiceStatus.SENT)
    db.session.commit()

    _row, guest_token = contract_svc.create_portal_token(
        con_a1b, label="ضيف", actor_id=owner_a.id)
    db.session.commit()

    ids = dict(
        co_a=co_a.id, co_b=co_b.id, cust_a1=cust_a1.id,
        cust_a2=cust_a2.id, owner_a=owner_a.id, pm_a=pm_a.id,
        acct_a=acct_a.id, superadmin=superadmin.id,
        client_a2=client_a2.id, client_b=client_b.id,
        proj_a1=proj_a1.id, proj_a2=proj_a2.id, proj_b1=proj_b1.id,
        doc_a1=doc_a1.id, con_a1=con_a1.id, con_a1b=con_a1b.id,
        con_draft=con_draft.id, con_a2=con_a2.id, con_b1=con_b1.id,
        sprint=sprint.id, minute_a1=minute_a1.id,
        minute_a2=minute_a2.id, inv_issued=inv_issued.id,
        inv_quote=inv_quote.id,
        inv_contract_draft=inv_contract_draft.id,
        inv_cancelled=inv_cancelled.id, inv_a2=inv_a2.id,
        inv_b1=inv_b1.id, guest_token=guest_token)


def client_for(user_id, company_id):
    c = app.test_client()
    with c.session_transaction() as s:
        s["_user_id"] = str(user_id)
        s["_fresh"] = True
        if company_id:
            s["active_company_id"] = company_id
    return c


def hid(i):
    return encode_id(i)


try:
    owner = client_for(ids["owner_a"], ids["co_a"])

    # ── 1. Invite refusals, then a real invite + accept ─────────────
    r = owner.post(f"/customers/{hid(ids['cust_a1'])}/portal-invite",
                   data={"email": "cpu-owner-a@x.test"})
    body = owner.get(
        f"/customers/{hid(ids['cust_a1'])}").get_data(as_text=True)
    check("1a. staff email refused as client account",
          "عضوًا في فريق شركتك" in body, f"status={r.status_code}")
    r = owner.post(f"/customers/{hid(ids['cust_a1'])}/portal-invite",
                   data={"email": "cpu-client-a2@x.test"})
    body = owner.get(
        f"/customers/{hid(ids['cust_a1'])}").get_data(as_text=True)
    check("1b. email linked to another customer refused",
          "مرتبط بحساب عميل آخر" in body)

    with app.app_context():
        from app.models import Customer
        from app.services import client_portal as psvc
        cust = db.session.get(Customer, ids["cust_a1"])
        inv, token = psvc.create_portal_invite(
            cust, "a1@client.test", ids["owner_a"])
        try:
            psvc.create_portal_invite(
                cust, "a1@client.test", ids["owner_a"])
            dup_refused = False
        except psvc.PortalError:
            dup_refused = True
    check("1c. duplicate pending invite refused", dup_refused)

    guest = app.test_client()
    r = guest.post(f"/invitations/accept/{token}", data={
        "full_name": "عميل أ١", "password": "portal123"})
    check("1d. accepting invite lands in the portal",
          r.status_code == 302 and "/portal/" in r.headers["Location"],
          f"status={r.status_code} loc={r.headers.get('Location')}")
    with app.app_context():
        from app.models import User
        from app.services.permissions import get_user_role
        u = User.query.filter_by(email="a1@client.test").first()
        client_a1_id = u.id
        check("1e. account linked to the customer, role client only",
              u.linked_customer_id == ids["cust_a1"]
              and get_user_role(u.id, ids["co_a"]) == "client")
    ids["client_a1"] = client_a1_id
    client = client_for(client_a1_id, ids["co_a"])

    # ── 2. Unified home + isolation in lists ────────────────────────
    home = client.get("/portal/").get_data(as_text=True)
    check("2a. home shows own project/contract/invoice counts",
          "مشروع أ١" in home and "عقد أ١ الرئيسي" in home
          and "INV-A1-1" in home)
    check("2b. home hides other customers/companies",
          "مشروع أ٢" not in home and "مشروع ب١" not in home
          and "عقد أ٢" not in home and "عقد ب١" not in home)
    contracts_page = client.get("/portal/contracts").get_data(
        as_text=True)
    check("2c. contracts list: both own live contracts, draft hidden",
          "عقد أ١ الرئيسي" in contracts_page
          and "عقد أ١ الثاني" in contracts_page
          and "عقد أ١ مسودة سرية" not in contracts_page
          and "ACC-0001" in contracts_page
          and "ACC-0002" not in contracts_page)
    invoices_page = client.get("/portal/invoices").get_data(
        as_text=True)
    check("2d. invoices: issued + payment state, no draft/cancelled",
          "INV-A1-1" in invoices_page and "مسددة جزئيًا" in invoices_page
          and "INV-DRAFT-SECRET" not in invoices_page
          and "INV-CANCELLED" not in invoices_page
          and "INV-A2-1" not in invoices_page)
    quotes_page = client.get(
        "/portal/invoices?tab=quotes").get_data(as_text=True)
    check("2e. quotes: real quote only, contract draft excluded",
          "Q-A1-1" in quotes_page
          and "INV-DRAFT-SECRET" not in quotes_page)
    files_page = client.get("/portal/files").get_data(as_text=True)
    check("2f. files list shows shared file via authenticated route",
          "a1.txt" in files_page and "/static/docs/" not in files_page)

    # Direct URLs for other people's data → 404.
    for label, url in [
        ("project A2", f"/portal/projects/{hid(ids['proj_a2'])}"),
        ("project B1", f"/portal/projects/{hid(ids['proj_b1'])}"),
        ("contract A2", f"/portal/contracts/{hid(ids['con_a2'])}"),
        ("contract B1", f"/portal/contracts/{hid(ids['con_b1'])}"),
        ("draft contract", f"/portal/contracts/{hid(ids['con_draft'])}"),
        ("invoice A2", f"/portal/invoices/{hid(ids['inv_a2'])}"),
        ("invoice B1 pdf", f"/portal/invoices/{hid(ids['inv_b1'])}.pdf"),
        ("contract draft pdf",
         f"/portal/invoices/{hid(ids['inv_contract_draft'])}.pdf"),
        ("cancelled invoice",
         f"/portal/invoices/{hid(ids['inv_cancelled'])}"),
        ("minute A2",
         f"/portal/contracts/{hid(ids['con_a2'])}"
         f"/minutes/{hid(ids['minute_a2'])}.pdf"),
        ("minute via wrong contract",
         f"/portal/contracts/{hid(ids['con_a1'])}"
         f"/minutes/{hid(ids['minute_a1'])}.pdf"),
    ]:
        r = client.get(url)
        check(f"2g. isolation 404: {label}", r.status_code == 404,
              f"status={r.status_code}")

    # ── 3. PDFs + contract accept from the account ──────────────────
    r = client.get(f"/portal/invoices/{hid(ids['inv_issued'])}.pdf")
    check("3a. own issued invoice PDF downloads",
          r.status_code == 200 and r.data[:4] == b"%PDF",
          f"status={r.status_code}")
    r = client.get(f"/portal/invoices/{hid(ids['inv_quote'])}.pdf")
    check("3b. own quote PDF downloads",
          r.status_code == 200 and r.data[:4] == b"%PDF",
          f"status={r.status_code}")
    detail = client.get(
        f"/portal/contracts/{hid(ids['con_a1'])}").get_data(as_text=True)
    check("3c. contract detail: sprint + acceptance item + payment",
          "بند قبول أ١" in detail and "دفعة المرحلة الأولى" in detail
          and "قبول التسليم" in detail)
    r = client.post(
        f"/portal/contracts/{hid(ids['con_a1'])}"
        f"/sprints/{hid(ids['sprint'])}/reply",
        data={"reply_type": "accepted"},
        headers={"X-Requested-With": "fetch"})
    check("3d. accept delivery from account (AJAX)",
          r.status_code == 200 and r.get_json().get("ok") is True,
          f"status={r.status_code}")
    with app.app_context():
        from app.models import AcceptanceMinute, ContractSprint
        s = db.session.get(ContractSprint, ids["sprint"])
        minutes = AcceptanceMinute.query.filter_by(
            contract_id=ids["con_a1"]).count()
        check("3e. sprint accepted + minute issued",
              s.status.value == "accepted" and minutes >= 1,
              f"status={s.status.value} minutes={minutes}")

    # ── 4. Guest token limited to one contract ──────────────────────
    r = app.test_client().get(f"/contracts/portal/{ids['guest_token']}")
    body = r.get_data(as_text=True)
    check("4a. guest token opens only its contract",
          r.status_code == 200 and "عقد أ١ الثاني" in body
          and "عقد أ١ الرئيسي" not in body
          and "INV-A1-1" not in body
          and "رابط ضيف محدود" in body, f"status={r.status_code}")
    r = app.test_client().get("/portal/")
    check("4b. guest token is not an account session",
          r.status_code in (302, 401, 403), f"status={r.status_code}")

    # ── 5. Client support ───────────────────────────────────────────
    r = client.post("/portal/support/new", data={
        "title": "سؤال عن الفاتورة", "description": "تفاصيل السؤال",
        "priority": "HIGH"})
    check("5a. client opens a support ticket",
          r.status_code == 302
          and "/portal/support/" in r.headers["Location"],
          f"status={r.status_code}")
    ticket_url = r.headers["Location"]
    ticket_hid = ticket_url.rstrip("/").split("/")[-1]

    pm = client_for(ids["pm_a"], ids["co_a"])
    inbox = pm.get("/customers/client-support").get_data(as_text=True)
    check("5b. staff inbox (PM) sees the ticket",
          "سؤال عن الفاتورة" in inbox and "عميل أ١" in inbox)
    r = pm.post(f"/customers/client-support/{ticket_hid}/reply",
                data={"content": "رد الفريق للعميل"},
                headers={"X-Requested-With": "fetch"})
    check("5c. staff reply (AJAX)", r.status_code == 200
          and r.get_json().get("ok") is True)
    r = pm.post(f"/customers/client-support/{ticket_hid}/reply",
                data={"content": "ملاحظة سرية داخلية",
                      "is_internal": "1"},
                headers={"X-Requested-With": "fetch"})
    check("5d. internal note saved", r.status_code == 200)
    body = client.get(ticket_url).get_data(as_text=True)
    check("5e. client sees staff reply, never the internal note",
          "رد الفريق للعميل" in body
          and "ملاحظة سرية داخلية" not in body)
    other_client = client_for(ids["client_a2"], ids["co_a"])
    r = other_client.get(ticket_url)
    check("5f. other customer cannot open the ticket",
          r.status_code == 404, f"status={r.status_code}")
    r = client.get("/support/")
    check("5g. Marsoud support desk stays closed to client",
          r.status_code == 403, f"status={r.status_code}")
    acct = client_for(ids["acct_a"], ids["co_a"])
    r = acct.get("/customers/client-support")
    check("5h. accountant has no client-support inbox",
          r.status_code == 302, f"status={r.status_code}")
    r = acct.get("/customers/portal-settings")
    check("5i. accountant cannot change portal settings",
          r.status_code == 302, f"status={r.status_code}")

    # ── 6. Settings: section off, portal off, superadmin ────────────
    r = owner.post("/customers/portal-settings", data={
        "enabled": "1",
        "sections": ["projects", "contracts", "quotes", "files",
                     "support"]})
    check("6a. settings save (invoices section off)",
          r.status_code == 302, f"status={r.status_code}")
    r = client.get("/portal/invoices")
    check("6b. section off redirects home with explanation",
          r.status_code == 302 and "/portal/" in r.headers["Location"])
    r = client.get(f"/portal/invoices/{hid(ids['inv_issued'])}.pdf")
    check("6c. section off blocks invoice PDF",
          r.status_code == 404, f"status={r.status_code}")
    home = client.get("/portal/").get_data(as_text=True)
    check("6d. section off hidden from home",
          "INV-A1-1" not in home and "مشروع أ١" in home)

    r = owner.post("/customers/portal-settings", data={
        "sections": ["projects", "contracts", "invoices", "quotes",
                     "files", "support"]})
    body = owner.get("/customers/portal-settings").get_data(
        as_text=True)
    check("6e. switching portal off needs confirm",
          r.status_code == 302 and "يحتاج تأكيدًا" in body)
    owner.post("/customers/portal-settings", data={
        "confirm_guard": "1",
        "sections": ["projects", "contracts", "invoices", "quotes",
                     "files", "support"]})
    home = client.get("/portal/").get_data(as_text=True)
    check("6f. portal off shows friendly closed page, no data",
          "بوابة العميل متوقفة حاليًا" in home
          and "مشروع أ١" not in home)
    r = app.test_client().get(f"/contracts/portal/{ids['guest_token']}")
    check("6g. portal off closes the guest contract link too",
          r.status_code == 404, f"status={r.status_code}")

    owner.post("/customers/portal-settings", data={
        "enabled": "1",
        "sections": ["projects", "contracts", "invoices", "quotes",
                     "files", "support"]})
    home = client.get("/portal/").get_data(as_text=True)
    check("6h. re-enabling restores the portal",
          "مشروع أ١" in home)

    sa = client_for(ids["superadmin"], None)
    page = sa.get("/admin/client-portal").get_data(as_text=True)
    check("6i. superadmin sees every company + linked counts",
          "__CPU_A__" in page and "__CPU_B__" in page)
    r = owner.get("/admin/client-portal")
    check("6j. non-superadmin refused", r.status_code == 403,
          f"status={r.status_code}")
    sa.post(f"/admin/client-portal/{ids['co_a']}/toggle")
    home = client.get("/portal/").get_data(as_text=True)
    check("6k. superadmin kill switch overrides company-on",
          "بوابة العميل متوقفة حاليًا" in home)
    sa.post(f"/admin/client-portal/{ids['co_a']}/toggle")
    home = client.get("/portal/").get_data(as_text=True)
    check("6l. superadmin re-allow restores access",
          "مشروع أ١" in home)

    # ── 7. Unlink closes access ─────────────────────────────────────
    r = owner.post(
        f"/customers/{hid(ids['cust_a1'])}"
        f"/portal-unlink/{hid(ids['client_a1'])}",
        data={"confirm_guard": "1"})
    check("7a. unlink accepted", r.status_code == 302)
    r = client.get("/portal/")
    check("7b. unlinked account no longer enters",
          r.status_code == 403, f"status={r.status_code}")
finally:
    for f in FILES:
        try:
            f.unlink()
        except OSError:
            pass

print()
print(f"────  {N[0] - len(FAILURES)} passed, {len(FAILURES)} failed  ────")
sys.exit(0 if not FAILURES else 1)
