"""MARSOUD-PLAY-REVIEW-01 (Abdelhamid 2026-12-19) — Google Play
review account.

Creates an isolated demo company with fictional data and one review
user (play-review@marsoud.com) on a custom, limited role: enough to
experience the app, no company settings / user management / external
sending / agent keys / backups. The password comes from the
MARSOUD_PLAY_REVIEW_PASSWORD environment variable only — never from
this file — and is (re)set on every run so rotation is one re-run.

Idempotent. Run on production:
    MARSOUD_PLAY_REVIEW_PASSWORD=... .venv/bin/python scripts/seed_play_review.py
"""
import os
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app, db
from app.models import (
    AttendanceCheckin, Company, Customer, Employee, Invoice,
    InvoiceItem, InvoiceStatus, Lead, LeadStatus, Permission, Plan,
    Project, ProjectStatus, Role, Task, TaskPriority, TaskStatus, User,
)
from app.models.user import user_companies
from app.services.legal import get_terms_version
from app.services.roles_seed import ensure_roles_ready_for_company
from app.services.seed_coa import seed_default_coa

EMAIL = "play-review@marsoud.com"
SUBDOMAIN = "play-review-demo"
COMPANY_NAME = "شركة المراجعة التجريبية"
ROLE_NAME = "مراجع Google Play"

# Experience the app, change demo data — but no settings, users,
# external sending (invoices.send / whatsapp.*), agent keys, API
# tokens, backups, exports, refunds or deletes.
PERMISSIONS = [
    "customers.view", "partners.manage",
    "leads.view", "leads.view_all", "leads.manage",
    "invoices.view", "invoices.create",
    "projects.view", "projects.view_all", "projects.create",
    "projects.manage",
    "contracts.view", "contracts.create", "contracts.manage",
    "tasks.view", "tasks.view_all", "tasks.manage",
    "employees.view", "payroll.view", "employee_reports.view",
    "journals.view", "reports.view", "budgets.view",
    "inventory.view", "vendor_bills.view", "purchase_orders.view",
    "custody.request",
]


def main():
    password = os.environ.get("MARSOUD_PLAY_REVIEW_PASSWORD", "")
    if len(password) < 16:
        print("ERROR: set MARSOUD_PLAY_REVIEW_PASSWORD (>=16 chars).")
        sys.exit(1)

    app = create_app()
    with app.app_context():
        company = Company.query.filter_by(subdomain=SUBDOMAIN).first()
        if not company:
            company = Company(
                name=COMPANY_NAME, subdomain=SUBDOMAIN,
                base_currency="SAR", vat_rate=Decimal("15"),
                timezone="Asia/Riyadh", weekend_days="4,5",
                phone="+966500000000",
                address="عنوان تجريبي — بيانات وهمية لمراجعة Google Play",
            )
            db.session.add(company)
            db.session.flush()
        # Long-lived Pro so re-reviews on later updates keep working;
        # external channels off / test-mode so nothing real can leave.
        pro = Plan.query.filter_by(code="pro").first()
        if pro:
            company.plan_id = pro.id
            company.intended_plan_id = pro.id
        company.status = "ACTIVE"
        company.subscription_started_at = (
            company.subscription_started_at or datetime.utcnow())
        company.subscription_expires_at = datetime(2030, 12, 31)
        company.agent_api_enabled = False
        company.contract_email_test_mode = True
        company.whatsapp_automation_enabled = False
        company.whatsapp_csat_enabled = False
        company.whatsapp_broadcast_enabled = False
        company.whatsapp_ai_enabled = False
        company.lead_auto_enabled = False
        db.session.commit()
        # seed_default_coa is not idempotent on a partially seeded
        # company (unique company+code), so only run it when empty.
        from app.models import Account
        if not Account.query.filter_by(company_id=company.id).first():
            seed_default_coa(company.id)
        ensure_roles_ready_for_company(company.id)

        user = User.query.filter_by(email=EMAIL).first()
        if not user:
            user = User(email=EMAIL, full_name="Google Play Reviewer")
            db.session.add(user)
        user.full_name = "Google Play Reviewer"
        user.is_active = True
        user.is_superadmin = False
        user.status = "ACTIVE"
        user.email_verified_at = user.email_verified_at or datetime.utcnow()
        # Password BEFORE any query (get_terms_version autoflushes,
        # and password_hash is NOT NULL).
        user.set_password(password)
        user.terms_version = get_terms_version()
        user.terms_accepted_at = user.terms_accepted_at or datetime.utcnow()
        user.default_company_id = company.id
        user.last_company_id = company.id
        db.session.flush()

        role = Role.query.filter_by(
            company_id=company.id, name_ar=ROLE_NAME).first()
        if not role:
            existing = {r.code for r in
                        Role.query.filter_by(company_id=company.id).all()}
            i = 1
            while f"custom_{i}" in existing:
                i += 1
            role = Role(company_id=company.id, code=f"custom_{i}",
                        name_ar=ROLE_NAME, type="CUSTOM",
                        description="حساب مراجعة Google Play — شركة "
                                    "تجريبية معزولة، بلا إعدادات أو "
                                    "إرسال خارجي.")
            db.session.add(role)
            db.session.flush()
        perms = Permission.query.filter(
            Permission.code.in_(PERMISSIONS)).all()
        missing = set(PERMISSIONS) - {p.code for p in perms}
        if missing:
            print(f"WARNING: unknown permission codes: {sorted(missing)}")
        role.permissions = perms

        link = db.session.execute(
            user_companies.select().where(
                (user_companies.c.user_id == user.id)
                & (user_companies.c.company_id == company.id))).first()
        if link:
            db.session.execute(
                user_companies.update().where(
                    (user_companies.c.user_id == user.id)
                    & (user_companies.c.company_id == company.id)
                ).values(role=role.code, role_id=role.id))
        else:
            db.session.execute(user_companies.insert().values(
                user_id=user.id, company_id=company.id,
                role=role.code, role_id=role.id))
        # The review user must belong to the demo company ONLY.
        db.session.execute(
            user_companies.delete().where(
                (user_companies.c.user_id == user.id)
                & (user_companies.c.company_id != company.id)))
        db.session.commit()

        emp = Employee.query.filter_by(
            company_id=company.id, user_id=user.id).first()
        if not emp:
            emp = Employee(
                company_id=company.id, user_id=user.id,
                employee_number="EMP-REVIEW-1",
                name="Google Play Reviewer", email=EMAIL,
                phone="+966500000000", job_title="مدير عمليات",
                start_date=date.today() - timedelta(days=365),
                basic_salary=Decimal("15000.00"),
                allowances=Decimal("2000.00"))
            db.session.add(emp)
            db.session.flush()

        customers = []
        for name, person in [
                ("شركة الأفق التجريبية", "أحمد تجريبي"),
                ("مؤسسة النور الوهمية", "سارة تجريبية"),
                ("متجر الرياض التجريبي", "خالد تجريبي")]:
            c = Customer.query.filter_by(
                company_id=company.id, name=name).first()
            if not c:
                c = Customer(
                    company_id=company.id, name=name,
                    contact_person=person,
                    email="demo@example.invalid",
                    phone="+966500000000",
                    address="الرياض — عنوان وهمي")
                db.session.add(c)
                db.session.flush()
            customers.append(c)

        today = date.today()
        invoice_specs = [
            ("INV-REVIEW-001", customers[0], InvoiceStatus.PAID,
             Decimal("11500"), Decimal("11500"), -20, 10),
            ("INV-REVIEW-002", customers[1], InvoiceStatus.SENT,
             Decimal("23000"), Decimal("0"), -5, 25),
            ("INV-REVIEW-003", customers[2],
             InvoiceStatus.PARTIALLY_PAID,
             Decimal("5750"), Decimal("2000"), -12, 18),
            ("INV-REVIEW-004", customers[0], InvoiceStatus.DRAFT,
             Decimal("3450"), Decimal("0"), 0, 30),
        ]
        for number, cust, status, total, paid, issued_off, due_off in \
                invoice_specs:
            if Invoice.query.filter_by(
                    company_id=company.id, number=number).first():
                continue
            taxable = (total / Decimal("1.15")).quantize(Decimal("0.0001"))
            inv = Invoice(
                company_id=company.id, number=number,
                customer_id=cust.id,
                issue_date=today + timedelta(days=issued_off),
                due_date=today + timedelta(days=due_off),
                currency="SAR", subtotal=taxable, taxable_base=taxable,
                tax_rate=Decimal("15"),
                tax_amount=total - taxable, total=total,
                paid_amount=paid, status=status,
                notes="فاتورة تجريبية لمراجعة Google Play",
                send_reminders=False)
            db.session.add(inv)
            db.session.flush()
            db.session.add(InvoiceItem(
                invoice_id=inv.id, company_id=company.id,
                description="خدمة استشارية تجريبية",
                quantity=Decimal("1"), unit_price=taxable,
                line_total=taxable))

        project = Project.query.filter_by(
            company_id=company.id, name="مشروع تجريبي").first()
        if not project:
            project = Project(
                company_id=company.id, customer_id=customers[0].id,
                name="مشروع تجريبي", type="خدمات",
                manager_id=user.id,
                start_date=today - timedelta(days=30),
                end_date=today + timedelta(days=60),
                status=ProjectStatus.IN_PROGRESS,
                progress_pct=Decimal("40"),
                notes="مشروع وهمي لمراجعة Google Play")
            db.session.add(project)
            db.session.flush()

        for title, status, prio, off in [
                ("مراجعة تقرير المبيعات", TaskStatus.IN_PROGRESS,
                 TaskPriority.HIGH, 2),
                ("متابعة تحصيل فاتورة", TaskStatus.TODO,
                 TaskPriority.MEDIUM, 5),
                ("تجهيز عرض للعميل", TaskStatus.REVIEW,
                 TaskPriority.MEDIUM, 1),
                ("إغلاق مهام الأسبوع الماضي", TaskStatus.DONE,
                 TaskPriority.LOW, -3)]:
            if not Task.query.filter_by(
                    company_id=company.id, project_id=project.id,
                    title=title).first():
                db.session.add(Task(
                    company_id=company.id, project_id=project.id,
                    title=title, status=status, priority=prio,
                    assigned_to_id=user.id, created_by_id=user.id,
                    deadline=today + timedelta(days=off),
                    description="مهمة تجريبية"))

        for name, status in [("عميل محتمل تجريبي", LeadStatus.NEW_LEAD),
                             ("فرصة بيع وهمية", LeadStatus.CONTACTED)]:
            if not Lead.query.filter_by(
                    company_id=company.id, client_name=name).first():
                db.session.add(Lead(
                    company_id=company.id, client_name=name, status=status,
                    email="lead@example.invalid",
                    phone="+966500000000",
                    service_needed="خدمة تجريبية لمراجعة Google Play",
                    assigned_to_id=user.id,
                    created_by_id=user.id))

        for off in range(1, 8):
            day = today - timedelta(days=off)
            if day.weekday() in (4, 5):
                continue
            if not AttendanceCheckin.query.filter_by(
                    employee_id=emp.id, date=day).first():
                db.session.add(AttendanceCheckin(
                    company_id=company.id, employee_id=emp.id, date=day,
                    check_in_time=datetime.combine(
                        day, datetime.min.time()) + timedelta(hours=6),
                    check_out_time=datetime.combine(
                        day, datetime.min.time()) + timedelta(hours=14)))

        db.session.commit()
        print(f"OK review account ready: {EMAIL} "
              f"company_id={company.id} subdomain={SUBDOMAIN} "
              f"role={role.code} permissions={len(perms)}")


if __name__ == "__main__":
    main()
    # create_app leaves background threads; exit explicitly.
    os._exit(0)
