#!/usr/bin/env python3
"""MARSOUD-LEADS-AUTOMATION-01 (Abdelhamid 2026-12-17) — أتمتة
متابعة الليدز + يوزر نيم واتساب (batch C, item 9).

Checks:
  1. Username clean/validate (3-35, Latin/digits/./_) + wa.me URL
     with/without text, None fallback for phone links.
  2. Manual create assigned to another rep: username cleaned/stored,
     NEW_LEAD bell to assignee; invalid username rejected.
  3. Reassignment via edit notifies the new assignee; search by
     @username finds the lead; detail/index/today render
     wa.me/<username>, and a username-less lead falls back to
     wa.me/<phone digits>.
  4. Webhook + website contact-lead + Google booking all notify the
     assignee through the same helper; contact-lead email carries
     the description (the old undefined-`message` bug) — send_email
     is patched, no real email leaves the test.
  5. Reminder job: first-response, missed follow-up, stale, meeting
     (MEETING_REMINDER); second run dedups to zero.
  6. Escalation to managers after the extra threshold; assignee is
     not escalated to themselves; lead is NOT reassigned.
  7. Weekend/off-hours respect + disabled company + tenant isolation.
  8. Company settings route (manager saves thresholds, rep refused)
     and superadmin page + platform kill switch.
  9. Conversion report: per-source won/rate (won/(won+lost)),
     first-response from LeadActivity.created_at, controlled lost
     reasons, funnel from LeadStatusEvent transitions.
 10. Conversion to project carries whatsapp_username to Customer.
"""
import os
import sys
from pathlib import Path
from datetime import date, datetime, timedelta

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []
S = {}


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _monday_10am_riyadh_utc():
    """Next Monday 07:00 UTC = 10:00 Asia/Riyadh (a workday)."""
    d = date.today() + timedelta(days=7)
    while d.weekday() != 0:
        d += timedelta(days=1)
    return datetime(d.year, d.month, d.day, 7, 0)


NOW = _monday_10am_riyadh_utc()


def _setup():
    from app import db
    from app.models import Company, Plan, User, user_companies
    from tests._teardown import teardown_company, teardown_users
    from werkzeug.security import generate_password_hash
    for name in ("__LEADAUTO_A__", "__LEADAUTO_B__"):
        c = Company.query.filter_by(name=name).first()
        if c:
            teardown_company(c.id)
    teardown_users("leadauto-%@x.test")
    plan = Plan.query.filter_by(code="__leadauto__").first()
    if not plan:
        plan = Plan(code="__leadauto__", name="P", name_ar="P",
                    allowed_subitems=None)
        db.session.add(plan)
    plan.set_modules(["crm", "sales", "accounting", "reports"])
    db.session.flush()

    def _company(name, sub):
        c = Company(name=name, base_currency="SAR", vat_rate=15,
                    subdomain=sub, plan_id=plan.id,
                    intended_plan_id=plan.id, timezone="Asia/Riyadh",
                    weekend_days="4,5",
                    lead_work_start="09:00", lead_work_end="18:00",
                    subscription_started_at=datetime.utcnow(),
                    subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(c); db.session.flush()
        return c

    a = _company("__LEADAUTO_A__", "leadautoa")
    b = _company("__LEADAUTO_B__", "leadautob")

    def _user(email, company_id=None, role=None, superadmin=False):
        from app.services.legal import get_terms_version
        u = User(email=email,
                 password_hash=generate_password_hash(
                     "x", method="pbkdf2:sha256"),
                 full_name=email.split("@")[0], is_active=True,
                 is_superadmin=superadmin,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
        db.session.add(u); db.session.flush()
        if company_id:
            db.session.execute(user_companies.insert().values(
                user_id=u.id, company_id=company_id, role=role))
        return u

    owner = _user("leadauto-owner@x.test", a.id, "owner")
    manager = _user("leadauto-mgr@x.test", a.id, "sales_manager")
    rep = _user("leadauto-rep@x.test", a.id, "sales_rep")
    rep2 = _user("leadauto-rep2@x.test", a.id, "sales_rep")
    bowner = _user("leadauto-bowner@x.test", b.id, "owner")
    admin = _user("leadauto-admin@x.test", superadmin=True)
    db.session.commit()
    from app.services.roles_seed import ensure_roles_ready_for_company
    ensure_roles_ready_for_company(a.id)
    ensure_roles_ready_for_company(b.id)
    S.update(a=a.id, b=b.id, owner=owner.id, manager=manager.id,
             rep=rep.id, rep2=rep2.id, bowner=bowner.id,
             admin=admin.id)


def _teardown():
    from tests._teardown import teardown_company, teardown_users
    for cid in (S.get("a"), S.get("b")):
        if cid:
            teardown_company(cid)
    teardown_users("leadauto-%@x.test")


def _client(uid, cid=None):
    from flask import current_app, g
    for k in ("_login_user", "active_company", "user_companies",
              "impersonating", "_marsoud_perm_cache"):
        g.pop(k, None)
    c = current_app.test_client()
    with c.session_transaction() as sess:
        sess["_user_id"] = str(uid)
        sess["_fresh"] = True
        if cid:
            sess["active_company_id"] = cid
    return c


def _notifs(user_id, kind=None):
    from app.models import Notification
    q = Notification.query.filter_by(user_id=user_id)
    if kind:
        q = q.filter_by(kind=kind)
    return q.count()


def _mk_lead(company_id, assignee, name, created_at=None, **kw):
    from app import db
    from app.models import Lead, LeadStatus
    lead = Lead(company_id=company_id, client_name=name,
                phone=kw.pop("phone", "01012345678"),
                service_needed=kw.pop("service_needed", "نظام"),
                assigned_to_id=assignee,
                status=kw.pop("status", LeadStatus.NEW_LEAD), **kw)
    if created_at:
        lead.created_at = created_at
        lead.updated_at = created_at
    db.session.add(lead); db.session.commit()
    return lead


@check("1. username clean/validate + wa.me url")
def _():
    from app.services.leads_automation import (
        clean_whatsapp_username, validate_whatsapp_username,
        whatsapp_username_url)
    assert clean_whatsapp_username("  @Abdel.Hamid_1 ") == "Abdel.Hamid_1"
    assert validate_whatsapp_username("@good.name_1") == ("good.name_1", None)
    assert validate_whatsapp_username("") == (None, None)
    for bad in ("ab", "a" * 36, "اسم عربي", "has space!", "dash-name"):
        v, err = validate_whatsapp_username(bad)
        assert v is None and err, bad
    assert whatsapp_username_url("good.name_1") == \
        "https://wa.me/good.name_1"
    from urllib.parse import unquote
    u = whatsapp_username_url("@good.name_1", "أهلاً")
    assert u.startswith("https://wa.me/good.name_1?text=") \
        and unquote(u.split("?text=", 1)[1]) == "أهلاً", u
    assert whatsapp_username_url(None) is None
    assert whatsapp_username_url("bad name!") is None
    return "clean/validate/url + phone fallback signal"


@check("2. manual create: username stored + assignee notified")
def _():
    from app.models import Lead
    before = _notifs(S["rep"], "NEW_LEAD")
    c = _client(S["owner"], S["a"])
    r = c.post("/leads/new", data={
        "client_name": "Manual Lead", "phone": "01099998888",
        "whatsapp_username": " @manual.user ",
        "assigned_to_id": str(S["rep"]),
        "systems_needed": ["أخرى"], "dup_ok": "1"})
    assert r.status_code in (200, 302), r.status_code
    lead = Lead.query.filter_by(company_id=S["a"],
                                client_name="Manual Lead").first()
    assert lead and lead.whatsapp_username == "manual.user", lead
    assert _notifs(S["rep"], "NEW_LEAD") == before + 1
    S["manual_lead"] = lead.id
    # invalid username rejected, no lead created
    r = c.post("/leads/new", data={
        "client_name": "Bad User Lead", "phone": "01099997777",
        "whatsapp_username": "bad name!",
        "assigned_to_id": str(S["rep"]),
        "systems_needed": ["أخرى"], "dup_ok": "1"})
    assert Lead.query.filter_by(
        company_id=S["a"], client_name="Bad User Lead").first() is None
    return "manual.user stored, rep bell +1, invalid refused"


@check("3. reassignment notify + search + wa.me links/fallback")
def _():
    from app import db
    from app.models import Lead
    from app.services.url_ids import encode_id
    lead = db.session.get(Lead, S["manual_lead"])
    before = _notifs(S["rep2"], "NEW_LEAD")
    c = _client(S["owner"], S["a"])
    r = c.post(f"/leads/{encode_id(lead.id)}/edit", data={
        "client_name": lead.client_name, "phone": lead.phone,
        "whatsapp_username": "@manual.user",
        "assigned_to_id": str(S["rep2"]),
        "systems_needed": ["أخرى"]})
    assert r.status_code in (200, 302), r.status_code
    db.session.expire_all()
    assert db.session.get(Lead, lead.id).assigned_to_id == S["rep2"]
    assert _notifs(S["rep2"], "NEW_LEAD") == before + 1
    # search by @username
    html = c.get("/leads/?q=@manual.user").get_data(as_text=True)
    assert "Manual Lead" in html and "wa.me/manual.user" in html
    # detail + today use username link (today: fresh, no activity)
    html = c.get(f"/leads/{encode_id(lead.id)}").get_data(as_text=True)
    assert "wa.me/manual.user" in html and "@manual.user" in html
    html = c.get("/leads/today").get_data(as_text=True)
    assert "wa.me/manual.user" in html
    # username-less lead falls back to phone digits on today/index
    plain = _mk_lead(S["a"], S["rep"], "Plain Phone Lead",
                     phone="01012345678")
    html = c.get("/leads/today").get_data(as_text=True)
    assert "wa.me/201012345678" in html
    S["plain_lead"] = plain.id
    return "reassign bell, @search, username link, phone fallback"


@check("4. webhook + contact-lead email fix + booking notify")
def _():
    from flask import current_app
    from app import db
    from app.models import Lead, LeadIntegration
    # webhook
    cfg = LeadIntegration.get_or_create(S["a"])
    cfg.is_active = True
    cfg.default_assignee_id = S["rep"]
    db.session.commit()
    before = _notifs(S["rep"], "NEW_LEAD")
    c = current_app.test_client()
    r = c.post(f"/leads/webhook/{cfg.webhook_secret}", json={
        "full_name": "Webhook Lead", "phone_number": "01055554444",
        "whatsapp_username": "@web.hook", "service": "استفسار"})
    assert r.status_code == 200, r.get_data(as_text=True)
    lead = Lead.query.filter_by(company_id=S["a"],
                                client_name="Webhook Lead").first()
    assert lead and lead.whatsapp_username == "web.hook"
    assert _notifs(S["rep"], "NEW_LEAD") == before + 1
    # contact-lead (website form) with patched send_email
    import app.services.email as email_svc
    sent = []
    orig = email_svc.send_email
    email_svc.send_email = lambda to, subj, html, **kw: \
        sent.append((to, subj, html)) or True
    current_app.config["MANASTY_COMPANY_ID"] = S["a"]
    current_app.config["CONTACT_FORM_TOKEN"] = "audit-token"
    try:
        before_owner = _notifs(S["owner"], "NEW_LEAD")
        r = c.post("/api/v1/public/contact-lead", json={
            "name": "Site Lead", "phone": "01066665555",
            "service_type": "نظام", "description": "رسالة الموقع هنا",
            "whatsapp_username": "@site.user"},
            headers={"X-Contact-Form-Token": "audit-token"})
        assert r.status_code == 201, r.get_data(as_text=True)
    finally:
        email_svc.send_email = orig
    lead = Lead.query.filter_by(company_id=S["a"],
                                client_name="Site Lead").first()
    assert lead and lead.whatsapp_username == "site.user"
    assert _notifs(S["owner"], "NEW_LEAD") >= before_owner + 1
    assert sent and "رسالة الموقع هنا" in sent[0][2], sent
    # Google booking
    from app.services.calendar_sync import upsert_booking_lead
    before = _notifs(S["rep"], "NEW_LEAD")
    out = upsert_booking_lead(
        S["a"], "audit-uid-1", NOW + timedelta(days=1), None,
        client_name="Booking Lead", phone="01077776666",
        summary="حجز", assignee_id=S["rep"])
    db.session.commit()
    assert out == "created", out
    assert _notifs(S["rep"], "NEW_LEAD") == before + 1
    return "webhook/website/booking unified; email has description"


@check("5. reminder job kinds + dedup")
def _():
    from app import db
    from app.models import LeadActivity, LeadActivityType, LeadStatus
    from app.services.leads_automation import process_lead_reminders
    # first-response: 10h old, no activity (threshold 4h)
    _mk_lead(S["a"], S["rep"], "FirstResp Lead",
             created_at=NOW - timedelta(hours=10))
    # missed follow-up: activity + follow_up 2 days ago (grace 24h)
    fu = _mk_lead(S["a"], S["rep"], "FollowUp Lead",
                  created_at=NOW - timedelta(days=5),
                  status=LeadStatus.CONTACTED)
    db.session.add(LeadActivity(
        company_id=S["a"], lead_id=fu.id, type=LeadActivityType.CALL,
        subject="مكالمة", activity_date=NOW - timedelta(days=3),
        follow_up_date=NOW - timedelta(days=2),
        created_by_id=S["rep"], created_at=NOW - timedelta(days=3)))
    # stale: last activity 10 days ago, no follow-up
    st = _mk_lead(S["a"], S["rep"], "Stale Lead",
                  created_at=NOW - timedelta(days=20),
                  status=LeadStatus.CONTACTED)
    db.session.add(LeadActivity(
        company_id=S["a"], lead_id=st.id, type=LeadActivityType.CALL,
        subject="مكالمة", activity_date=NOW - timedelta(days=10),
        created_by_id=S["rep"], created_at=NOW - timedelta(days=10)))
    # meeting in 2h (reminder window 24h), recent activity
    mt = _mk_lead(S["a"], S["rep"], "Meeting Lead",
                  created_at=NOW - timedelta(days=1),
                  status=LeadStatus.MEETING_SCHEDULED,
                  next_meeting=NOW + timedelta(hours=2))
    db.session.add(LeadActivity(
        company_id=S["a"], lead_id=mt.id, type=LeadActivityType.CALL,
        subject="مكالمة", activity_date=NOW - timedelta(hours=1),
        created_by_id=S["rep"], created_at=NOW - timedelta(hours=1)))
    db.session.commit()
    out = process_lead_reminders(now_utc=NOW, company_id=S["a"])
    assert out["first_response"] >= 1, out
    assert out["followup_overdue"] >= 1, out
    assert out["stale"] >= 1, out
    assert out["meeting"] >= 1, out
    assert _notifs(S["rep"], "MEETING_REMINDER") >= 1
    out2 = process_lead_reminders(now_utc=NOW, company_id=S["a"])
    assert out2["first_response"] == 0 and out2["followup_overdue"] == 0 \
        and out2["stale"] == 0 and out2["meeting"] == 0, out2
    return f"first/fu/stale/meeting fired once, dedup ok {out}"


@check("6. escalation to managers, no auto-reassign")
def _():
    from app import db
    from app.models import Lead
    from app.services.leads_automation import process_lead_reminders
    lead = _mk_lead(S["a"], S["rep"], "Escalate Lead",
                    created_at=NOW - timedelta(hours=40))
    before_mgr = _notifs(S["manager"], "LEAD_ESCALATION")
    before_rep = _notifs(S["rep"], "LEAD_ESCALATION")
    out = process_lead_reminders(now_utc=NOW, company_id=S["a"])
    assert out["escalations"] >= 1, out
    assert _notifs(S["manager"], "LEAD_ESCALATION") == before_mgr + 1
    assert _notifs(S["rep"], "LEAD_ESCALATION") == before_rep
    db.session.expire_all()
    assert db.session.get(Lead, lead.id).assigned_to_id == S["rep"]
    out2 = process_lead_reminders(now_utc=NOW, company_id=S["a"])
    assert out2["escalations"] == 0, out2
    return "manager escalated once, assignee unchanged"


@check("7. weekend/off-hours + disabled + tenant isolation")
def _():
    from app import db
    from app.models import Company
    from app.services.leads_automation import process_lead_reminders
    _mk_lead(S["a"], S["rep"], "Weekend Lead",
             created_at=NOW - timedelta(hours=10))
    saturday = NOW + timedelta(days=5)  # Mon + 5 = Sat
    assert saturday.weekday() == 5
    out = process_lead_reminders(now_utc=saturday, company_id=S["a"])
    assert out["skipped_off_hours"] == 1 and out["companies"] == 0, out
    night = NOW.replace(hour=22)  # 01:00 Riyadh next day
    out = process_lead_reminders(now_utc=night, company_id=S["a"])
    assert out["skipped_off_hours"] == 1, out
    # company B disabled: its old lead gets nothing
    b = db.session.get(Company, S["b"])
    b.lead_auto_enabled = False
    db.session.commit()
    _mk_lead(S["b"], S["bowner"], "B Old Lead",
             created_at=NOW - timedelta(hours=40))
    before = _notifs(S["bowner"], "LEAD_REMINDER")
    out = process_lead_reminders(now_utc=NOW, company_id=S["b"])
    assert out["skipped_disabled"] == 1, out
    assert _notifs(S["bowner"], "LEAD_REMINDER") == before
    return "Sat + night skipped, disabled tenant untouched"


@check("8. company settings route + superadmin kill switch")
def _():
    from app import db
    from app.models import Company
    c = _client(S["owner"], S["a"])
    r = c.post("/leads/automation-settings", data={
        "lead_auto_enabled": "1", "lead_first_response_hours": "6",
        "lead_followup_grace_hours": "12", "lead_stale_days": "5",
        "lead_meeting_reminder_hours": "2",
        "lead_escalation_hours": "48",
        "lead_work_start": "08:00", "lead_work_end": "17:00"})
    assert r.status_code in (200, 302), r.status_code
    db.session.expire_all()
    co = db.session.get(Company, S["a"])
    assert co.lead_first_response_hours == 6 and co.lead_stale_days == 5
    # rep cannot change settings
    c2 = _client(S["rep"], S["a"])
    c2.post("/leads/automation-settings", data={
        "lead_first_response_hours": "99"})
    db.session.expire_all()
    assert db.session.get(Company, S["a"]).lead_first_response_hours == 6
    # superadmin page + toggle
    ca = _client(S["admin"])
    html = ca.get("/admin/leads-automation").get_data(as_text=True)
    assert "__LEADAUTO_A__" in html
    ca.post(f"/admin/leads-automation/{S['a']}/toggle")
    db.session.expire_all()
    assert db.session.get(
        Company, S["a"]).lead_auto_superadmin_disabled is True
    from app.services.leads_automation import process_lead_reminders
    out = process_lead_reminders(now_utc=NOW, company_id=S["a"])
    assert out["skipped_disabled"] == 1, out
    ca.post(f"/admin/leads-automation/{S['a']}/toggle")
    db.session.expire_all()
    assert db.session.get(
        Company, S["a"]).lead_auto_superadmin_disabled is False
    return "thresholds saved, rep refused, platform switch works"


@check("9. conversion report: source/first-response/lost/funnel")
def _():
    from app import db
    from app.models import (LeadActivity, LeadActivityType, LeadStatus,
                            LeadStatusEvent)
    from app.services.leads_automation import (
        conversion_rate, lead_conversion_report)
    assert conversion_rate(1, 3) == 25.0 and conversion_rate(0, 0) == 0.0
    base = NOW - timedelta(days=30)
    won = _mk_lead(S["b"], S["bowner"], "Rep Won", created_at=base,
                   status=LeadStatus.WON, source="FACEBOOK")
    lost = _mk_lead(S["b"], S["bowner"], "Rep Lost", created_at=base,
                    status=LeadStatus.LOST, source="FACEBOOK",
                    lost_reason="غالي", lost_reason_code="PRICE")
    _mk_lead(S["b"], S["bowner"], "Rep Open", created_at=base,
             status=LeadStatus.CONTACTED, source="FACEBOOK")
    # first activity recorded 2h after creation (created_at), even
    # though activity_date claims something else
    db.session.add(LeadActivity(
        company_id=S["b"], lead_id=won.id, type=LeadActivityType.CALL,
        subject="رد", activity_date=base + timedelta(days=9),
        created_by_id=S["bowner"], created_at=base + timedelta(hours=2)))
    for lead, path in ((won, [LeadStatus.NEW_LEAD, LeadStatus.CONTACTED,
                              LeadStatus.WON]),
                       (lost, [LeadStatus.NEW_LEAD, LeadStatus.LOST])):
        prev = None
        for st in path:
            db.session.add(LeadStatusEvent(
                lead_id=lead.id, from_status=prev, to_status=st,
                changed_by_id=S["bowner"]))
            prev = st
    db.session.commit()
    rep = lead_conversion_report(S["b"])
    fb = [r for r in rep["sources"] if r["source"] == "FACEBOOK"][0]
    assert fb["leads"] == 3 and fb["won"] == 1 and fb["lost"] == 1, fb
    assert fb["conversion_rate"] == 50.0, fb
    assert fb["avg_first_response_hours"] == 2.0, fb
    assert rep["lost_reasons"] == [{"label": "السعر مرتفع", "count": 1}]
    funnel = {f["status"].name: f["entered"] for f in rep["funnel"]}
    assert funnel["NEW_LEAD"] == 2 and funnel["WON"] == 1 \
        and funnel["CONTACTED"] == 1, funnel
    return "source 50%, first-response 2h, lost PRICE, funnel events"


@check("10. conversion carries username to customer")
def _():
    from app import db
    from app.models import Customer, LeadStatus
    from app.services.crm import convert_lead_to_project
    lead = _mk_lead(S["a"], S["rep"], "Convert Lead",
                    status=LeadStatus.WON,
                    whatsapp_username="convert.user",
                    email="convert@x.test")
    project = convert_lead_to_project(
        lead, project_name="P", project_type="نظام",
        manager_id=S["owner"], start_date=date.today(),
        end_date=date.today() + timedelta(days=30),
        created_by_id=S["owner"])
    cust = db.session.get(Customer, project.customer_id)
    assert cust.whatsapp_username == "convert.user", cust
    return "customer.whatsapp_username = convert.user"


def main():
    from app import create_app
    app = create_app()
    passed = failed = 0
    with app.app_context():
        _setup()
        try:
            for label, fn in CHECKS:
                try:
                    detail = fn()
                    passed += 1
                    print(f"PASS {label} — {detail}")
                except Exception as e:
                    failed += 1
                    import traceback
                    traceback.print_exc()
                    print(f"FAIL {label} — {e}")
        finally:
            _teardown()
    print(f"\n{passed}/{passed + failed} checks passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
