#!/usr/bin/env python3
"""MARSOUD-MOBILE-AGENTS-01 (Abdelhamid 2026-12-17) audit —
batch 5: the three distinct Marsoud agents on mobile.

فهيم أفندي (accountant, agent.use/agent.write), عبدالغفور
البرعي (insights analyst, insights.use, read-only) and
ابن الشركة (guide, agent.use via agent_guide_index) are never
conflated: separate conversations per agent_type, separate
permissions, separate personas. The mobile API is a thin JSON
surface over the SAME web machinery (run_agent / run_agent_turn /
run_guide_turn, agent_conversations, agent_safety proposals with
daily write cap + 24h expiry, shared monthly token quota),
company-isolated and can_access-gated (permission + plan) per
agent. A proposed financial/external action never executes from
chat: execute requires agent.write AND explicit confirm:true.

NO REAL AI CALLS: both provider classes are replaced with a
scripted fake; urlopen/SMTP raise. Throwaway SQLite DB.
"""
import json
import os
import smtplib
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-mobile-agents-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ.pop("SMTP_HOST", None)
for _k in ("ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY",
           "DEEPSEEK_API_KEY_ACCOUNTANT"):
    os.environ.pop(_k, None)

from app import create_app, db  # noqa: E402

app = create_app()
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SMTP_HOST"] = None

FAILURES = []
N = [0]


def check(label, cond):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def _get(path, token):
    return app.test_client().get(
        path, headers={"Authorization": f"Bearer {token}"})


def _post(path, token, body=None):
    return app.test_client().post(
        path, json=body or {},
        headers={"Authorization": f"Bearer {token}"})


def _json(r):
    return json.loads(r.data.decode("utf-8"))


def _no_network(*args, **kwargs):
    raise AssertionError("real network/SMTP attempt in audit")


urllib.request.urlopen = _no_network
smtplib.SMTP = _no_network
smtplib.SMTP_SSL = _no_network


class FakeProvider:
    """Scripted AI provider — the ONLY provider in this audit.
    Persona is detected from the system prompt so a conflated
    agent (wrong persona/tools) fails loudly."""
    provider_key = "fake"
    calls = []
    debit_account_id = None
    credit_account_id = None
    owner_id = None

    def __init__(self, *args, **kwargs):
        pass

    def run_turn(self, *, system, messages, tools, model,
                 max_tokens=4096):
        if "أنت «عبدالغفور البرعي»" in system:
            persona = "insights"
        elif "أنت «ابن الشركة»" in system:
            persona = "guide"
        elif "أنت «فهيم أفندي»" in system:
            persona = "accountant"
        else:
            persona = "unknown"
        FakeProvider.calls.append(persona)
        tool_names = [t.get("name") for t in (tools or [])]
        last_user = ""
        has_tool_result = False
        for m in messages:
            content = m.get("content")
            if isinstance(content, str) and m.get("role") == "user":
                last_user = content
            if isinstance(content, list):
                for block in content:
                    if (isinstance(block, dict)
                            and block.get("type") == "tool_result"):
                        has_tool_result = True
        usage = {"input_tokens": 10, "output_tokens": 5}
        if has_tool_result:
            text = {
                "accountant": "جهّزت القيد كاقتراح — راجعه واضغط "
                              "«تأكيد ونفّذ» عشان يترحّل.",
                "insights": "الخلاصة: الأرقام مستقرة.\n"
                            "الإجراء المقترح: لا يوجد إجراء مطلوب",
                "guide": "جهّزت المهمة كاقتراح — أكّدها من البطاقة "
                         "عشان تتسجّل.",
            }.get(persona, "رد")
            return ({"text": text, "tool_uses": [],
                     "stop_reason": "end_turn",
                     "assistant_blocks": [
                         {"type": "text", "text": text}]}, usage)
        if persona == "accountant" and "قيد" in last_user:
            assert "create_journal_entry" in tool_names
            args = {
                "description": "قيد اختبار وكلاء الموبايل",
                "lines": [
                    {"account_id": FakeProvider.debit_account_id,
                     "debit": 100, "credit": 0},
                    {"account_id": FakeProvider.credit_account_id,
                     "debit": 0, "credit": 100},
                ],
            }
            return ({"text": "", "stop_reason": "tool_use",
                     "tool_uses": [{"id": "t1",
                                    "name": "create_journal_entry",
                                    "input": args}],
                     "assistant_blocks": [
                         {"type": "tool_use", "id": "t1",
                          "name": "create_journal_entry",
                          "input": args}]}, usage)
        if persona == "guide" and "مهمة" in last_user:
            assert "create_tasks" in tool_names
            args = {"tasks": [{
                "title": "مهمة من ابن الشركة",
                "assignee_ids": [FakeProvider.owner_id],
            }]}
            return ({"text": "", "stop_reason": "tool_use",
                     "tool_uses": [{"id": "t2",
                                    "name": "create_tasks",
                                    "input": args}],
                     "assistant_blocks": [
                         {"type": "tool_use", "id": "t2",
                          "name": "create_tasks",
                          "input": args}]}, usage)
        text = {
            "accountant": "أنا فهيم أفندي، محاسبك. الدفاتر جاهزة "
                          "لأي سؤال عن القيود والأرصدة.",
            "insights": "الخلاصة: بص يا سيدي، الأرقام ما بتكدبش.\n"
                        "الإجراء المقترح: راجع التحصيل أسبوعيًا",
            "guide": "أنا ابن الشركة. شاشة الفواتير من هنا: "
                     "[شاشة الفواتير](/invoices) ولو عاوز "
                     "الخزينة: [الخزينة](/treasury)",
        }.get(persona, "وكيل غير معروف")
        return ({"text": text, "tool_uses": [],
                 "stop_reason": "end_turn",
                 "assistant_blocks": [
                     {"type": "text", "text": text}]}, usage)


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

    # Replace EVERY real provider class with the fake before any
    # chat call — no real AI call can happen in this audit.
    import app.agent.accountant as _acc_mod
    import app.services.ai_providers as _prov_mod
    _acc_mod.AnthropicProvider = FakeProvider
    _acc_mod.DeepseekProvider = FakeProvider
    _prov_mod.AnthropicProvider = FakeProvider
    _prov_mod.DeepseekProvider = FakeProvider

    from app.models import (
        Account, AgentConversation, AgentMessage, AgentProposal,
        Company, ENF_BLOCK, Plan, PROPOSAL_CANCELLED,
        PROPOSAL_EXECUTED, PROPOSAL_PENDING,
        QUOTA_AI_TOKENS_MONTH, Quota, Task, User, user_companies,
    )
    from app.models.journal import JournalEntry
    from app.services.api_tokens import generate_token
    from app.services.legal import get_terms_version
    from app.services.roles import set_membership_role
    from app.services.roles_seed import ensure_roles_ready_for_company
    from app.services.seed_coa import seed_default_coa

    plan = Plan(code="__mobag__", name="P", name_ar="P",
                allowed_subitems=None)
    plan.set_modules(["agent", "insights", "accounting", "crm",
                      "settings"])
    plan_min = Plan(code="__mobag_min__", name="P2", name_ar="P2",
                    allowed_subitems=None)
    plan_min.set_modules(["crm", "settings"])
    db.session.add_all([plan, plan_min])
    db.session.flush()
    quota_row = Quota(plan_id=plan.id,
                      quota_type=QUOTA_AI_TOKENS_MONTH,
                      included_amount=100000,
                      enforcement_mode=ENF_BLOCK)
    db.session.add(quota_row)
    db.session.commit()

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
        db.session.commit()
        set_membership_role(u.id, company_id, role)
        return u

    a = make_company("__MOBAG_A__", "mobaga", plan)
    b = make_company("__MOBAG_B__", "mobagb", plan)
    c = make_company("__MOBAG_C__", "mobagc", plan_min)
    owner = make_user("mobag-owner@x.test", a.id, "owner")
    hr = make_user("mobag-hr@x.test", a.id, "hr_manager")
    member = make_user("mobag-member@x.test", a.id, "team_member")
    owner_b = make_user("mobag-ownerb@x.test", b.id, "owner")
    owner_c = make_user("mobag-ownerc@x.test", c.id, "owner")
    db.session.commit()
    tok = {u.id: generate_token(u, "audit")[0] for u in (
        owner, hr, member, owner_b, owner_c)}
    base_a = f"company_id={a.id}"
    base_b = f"company_id={b.id}"
    base_c = f"company_id={c.id}"

    seed_default_coa(a.id)
    seed_default_coa(b.id)
    accounts = (Account.query.filter_by(company_id=a.id)
                .order_by(Account.id).all())
    parent_ids = {x.parent_id for x in accounts if x.parent_id}
    leaves = [x for x in accounts if x.id not in parent_ids]
    check("seeded chart of accounts for journal proposal",
          len(leaves) >= 2)
    FakeProvider.debit_account_id = leaves[0].id
    FakeProvider.credit_account_id = leaves[1].id
    FakeProvider.owner_id = owner.id

    # ── 1) List: three distinct agents + status ───────────────
    r = _get(f"/api/v1/agents?{base_a}", tok[owner.id])
    body = _json(r)
    agents = {x["key"]: x for x in body["agents"]}
    check("owner lists exactly the three agents",
          r.status_code == 200 and set(agents) == {
              "accountant", "insights", "guide"})
    check("agents are distinct people with distinct roles",
          agents["accountant"]["name_ar"] == "فهيم أفندي"
          and agents["insights"]["name_ar"] == "عبدالغفور البرعي"
          and agents["guide"]["name_ar"] == "ابن الشركة"
          and agents["accountant"]["role_ar"] == "محاسبك"
          and agents["insights"]["role_ar"] == "محللك"
          and agents["guide"]["role_ar"] == "دليلك")
    check("owner: all allowed, insights read-only, write flags",
          all(x["allowed"] for x in agents.values())
          and agents["insights"]["read_only"] is True
          and agents["insights"]["can_write"] is False
          and agents["accountant"]["can_write"] is True
          and agents["guide"]["can_write"] is True)
    check("quota status present and not exhausted",
          body["quota"]["limit_tokens"] == 100000
          and body["quota"]["exhausted"] is False)

    # ── 2) Permission distinction per agent ───────────────────
    r = _get(f"/api/v1/agents?{base_a}", tok[hr.id])
    hr_agents = {x["key"]: x for x in _json(r)["agents"]}
    check("hr_manager: insights only (no agent.use)",
          hr_agents["insights"]["allowed"] is True
          and hr_agents["accountant"]["allowed"] is False
          and hr_agents["guide"]["allowed"] is False)
    r = _post(f"/api/v1/agents/accountant/chat?{base_a}",
              tok[hr.id], {"message": "سلام"})
    check("hr_manager accountant chat denied 403",
          r.status_code == 403)
    r = _get(f"/api/v1/agents?{base_a}", tok[member.id])
    member_agents = {x["key"]: x for x in _json(r)["agents"]}
    check("team_member: no agent allowed",
          not any(x["allowed"] for x in member_agents.values()))
    r = _post(f"/api/v1/agents/guide/chat?{base_a}",
              tok[member.id], {"message": "سلام"})
    check("team_member guide chat denied 403 (can_access gate)",
          r.status_code == 403)

    # ── 3) Plan gating: company C plan has no agent modules ───
    r = _get(f"/api/v1/agents?{base_c}", tok[owner_c.id])
    c_agents = {x["key"]: x for x in _json(r)["agents"]}
    check("plan without agent/insights modules: all denied",
          not any(x["allowed"] for x in c_agents.values()))
    r = _post(f"/api/v1/agents/insights/chat?{base_c}",
              tok[owner_c.id], {"message": "حلّل"})
    check("plan-gated insights chat denied 403",
          r.status_code == 403)

    # ── 4) Chat per agent (fake provider only) ────────────────
    r = _post(f"/api/v1/agents/accountant/chat?{base_a}",
              tok[owner.id], {"message": "إزيك يا فهيم؟"})
    body = _json(r)
    check("accountant chat replies as فهيم أفندي",
          r.status_code == 200
          and "فهيم أفندي" in body["reply"]
          and body["agent"] == "accountant")
    acc_conv = body["conversation"]["id"]
    r = _post(f"/api/v1/agents/insights/chat?{base_a}",
              tok[owner.id], {"message": "حلّل الأداء"})
    body = _json(r)
    check("insights chat replies as the analyst, no proposals",
          r.status_code == 200 and "الخلاصة" in body["reply"]
          and body["pending_proposals"] == [])
    ins_conv = body["conversation"]["id"]
    r = _post(f"/api/v1/agents/guide/chat?{base_a}",
              tok[owner.id],
              {"message": "فين شاشة الفواتير؟"})
    body = _json(r)
    links = {x["web_path"]: x for x in body["screen_links"]}
    check("guide chat replies as ابن الشركة with screen links",
          r.status_code == 200 and "ابن الشركة" in body["reply"]
          and links["/invoices"]["mobile_route"] == "/invoices"
          and links["/treasury"]["mobile_route"] is None)
    guide_conv = body["conversation"]["id"]
    check("three separate conversations, one per agent_type",
          len({acc_conv, ins_conv, guide_conv}) == 3
          and AgentConversation.query.filter_by(
              company_id=a.id, user_id=owner.id).count() == 3
          and {c.agent_type for c in AgentConversation.query
               .filter_by(company_id=a.id,
                          user_id=owner.id).all()}
          == {"accountant", "insights", "guide"})
    check("fake provider saw the three distinct personas",
          FakeProvider.calls[:3] == ["accountant", "insights",
                                     "guide"])

    # History isolation: accountant conversation must not open
    # under insights, nor for another user/company.
    r = _get(f"/api/v1/agents/insights/conversations/"
             f"{acc_conv}?{base_a}", tok[owner.id])
    check("accountant conversation not visible as insights",
          r.status_code == 404)
    r = _get(f"/api/v1/agents/accountant/conversations/"
             f"{acc_conv}?{base_a}", tok[hr.id])
    check("other user cannot open owner's conversation",
          r.status_code in (403, 404))
    r = _get(f"/api/v1/agents/accountant/conversations/"
             f"{acc_conv}?{base_b}", tok[owner_b.id])
    check("other company cannot open conversation (isolation)",
          r.status_code == 404)
    r = _get(f"/api/v1/agents/accountant/conversations/"
             f"{acc_conv}?{base_a}", tok[owner.id])
    msgs = _json(r)["messages"]
    check("history returns user+assistant messages",
          r.status_code == 200 and len(msgs) == 2
          and msgs[0]["role"] == "user"
          and msgs[1]["role"] == "assistant")

    # ── 5) Financial proposal: never executes without confirm ─
    entries_before = JournalEntry.query.filter_by(
        company_id=a.id).count()
    r = _post(f"/api/v1/agents/accountant/chat?{base_a}",
              tok[owner.id],
              {"message": "اعمل قيد بمبلغ 100",
               "conversation_id": acc_conv})
    body = _json(r)
    props = body["pending_proposals"]
    check("journal request becomes a pending proposal only",
          r.status_code == 200 and len(props) == 1
          and props[0]["tool"] == "create_journal_entry"
          and props[0]["is_financial"] is True
          and JournalEntry.query.filter_by(
              company_id=a.id).count() == entries_before)
    pid = props[0]["id"]
    r = _post(f"/api/v1/agents/accountant/proposals/{pid}/"
              f"execute?{base_a}", tok[owner.id], {})
    check("execute without confirm refused 400, nothing posted",
          r.status_code == 400
          and _json(r)["code"] == "confirmation_required"
          and JournalEntry.query.filter_by(
              company_id=a.id).count() == entries_before
          and AgentProposal.query.filter_by(
              status=PROPOSAL_PENDING).count() == 1)
    r = _post(f"/api/v1/agents/insights/proposals/{pid}/"
              f"execute?{base_a}", tok[owner.id],
              {"confirm": True})
    check("insights cannot execute proposals (read-only)",
          r.status_code == 422
          and JournalEntry.query.filter_by(
              company_id=a.id).count() == entries_before)
    r = _post(f"/api/v1/agents/accountant/proposals/{pid}/"
              f"execute?{base_b}", tok[owner_b.id],
              {"confirm": True})
    check("other company cannot execute proposal (isolation)",
          r.status_code == 404
          and JournalEntry.query.filter_by(
              company_id=a.id).count() == entries_before)
    r = _post(f"/api/v1/agents/accountant/proposals/{pid}/"
              f"execute?{base_a}", tok[owner.id],
              {"confirm": True})
    check("confirmed execute posts exactly one journal entry",
          r.status_code == 200
          and JournalEntry.query.filter_by(
              company_id=a.id).count() == entries_before + 1
          and AgentProposal.query.filter_by(
              status=PROPOSAL_EXECUTED).count() == 1)
    r = _post(f"/api/v1/agents/accountant/proposals/{pid}/"
              f"execute?{base_a}", tok[owner.id],
              {"confirm": True})
    check("re-execute is refused, no double posting",
          r.status_code == 400
          and JournalEntry.query.filter_by(
              company_id=a.id).count() == entries_before + 1)

    # ── 6) Guide task proposal + cancel ───────────────────────
    tasks_before = Task.query.filter_by(company_id=a.id).count()
    r = _post(f"/api/v1/agents/guide/chat?{base_a}",
              tok[owner.id],
              {"message": "اعمل مهمة متابعة",
               "conversation_id": guide_conv})
    props = _json(r)["pending_proposals"]
    check("guide task request becomes pending proposal",
          r.status_code == 200 and len(props) == 1
          and props[0]["tool"] == "create_tasks"
          and Task.query.filter_by(
              company_id=a.id).count() == tasks_before)
    r = _post(f"/api/v1/agents/guide/proposals/"
              f"{props[0]['id']}/cancel?{base_a}",
              tok[owner.id], {})
    check("cancel proposal: cancelled, no task created",
          r.status_code == 200
          and AgentProposal.query.filter_by(
              status=PROPOSAL_CANCELLED).count() == 1
          and Task.query.filter_by(
              company_id=a.id).count() == tasks_before)

    # ── 7) Guide floating-button preference (shared with web) ─
    r = _post(f"/api/v1/agents/guide/fab-preference?{base_a}",
              tok[owner.id], {"hidden": True})
    db.session.expire_all()
    check("hide guide FAB persists on the user (web-shared)",
          r.status_code == 200
          and db.session.get(User, owner.id)
          .ai_guide_fab_hidden is True)
    r = _get(f"/api/v1/agents?{base_a}", tok[owner.id])
    guide_brief = {x["key"]: x
                   for x in _json(r)["agents"]}["guide"]
    check("agents list reports fab_hidden for guide only",
          guide_brief["fab_hidden"] is True)
    r = _post(f"/api/v1/agents/guide/fab-preference?{base_a}",
              tok[owner.id], {"hidden": False})
    db.session.expire_all()
    check("restore guide FAB from his own surface",
          r.status_code == 200
          and db.session.get(User, owner.id)
          .ai_guide_fab_hidden is False)

    # ── 8) Quota exhausted: guided 429, provider not called ───
    used = _json(_get(f"/api/v1/agents?{base_a}",
                      tok[owner.id]))["quota"]["used_tokens"]
    check("token usage was logged by the shared quota path",
          used > 0)
    quota_row.included_amount = used
    db.session.commit()
    calls_before = len(FakeProvider.calls)
    msgs_before = AgentMessage.query.filter_by(
        company_id=a.id).count()
    r = _post(f"/api/v1/agents/accountant/chat?{base_a}",
              tok[owner.id], {"message": "سؤال جديد"})
    check("exhausted quota: 429 quota_exhausted, no provider "
          "call, nothing persisted",
          r.status_code == 429
          and _json(r)["code"] == "quota_exhausted"
          and len(FakeProvider.calls) == calls_before
          and AgentMessage.query.filter_by(
              company_id=a.id).count() == msgs_before)
    r = _get(f"/api/v1/agents?{base_a}", tok[owner.id])
    check("list reports exhausted quota state",
          _json(r)["quota"]["exhausted"] is True)
    quota_row.included_amount = 100000
    db.session.commit()

    # ── 9) /me access map + unknown agent ─────────────────────
    r = _get(f"/api/v1/me?{base_a}", tok[owner.id])
    check("/me access: owner agents allowed",
          _json(r)["access"]["agents"]["allowed"] is True)
    r = _get(f"/api/v1/me?{base_a}", tok[member.id])
    check("/me access: member agents denied",
          _json(r)["access"]["agents"]["allowed"] is False)
    r = _get(f"/api/v1/agents/nope/conversations?{base_a}",
             tok[owner.id])
    check("unknown agent key 404", r.status_code == 404)

    # ── 10) Mobile static surface ─────────────────────────────
    mobile = ROOT / "mobile" / "lib"
    screen = (mobile / "features" / "agents"
              / "agents_screen.dart").read_text(encoding="utf-8")
    repo_dart = (mobile / "data"
                 / "agents_repository.dart").read_text(
                     encoding="utf-8")
    router = (mobile / "app" / "router.dart").read_text(
        encoding="utf-8")
    more = (mobile / "features" / "company"
            / "company_screens.dart").read_text(encoding="utf-8")
    env = (mobile / "app" / "env.dart").read_text(encoding="utf-8")
    check("flutter routes for agents list + chat are real",
          "'/agents'" in router and "/agents/:key" in router)
    check("repository hits the new API with confirm guard",
          "/api/v1/agents" in repo_dart
          and "'confirm': true" in repo_dart
          and "fab-preference" in repo_dart)
    check("screens: three named agents, guided states, no footer (item 17)",
          "فهيم أفندي" in screen
          and "عبدالغفور البرعي" in screen
          and "ابن الشركة" in screen
          and "حصة الذكاء انتهت" in screen
          and "غير متاح لحسابك" in screen
          and "DeveloperFooter" not in screen)
    check("more screen card opens real agents",
          "'/agents'" in more and "/module/agents" not in more)
    check("developer footer link unchanged",
          "https://manasety.ai/business?utm_source=Marsoudapp"
          in env)
    emoji = [ch for ch in screen if ord(ch) > 0x1F000]
    check("no emoji icons in agents screen", not emoji)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} checks passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
