#!/usr/bin/env python3
"""MARSOUD-MOBILE-WHATSAPP-01 (Abdelhamid 2026-12-17) audit.

Batch 2: WhatsApp on mobile. Backend: /api/v1/whatsapp/
conversations list (search + unread/mine/unanswered/
window-expired filters with counts), detail with messages,
lead/customer link, approved templates, members, internal
notes and pending AI drafts; tenant isolation + rep visibility
(assigned only); permission+plan access via can_access
(whatsapp_inbox.index) and whatsapp.reply for writes; free-text
reply inside the 24-hour window only with a clear refusal +
template suggestion outside it; approved-template sending with
variables; AI draft approve (edited) / reject by a human before
any send; assignment + internal note; explicit-confirmation
guard before every external send; opt-out refusal; honest
not-connected state before a real number is linked.

NO REAL SENDS: the Graph opener seam
(services.whatsapp_inbox._default_opener and
services.whatsapp_ai.GRAPH_OPENER) is replaced with a recording
fake (simulation / log-only style, as in the web inbox audits)
and urllib urlopen is patched to raise, so any real network
attempt fails the audit loudly. Mobile static: real routes,
prototype chips/labels, draft actions, developer footer link,
no emoji icons in the WhatsApp surface. Throwaway SQLite DB.
"""
import json
import os
import sys
import tempfile
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-mobile-whatsapp-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ.pop("SMTP_HOST", None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []
N = [0]
CALLS = []


def check(label, cond):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def _get(path, token):
    return app.test_client().get(
        path, headers={"Authorization": f"Bearer {token}"})


def _post(path, token, body):
    return app.test_client().post(
        path, json=body,
        headers={"Authorization": f"Bearer {token}"})


def _json(r):
    return json.loads(r.data.decode("utf-8"))


def fake_opener(method, url, payload, token):
    """Simulation only: records the would-be Graph call and
    returns a mock wamid. Never touches the network."""
    CALLS.append((method, url, payload))
    return {"messages": [{"id": f"wamid.mock{len(CALLS)}"}]}


def _no_network(*args, **kwargs):
    raise AssertionError("real network attempt in audit")


urllib.request.urlopen = _no_network

with app.app_context():
    db.create_all()
    from sqlalchemy import text as _text
    db.session.execute(_text(
        "CREATE TABLE IF NOT EXISTS api_token_windows ("
        "token_id INTEGER NOT NULL, "
        "window_start_utc DATETIME NOT NULL, "
        "count INTEGER NOT NULL DEFAULT 0, "
        "PRIMARY KEY (token_id, window_start_utc))"))
    db.session.commit()

    # Simulation seam: every send path must land in fake_opener.
    from app.services import whatsapp_ai, whatsapp_inbox
    whatsapp_inbox._default_opener = fake_opener
    whatsapp_ai.GRAPH_OPENER = fake_opener

    from app.models import (
        Company, Customer, Lead, Plan, User, WhatsAppAiDraft,
        WhatsAppConversation, WhatsAppIntegration, WhatsAppMessage,
        WhatsAppTemplate, user_companies,
    )
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.whatsapp_foundation import record_opt

    plan = Plan(code="__mobwa__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["whatsapp", "crm", "settings"])
    plan_no_wa = Plan(code="__mobwa_nowa__", name="P2",
                      name_ar="P2", allowed_subitems=None)
    plan_no_wa.set_modules(["crm", "settings"])
    db.session.add_all([plan, plan_no_wa])
    db.session.flush()

    def make_company(name, sub, plan_row):
        co = Company(
            name=name, base_currency="SAR", vat_rate=15,
            subdomain=sub, plan_id=plan_row.id,
            intended_plan_id=plan_row.id, timezone="Asia/Riyadh",
            weekend_days="4,5",
            subscription_started_at=datetime.utcnow(),
            subscription_expires_at=datetime(2999, 1, 1))
        db.session.add(co)
        db.session.flush()
        ensure_roles_ready_for_company(co.id)
        return co

    def make_user(email, company_id, role):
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

    a = make_company("__MOBWA_A__", "mobwaa", plan)
    b = make_company("__MOBWA_B__", "mobwab", plan)
    c = make_company("__MOBWA_C__", "mobwac", plan_no_wa)
    d = make_company("__MOBWA_D__", "mobwad", plan)  # no number yet
    owner = make_user("mobwa-owner@x.test", a.id, "owner")
    rep = make_user("mobwa-rep@x.test", a.id, "sales_rep")
    employee = make_user("mobwa-emp@x.test", a.id, "employee")
    owner_b = make_user("mobwa-ownerb@x.test", b.id, "owner")
    owner_c = make_user("mobwa-ownerc@x.test", c.id, "owner")
    owner_d = make_user("mobwa-ownerd@x.test", d.id, "owner")
    db.session.commit()
    tok = {u.id: generate_token(u, "audit")[0]
           for u in (owner, rep, employee, owner_b, owner_c, owner_d)}

    def make_integration(company, phone_id):
        cfg = WhatsAppIntegration(
            company_id=company.id, label="مبيعات", is_default=True,
            is_cloud_enabled=True, phone_number_id=phone_id,
            display_phone_number="+966500000001",
            waba_id=f"waba-{phone_id}", max_per_minute=600)
        cfg.set_access_token("mock-token")
        cfg.set_app_secret("mock-secret")
        cfg.ensure_webhook_identity()
        db.session.add(cfg)
        db.session.flush()
        return cfg

    integ_a = make_integration(a, "111")
    integ_b = make_integration(b, "222")

    lead_a = Lead(company_id=a.id, client_name="أحمد الشريف",
                  phone="966511111111", service_needed="نظام مبيعات",
                  assigned_to_id=rep.id)
    cust_a = Customer(company_id=a.id, name="سارة محمود",
                      phone="966522222222")
    db.session.add_all([lead_a, cust_a])
    db.session.flush()

    now = datetime.utcnow()

    def make_conv(company, integration, wa_id, assigned, *,
                  inbound_hours_ago, unread=0, lead=None,
                  customer=None, profile=None):
        last_in = now - timedelta(hours=inbound_hours_ago)
        conv = WhatsAppConversation(
            company_id=company.id, integration_id=integration.id,
            wa_id=wa_id, profile_name=profile,
            lead_id=lead.id if lead else None,
            customer_id=customer.id if customer else None,
            assigned_to_id=assigned.id if assigned else None,
            status="open", unread_count=unread,
            first_inbound_at=last_in, last_inbound_at=last_in,
            last_message_at=last_in)
        db.session.add(conv)
        db.session.flush()
        return conv

    def add_msg(conv, direction, body, when, **kw):
        m = WhatsAppMessage(
            company_id=conv.company_id, conversation_id=conv.id,
            integration_id=conv.integration_id,
            direction=direction, msg_type="text", body=body,
            status="received" if direction == "in" else "sent",
            source="webhook" if direction == "in" else "manual",
            created_at=when, **kw)
        db.session.add(m)
        db.session.flush()
        conv.last_message_at = when
        return m

    conv_open = make_conv(a, integ_a, "966511111111", rep,
                          inbound_hours_ago=1, unread=2, lead=lead_a)
    in_open = add_msg(conv_open, "in", "ممكن تبعتلي عرض السعر؟",
                      now - timedelta(hours=1))
    conv_expired = make_conv(a, integ_a, "966522222222", owner,
                             inbound_hours_ago=30, customer=cust_a)
    in_expired = add_msg(conv_expired, "in", "عاوزة أجدد الاشتراك",
                         now - timedelta(hours=30))
    conv_answered = make_conv(a, integ_a, "966533333333", rep,
                              inbound_hours_ago=2,
                              profile="محمد علي")
    in_answered = add_msg(conv_answered, "in", "شكرًا لكم",
                          now - timedelta(hours=2))
    add_msg(conv_answered, "out", "العفو، تحت أمرك",
            now - timedelta(hours=1, minutes=30),
            sent_by_id=rep.id)
    conv_optout = make_conv(a, integ_a, "966544444444", owner,
                            inbound_hours_ago=1,
                            profile="عميل أوقف الرسائل")
    add_msg(conv_optout, "in", "إيقاف", now - timedelta(hours=1))
    record_opt(a.id, conv_optout.wa_id, "opt_out",
               conversation=conv_optout)
    conv_b = make_conv(b, integ_b, "966555555555", owner_b,
                       inbound_hours_ago=1, profile="عميل بيتا")
    add_msg(conv_b, "in", "رسالة شركة أخرى",
            now - timedelta(hours=1))

    def make_template(company, integration, name, status):
        t = WhatsAppTemplate(
            company_id=company.id, integration_id=integration.id,
            name=name, language="ar", category="UTILITY",
            status=status, title_ar="تذكير بالتجديد",
            usage_ar="عند انتهاء مهلة الرد الحر",
            components_json=json.dumps([
                {"type": "BODY",
                 "text": "أهلًا {{1}}، اشتراكك {{2}} قرب ينتهي."},
                {"type": "BUTTONS", "buttons": [
                    {"type": "QUICK_REPLY", "text": "أجدد الآن"},
                    {"type": "QUICK_REPLY", "text": "لاحقًا"}]},
            ], ensure_ascii=False),
            variables_json=json.dumps([
                {"index": 1, "label_ar": "اسم العميل"},
                {"index": 2, "label_ar": "رقم الاشتراك"},
            ], ensure_ascii=False))
        db.session.add(t)
        db.session.flush()
        return t

    tpl_ok = make_template(a, integ_a, "renewal_reminder", "APPROVED")
    tpl_draft = make_template(a, integ_a, "starter_draft", "DRAFT")
    tpl_b = make_template(b, integ_b, "renewal_reminder", "APPROVED")

    def make_draft(conv, inbound, body):
        dr = WhatsAppAiDraft(
            company_id=conv.company_id, conversation_id=conv.id,
            integration_id=conv.integration_id,
            inbound_message_id=inbound.id if inbound else None,
            body=body, status="draft", mode="draft")
        db.session.add(dr)
        db.session.flush()
        return dr

    draft_open = make_draft(
        conv_open, in_open,
        "أهلًا أستاذ أحمد، هبعت عرض السعر على الإيميل خلال ساعة.")
    draft_reject = make_draft(conv_answered, in_answered,
                              "مسودة ستُتجاهل")
    draft_expired = make_draft(conv_expired, in_expired,
                               "مسودة خارج النافذة")
    db.session.commit()

    base = f"/api/v1/whatsapp/conversations?company_id={a.id}"

    def conv_url(conv, suffix=""):
        return (f"/api/v1/whatsapp/conversations/{conv.id}{suffix}"
                f"?company_id={a.id}")

    def out_count(conv):
        return WhatsAppMessage.query.filter_by(
            conversation_id=conv.id, direction="out").count()

    # 1) List: company-scoped, counts, filters, search.
    r = _get(base, tok[owner.id])
    check("list 200 for owner", r.status_code == 200)
    data = _json(r)
    ids = {x["id"] for x in data["conversations"]}
    check("list shows only company A conversations",
          conv_b.id not in ids and data["total"] == 4)
    counts = data["filter_counts"]
    check("filter counts unread/mine/unanswered/window_expired",
          counts["all"] == 4 and counts["unread"] == 1
          and counts["mine"] == 2 and counts["unanswered"] == 3
          and counts["window_expired"] == 1)
    check("integration ready state reported",
          data["integration"]["ready"] is True
          and data["can_reply"] is True)

    def filtered(key, token=None):
        rr = _get(f"{base}&filter={key}", token or tok[owner.id])
        return {x["id"] for x in _json(rr)["conversations"]}

    check("filter unread", filtered("unread") == {conv_open.id})
    check("filter mine (owner)",
          filtered("mine") == {conv_expired.id, conv_optout.id})
    check("filter unanswered",
          filtered("unanswered") == {conv_open.id, conv_expired.id,
                                     conv_optout.id})
    check("filter window_expired",
          filtered("window_expired") == {conv_expired.id})
    r = _get(f"{base}&filter=nope", tok[owner.id])
    check("unknown filter refused", r.status_code == 400)
    r = _get(f"{base}&q=أحمد", tok[owner.id])
    check("search by lead name",
          {x["id"] for x in _json(r)["conversations"]}
          == {conv_open.id})
    r = _get(f"{base}&q=9665222", tok[owner.id])
    check("search by number",
          {x["id"] for x in _json(r)["conversations"]}
          == {conv_expired.id})
    row_open = next(x for x in data["conversations"]
                    if x["id"] == conv_open.id)
    check("row carries lead link, window, needs_reply, unread",
          row_open["lead"]["name"] == "أحمد الشريف"
          and row_open["window"]["open"] is True
          and row_open["needs_reply"] is True
          and row_open["unread_count"] == 2)

    # 2) Rep visibility: assigned only, everywhere.
    check("rep list is assigned-only",
          filtered("all", tok[rep.id])
          == {conv_open.id, conv_answered.id})
    r = _get(conv_url(conv_expired), tok[rep.id])
    check("rep detail of other's conversation is 404",
          r.status_code == 404)
    r = _post(conv_url(conv_expired, "/reply"), tok[rep.id],
              {"body": "رد", "confirm": True})
    check("rep reply to other's conversation is 404",
          r.status_code == 404 and not CALLS)

    # 3) Permission + plan gates; cross-tenant isolation.
    r = _get(base, tok[employee.id])
    check("employee without whatsapp permission denied list",
          r.status_code == 403)
    r = _post(conv_url(conv_open, "/reply"), tok[employee.id],
              {"body": "رد", "confirm": True})
    check("employee denied reply", r.status_code == 403)
    r = _get(f"/api/v1/whatsapp/conversations?company_id={c.id}",
             tok[owner_c.id])
    check("plan without whatsapp module denied (can_access)",
          r.status_code == 403)
    r = _get(conv_url(conv_b), tok[owner.id])
    check("cross-tenant detail is 404", r.status_code == 404)
    r = _post(conv_url(conv_b, "/reply"), tok[owner.id],
              {"body": "رد", "confirm": True})
    check("cross-tenant reply is 404, nothing sent",
          r.status_code == 404 and not CALLS)

    # 4) Detail: messages, approved templates only, draft, members.
    r = _get(conv_url(conv_open), tok[owner.id])
    check("detail 200", r.status_code == 200)
    detail = _json(r)
    check("detail has messages + lead + window open",
          len(detail["messages"]) == 1
          and detail["conversation"]["lead"]["id"] == lead_a.id
          and detail["conversation"]["window"]["open"] is True)
    check("detail templates are APPROVED only, with variables/buttons",
          [t["id"] for t in detail["templates"]] == [tpl_ok.id]
          and len(detail["templates"][0]["variables"]) == 2
          and len(detail["templates"][0]["buttons"]) == 2)
    check("detail shows pending AI draft + members",
          any(dr["id"] == draft_open.id
              and dr["status"] == "draft"
              for dr in detail["ai_drafts"])
          and len(detail["members"]) >= 3)
    db.session.refresh(conv_open)
    check("opening thread marks it read", conv_open.unread_count == 0)

    # 5) AI draft (before any manual reply: a manual
    #    staff send is a handoff that cancels pending drafts —
    #    existing whatsapp_ai behavior, same as web): human approve (edited) / reject; nothing
    #    leaves before the human decision.
    before_calls = len(CALLS)
    r = _post(conv_url(conv_open, f"/drafts/{draft_open.id}/approve"),
              tok[owner.id], {"body": "نص معدّل"})
    check("draft approve without confirm refused, nothing sent",
          r.status_code == 400
          and _json(r).get("code") == "confirmation_required"
          and len(CALLS) == before_calls)
    db.session.refresh(draft_open)
    check("draft still pending before human approval",
          draft_open.status == "draft")
    r = _post(conv_url(conv_open, f"/drafts/{draft_open.id}/approve"),
              tok[owner.id],
              {"body": "أهلًا أستاذ أحمد، عرض السعر أُرسل للإيميل.",
               "confirm": True})
    body = _json(r)
    check("edited draft approved + sent by human (mocked)",
          r.status_code == 200
          and body["draft"]["status"] == "sent"
          and body["message"]["source"] == "ai"
          and "عرض السعر أُرسل" in body["message"]["body"]
          and len(CALLS) == before_calls + 1)
    before_calls = len(CALLS)
    r = _post(conv_url(conv_answered,
                       f"/drafts/{draft_reject.id}/reject"),
              tok[owner.id], {})
    check("draft rejected/ignored, nothing sent",
          r.status_code == 200
          and _json(r)["draft"]["status"] == "rejected"
          and len(CALLS) == before_calls)
    r = _post(conv_url(conv_expired,
                       f"/drafts/{draft_expired.id}/approve"),
              tok[owner.id], {"confirm": True})
    check("draft approve outside window refused, stays pending",
          r.status_code == 422 and len(CALLS) == before_calls)
    db.session.refresh(draft_expired)
    check("expired-window draft not sent",
          draft_expired.status == "draft"
          and draft_expired.sent_message_id is None)

    # 6) Confirmation guard: no confirm, no send.
    before_out, before_calls = out_count(conv_open), len(CALLS)
    r = _post(conv_url(conv_open, "/reply"), tok[owner.id],
              {"body": "أهلًا بك"})
    body = _json(r)
    check("reply without confirm refused with summary",
          r.status_code == 400
          and body.get("code") == "confirmation_required"
          and body["summary"]["body"] == "أهلًا بك")
    check("nothing sent before confirmation",
          out_count(conv_open) == before_out
          and len(CALLS) == before_calls)

    # 7) Free reply inside the 24h window (simulated Graph).
    r = _post(conv_url(conv_open, "/reply"), tok[owner.id],
              {"body": "أهلًا بك، عرض السعر في الطريق",
               "confirm": True})
    check("reply inside window 201 sent (mocked)",
          r.status_code == 201
          and _json(r)["message"]["status"] == "sent"
          and _json(r)["message"]["source"] == "manual")
    check("exactly one simulated Graph call, text payload",
          len(CALLS) == before_calls + 1
          and CALLS[-1][1].endswith("/111/messages")
          and CALLS[-1][2]["type"] == "text")

    # 8) Outside the window: clear refusal + template suggestion.
    before_out, before_calls = out_count(conv_expired), len(CALLS)
    r = _post(conv_url(conv_expired, "/reply"), tok[owner.id],
              {"body": "رد حر متأخر", "confirm": True})
    body = _json(r)
    check("reply outside window refused 422 window_closed",
          r.status_code == 422
          and body.get("code") == "window_closed"
          and body.get("suggest_template") is True
          and "قالب" in body["error"]
          and [t["id"] for t in body["templates"]] == [tpl_ok.id])
    check("refused free reply sent nothing",
          out_count(conv_expired) == before_out
          and len(CALLS) == before_calls)

    # 9) Approved template with variables, outside the window.
    r = _post(conv_url(conv_expired, "/send-template"),
              tok[owner.id],
              {"template_id": tpl_ok.id,
               "params": ["سارة", "SUB-9"]})
    check("template without confirm refused",
          r.status_code == 400
          and _json(r).get("code") == "confirmation_required"
          and len(CALLS) == before_calls)
    r = _post(conv_url(conv_expired, "/send-template"),
              tok[owner.id],
              {"template_id": tpl_ok.id, "params": ["سارة"],
               "confirm": True})
    check("template with missing variable refused",
          r.status_code == 422 and len(CALLS) == before_calls)
    r = _post(conv_url(conv_expired, "/send-template"),
              tok[owner.id],
              {"template_id": tpl_draft.id,
               "params": ["سارة", "SUB-9"], "confirm": True})
    check("non-approved (draft) template refused",
          r.status_code == 422 and len(CALLS) == before_calls)
    r = _post(conv_url(conv_expired, "/send-template"),
              tok[owner.id],
              {"template_id": tpl_b.id,
               "params": ["سارة", "SUB-9"], "confirm": True})
    check("cross-tenant template is 404",
          r.status_code == 404 and len(CALLS) == before_calls)
    r = _post(conv_url(conv_expired, "/send-template"),
              tok[owner.id],
              {"template_id": tpl_ok.id,
               "params": ["سارة", "SUB-9"], "confirm": True})
    body = _json(r)
    check("approved template sent outside window (mocked)",
          r.status_code == 201
          and body["message"]["msg_type"] == "template"
          and "سارة" in body["message"]["body"]
          and "SUB-9" in body["message"]["body"])
    check("template Graph payload carries variables",
          CALLS[-1][2]["type"] == "template"
          and CALLS[-1][2]["template"]["name"] == "renewal_reminder")

    # 10) Assignment + internal note.
    r = _post(conv_url(conv_answered, "/assign"), tok[owner.id],
              {"assigned_to_id": owner.id})
    check("assign to company member",
          r.status_code == 200
          and _json(r)["conversation"]["assigned_to_id"] == owner.id)
    r = _post(conv_url(conv_answered, "/assign"), tok[owner.id],
              {"assigned_to_id": owner_b.id})
    check("assign to non-member refused", r.status_code == 422)
    before_calls = len(CALLS)
    r = _post(conv_url(conv_open, "/notes"), tok[owner.id],
              {"body": "العميل حساس للسعر، ركّز على القيمة"})
    check("internal note created 201", r.status_code == 201)
    r = _get(conv_url(conv_open), tok[owner.id])
    detail = _json(r)
    check("note visible internally, never a customer message",
          any("حساس للسعر" in n["body"] for n in detail["notes"])
          and all("حساس للسعر" not in (m["body"] or "")
                  for m in detail["messages"])
          and len(CALLS) == before_calls)

    # 11) Opt-out: send guard refuses even inside the window.
    before_calls = len(CALLS)
    r = _post(conv_url(conv_optout, "/reply"), tok[owner.id],
              {"body": "عرض جديد", "confirm": True})
    check("opted-out customer reply refused",
          r.status_code == 422
          and "إيقاف الرسائل" in _json(r)["error"]
          and len(CALLS) == before_calls)

    # 12) Before a real number is linked: honest guided state.
    r = _get(f"/api/v1/whatsapp/conversations?company_id={d.id}",
             tok[owner_d.id])
    body = _json(r)
    check("not-connected company: empty + guided integration state",
          r.status_code == 200 and body["total"] == 0
          and body["integration"]["connected"] is False
          and "اربط رقم" in body["integration"]["label_ar"])

    # 12b) Send with no linked number: guided refusal, no crash.
    conv_d = WhatsAppConversation(
        company_id=d.id, wa_id="966566666666",
        profile_name="عميل بلا رقم مربوط", status="open",
        last_inbound_at=datetime.utcnow(),
        last_message_at=datetime.utcnow())
    db.session.add(conv_d)
    db.session.commit()
    before_calls = len(CALLS)
    r = _post(f"/api/v1/whatsapp/conversations/{conv_d.id}/reply"
              f"?company_id={d.id}", tok[owner_d.id],
              {"body": "رد", "confirm": True})
    check("send before linking a number refused guided 422",
          r.status_code == 422
          and _json(r).get("code") == "not_connected"
          and len(CALLS) == before_calls)

    # 13) No real sends: every Graph call was the simulation.
    check("all sends were simulated Graph calls only",
          len(CALLS) == 3
          and all(url.endswith("/messages")
                  for _m, url, _p in CALLS))

    # 14) Mobile static surface.
    live = "\n".join(
        p.read_text() for p in (ROOT / "mobile/lib").rglob("*.dart")
        if "features_new" not in str(p))
    wa_dart = (ROOT / "mobile/lib/features/whatsapp/"
               "whatsapp_screen.dart").read_text()
    repo_dart = (ROOT / "mobile/lib/data/"
                 "whatsapp_repository.dart").read_text()
    check("real whatsapp routes wired",
          "'/whatsapp'" in live and "'/whatsapp/:id'" in live
          and "WhatsAppScreen" in live
          and "WhatsAppConversationScreen" in live)
    check("prototype chips + window/draft labels present",
          all(label in wa_dart for label in (
              "غير مقروءة", "مسندة لي", "بلا رد", "منتهية النافذة",
              "مسودة رد مقترحة", "إرسال الرد", "تعديل", "تجاهل",
              "تأكيد الإرسال", "إرسال قالب معتمد",
              "ملاحظات داخلية", "المسؤول عن المحادثة",
              "رقم واتساب غير مربوط بعد")))
    check("repository sends explicit confirm on every send",
          repo_dart.count("'confirm': true") >= 3
          and "/api/v1/whatsapp/conversations" in repo_dart)
    check("developer footer link verbatim",
          "تطوير " in live and "منصتي" in live
          and "https://manasety.ai/business?utm_source=Marsoudapp"
          in live)
    emoji = [ch for ch in wa_dart + repo_dart if ord(ch) >= 0x1F300]
    check("no emoji icons in whatsapp surface", not emoji)
    check("guided whatsapp placeholder removed",
          "صندوق الموبايل في الدفعة التالية" not in live)

    print(f"\n{N[0]} checks, {len(FAILURES)} failures")
    if FAILURES:
        print("FAILED:", *FAILURES, sep="\n - ")
        sys.exit(1)
