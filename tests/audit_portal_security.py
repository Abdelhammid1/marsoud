#!/usr/bin/env python3
"""MARSOUD-TESTS-PORTAL-SEC-01 (Abdelhamid 2026-12-17) — client-portal
security audit (batch أ, item 11 security slice).

Proves:
  1. A client downloads their own CLIENT-visible project document
     through the authenticated portal route.
  2. A client cannot download another customer's document (404),
     whether via that customer's project path or their own.
  3. INTERNAL-visibility documents are not downloadable (404).
  4. Cross-company documents/projects are not reachable (404), and
     each client's portal lists only their own company's projects.
  5. The portal project page links the authenticated download route
     and contains NO direct /static/docs/ URL.
  6. Unauthenticated download does not serve the file.
  7. Role `client` cannot reach /support/ (the tenant's own support
     desk with Marsoud); role `employee` still can.
  8. Portal entry requires role=client IN the linked customer's
     company — a linked owner, and a client of a different company,
     both get 403.
Self-contained: fresh temp SQLite DB, fixture files removed at exit.
"""
import io
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-portal-sec-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
# encode_id() outside an app context falls back to FLASK_SECRET_KEY;
# pin it so test-built hid URLs match the app's converter.
os.environ["FLASK_SECRET_KEY"] = "portal-sec-audit-secret"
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
        Company, Customer, Document, Employee, Plan, Project, User,
        UserStatus,
    )
    from app.models.user import user_companies
    from app.services.legal import get_terms_version
    from app.services.opsflow_extras import save_document

    plan = Plan(code="__portal_sec__", name="Audit", name_ar="تدقيق",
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

    def make_user(email, company, role, linked_customer_id=None):
        u = User(email=email, full_name=email, is_active=True,
                 status=UserStatus.ACTIVE.value,
                 email_verified_at=datetime.utcnow(),
                 password_hash="x",
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow(),
                 linked_customer_id=linked_customer_id)
        db.session.add(u)
        db.session.flush()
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

    def make_doc(company, project, name, visibility, content):
        doc = save_document(
            company_id=company.id, source_type="PROJECT",
            source_id=project.id,
            file_storage=FileStorage(
                stream=io.BytesIO(content), filename=name,
                content_type="text/plain"),
            visibility=visibility)
        FILES.append(Path(app.root_path) / doc.file_path.lstrip("/"))
        return doc

    co_a = make_company("__PSEC_A__")
    co_b = make_company("__PSEC_B__")
    cust_a1 = Customer(company_id=co_a.id, name="عميل أ١")
    cust_a2 = Customer(company_id=co_a.id, name="عميل أ٢")
    cust_b1 = Customer(company_id=co_b.id, name="عميل ب١")
    db.session.add_all([cust_a1, cust_a2, cust_b1])
    db.session.flush()

    mgr_a = make_user("psec-mgr-a@x.test", co_a, "owner")
    mgr_b = make_user("psec-mgr-b@x.test", co_b, "owner")
    proj_a1 = make_project(co_a, cust_a1, mgr_a, "مشروع أ١")
    proj_a2 = make_project(co_a, cust_a2, mgr_a, "مشروع أ٢")
    proj_b1 = make_project(co_b, cust_b1, mgr_b, "مشروع ب١")

    doc_own = make_doc(co_a, proj_a1, "own.txt", "CLIENT", b"OWN-DOC")
    doc_internal = make_doc(co_a, proj_a1, "internal.txt", "INTERNAL",
                            b"INTERNAL-DOC")
    doc_other = make_doc(co_a, proj_a2, "other.txt", "CLIENT",
                         b"OTHER-DOC")
    doc_b = make_doc(co_b, proj_b1, "b.txt", "CLIENT", b"B-DOC")

    client_a = make_user("psec-client-a@x.test", co_a, "client",
                         linked_customer_id=cust_a1.id)
    client_b = make_user("psec-client-b@x.test", co_b, "client",
                         linked_customer_id=cust_b1.id)
    owner_linked = make_user("psec-owner-linked@x.test", co_a, "owner",
                             linked_customer_id=cust_a1.id)
    client_wrong_co = make_user("psec-client-wrong@x.test", co_b,
                                "client", linked_customer_id=cust_a1.id)
    employee_a = make_user("psec-emp-a@x.test", co_a, "employee")
    db.session.add(Employee(company_id=co_a.id, user_id=employee_a.id,
                            name="موظف", job_title="موظف"))
    db.session.commit()

    ids = dict(co_a=co_a.id, co_b=co_b.id, proj_a1=proj_a1.id,
               proj_a2=proj_a2.id, proj_b1=proj_b1.id,
               doc_own=doc_own.id, doc_internal=doc_internal.id,
               doc_other=doc_other.id, doc_b=doc_b.id,
               client_a=client_a.id, client_b=client_b.id,
               owner_linked=owner_linked.id,
               client_wrong_co=client_wrong_co.id,
               employee_a=employee_a.id)


# Checks run OUTSIDE the setup app_context: a single long-lived
# context would cache g._login_user across test-client requests
# and every request would look like the first user.
def client_for(user_id, company_id):
    c = app.test_client()
    with c.session_transaction() as s:
        s["_user_id"] = str(user_id)
        s["_fresh"] = True
        s["active_company_id"] = company_id
    return c

def dl(user_id, company_id, project_id, document_id):
    return client_for(user_id, company_id).get(
        f"/portal/projects/{encode_id(project_id)}"
        f"/documents/{encode_id(document_id)}")

try:
    # 1. Own CLIENT document downloads.
    r = dl(ids["client_a"], ids["co_a"], ids["proj_a1"],
           ids["doc_own"])
    check("1. client downloads own CLIENT document",
          r.status_code == 200 and r.data == b"OWN-DOC",
          f"status={r.status_code}")

    # 2. Another customer's document: both path shapes 404.
    r = dl(ids["client_a"], ids["co_a"], ids["proj_a2"],
           ids["doc_other"])
    check("2a. other customer's project+document → 404",
          r.status_code == 404, f"status={r.status_code}")
    r = dl(ids["client_a"], ids["co_a"], ids["proj_a1"],
           ids["doc_other"])
    check("2b. other customer's document via own project → 404",
          r.status_code == 404, f"status={r.status_code}")

    # 3. INTERNAL document not downloadable.
    r = dl(ids["client_a"], ids["co_a"], ids["proj_a1"],
           ids["doc_internal"])
    check("3. INTERNAL document → 404",
          r.status_code == 404, f"status={r.status_code}")

    # 4. Cross-company isolation.
    r = dl(ids["client_a"], ids["co_a"], ids["proj_b1"],
           ids["doc_b"])
    check("4a. other company's project+document → 404",
          r.status_code == 404, f"status={r.status_code}")
    r = dl(ids["client_a"], ids["co_a"], ids["proj_a1"],
           ids["doc_b"])
    check("4b. other company's document via own project → 404",
          r.status_code == 404, f"status={r.status_code}")
    body_b = client_for(ids["client_b"], ids["co_b"]).get(
        "/portal/").get_data(as_text=True)
    check("4c. client B portal lists only company B projects",
          "مشروع ب١" in body_b and "مشروع أ١" not in body_b)

    # 5. Portal page: authenticated route, no static link.
    r = client_for(ids["client_a"], ids["co_a"]).get(
        f"/portal/projects/{encode_id(ids['proj_a1'])}")
    body = r.get_data(as_text=True)
    check("5a. portal project page renders for owner client",
          r.status_code == 200, f"status={r.status_code}")
    check("5b. page links authenticated download route",
          f"/portal/projects/{encode_id(ids['proj_a1'])}"
          f"/documents/{encode_id(ids['doc_own'])}" in body)
    check("5c. page contains no direct /static/docs/ link",
          "/static/docs/" not in body)
    check("5d. INTERNAL document not listed on portal page",
          "internal.txt" not in body)

    # 6. Unauthenticated download serves nothing.
    r = app.test_client().get(
        f"/portal/projects/{encode_id(ids['proj_a1'])}"
        f"/documents/{encode_id(ids['doc_own'])}")
    check("6. unauthenticated download blocked",
          r.status_code in (302, 401, 403)
          and b"OWN-DOC" not in r.data,
          f"status={r.status_code}")

    # 7. Support desk: closed for client, open for employee.
    r = client_for(ids["client_a"], ids["co_a"]).get("/support/")
    check("7a. client role cannot reach /support/",
          r.status_code == 403, f"status={r.status_code}")
    r = client_for(ids["employee_a"], ids["co_a"]).get("/support/")
    check("7b. employee role still reaches /support/",
          r.status_code == 200, f"status={r.status_code}")

    # 8. Role + company gate on portal entry.
    r = client_for(ids["owner_linked"], ids["co_a"]).get("/portal/")
    check("8a. linked user without client role → 403",
          r.status_code == 403, f"status={r.status_code}")
    r = client_for(ids["client_wrong_co"], ids["co_b"]).get(
        "/portal/")
    check("8b. client of another company linked here → 403",
          r.status_code == 403, f"status={r.status_code}")
    r = client_for(ids["client_a"], ids["co_a"]).get("/portal/")
    check("8c. proper client enters portal",
          r.status_code == 200 and "مشروع أ١" in
          r.get_data(as_text=True), f"status={r.status_code}")
finally:
    for f in FILES:
        try:
            f.unlink()
        except OSError:
            pass

print()
print(f"────  {N[0] - len(FAILURES)} passed, {len(FAILURES)} failed  ────")
sys.exit(0 if not FAILURES else 1)
