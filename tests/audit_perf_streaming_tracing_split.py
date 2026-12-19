#!/usr/bin/env python3
"""MARSOUD-PERF-STREAMING-01 / TRACING-01 / SPLIT-01
(Abdelhamid 2026-12-19) audit — batches 6, 7, 8 of the 31-point
performance checklist (points 13, 18, 22), plus the documented
infra decisions of batches 5/9/10 (Redis/Brotli/load balancer).

All provider traffic is simulated locally: no real keys, no
spend, no external sends. A write-tool proposal must surface
only in the completed turn, never execute from a delta.
"""
import os
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-perf-stream-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ["MARSOUD_JOB_WORKER"] = "0"
os.environ.pop("SMTP_HOST", None)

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


class FakeStreamProvider:
    """Simulated provider: 3 deltas 50ms apart, then a final
    turn carrying a write-tool proposal request."""
    provider_key = "fake"

    def stream_turn(self, *, system, messages, tools, model,
                    max_tokens=4096, timeout=None):
        for piece in ("أهلًا ", "بك، ", "هذا رد متدفق."):
            time.sleep(0.05)
            yield {"type": "delta", "text": piece}
        yield {"type": "final", "result": {
            "text": "أهلًا بك، هذا رد متدفق.",
            "tool_uses": [{"id": "t1", "name": "write_thing",
                           "input": {"amount": 5}}],
            "stop_reason": "tool_use",
            "assistant_blocks": [
                {"type": "text", "text": "أهلًا بك، هذا رد متدفق."},
                {"type": "tool_use", "id": "t1",
                 "name": "write_thing", "input": {"amount": 5}}],
        }, "usage": {"input_tokens": 3, "output_tokens": 7}}

    def run_turn(self, **kw):  # pragma: no cover - must not run
        raise AssertionError("streaming path used run_turn")


class FakeFinalProvider(FakeStreamProvider):
    def stream_turn(self, *, system, messages, tools, model,
                    max_tokens=4096, timeout=None):
        yield {"type": "delta", "text": "رد نهائي"}
        yield {"type": "final", "result": {
            "text": "رد نهائي", "tool_uses": [],
            "stop_reason": "end_turn",
            "assistant_blocks": [{"type": "text",
                                  "text": "رد نهائي"}],
        }, "usage": {"input_tokens": 1, "output_tokens": 2}}


with app.app_context():
    db.create_all()
    from app.agent.base import run_agent_turn, AgentCancelled
    from app.services.ai_providers import (
        AiProvider, AnthropicProvider, DeepseekProvider)

    persona = {"key": "fake", "system_prompt": "x", "model": "m"}
    executed = []

    def execute_tool(name, args, company_id, user_id):
        executed.append(name)
        # Proposal short-circuit shape: confirmation required,
        # nothing executed (mirrors agent_safety).
        return {"requires_confirmation": True,
                "proposal_id": "p1", "summary_ar": "تأكيد؟"}

    # 1) Streaming: deltas arrive before completion, TTFT << total,
    #    proposal only in trace after final, tool "execution" is
    #    the proposal gate only.
    deltas, stamps = [], []
    t0 = time.perf_counter()
    reply, _msgs, trace = run_agent_turn(
        messages=[{"role": "user", "content": "hi"}],
        company_id=None, user_id=None, persona=persona,
        provider=FakeStreamProvider(), tools=[],
        execute_tool_fn=execute_tool, max_iters=1,
        on_text_delta=lambda t: (deltas.append(t),
                                 stamps.append(
                                     time.perf_counter() - t0)))
    total = time.perf_counter() - t0
    summary = trace[-1]["summary"]
    print(f"TTFT={stamps[0]*1000:.0f}ms total={total*1000:.0f}ms "
          f"summary_first_token_ms={summary['first_token_ms']}")
    check("deltas streamed in order",
          deltas == ["أهلًا ", "بك، ", "هذا رد متدفق."])
    check("first token well before turn end (TTFT measured)",
          stamps[0] < total * 0.6
          and summary["first_token_ms"] is not None)
    # final_text resets after a tool iteration by design (the
    # next provider turn writes the visible reply); the streamed
    # deltas already carried this iteration's text to the UI.
    check("tool iteration text reached UI via deltas",
          "".join(deltas) == "أهلًا بك، هذا رد متدفق.")
    db.session.rollback()
    check("proposal surfaces only via completed turn trace",
          trace[0]["result"]["requires_confirmation"] is True
          and executed == ["write_thing"])

    # 2) Cancel between deltas: no tool runs afterwards.
    executed.clear()
    cancel = threading.Event()
    seen = []

    def cancelling_delta(t):
        seen.append(t)
        cancel.set()

    try:
        run_agent_turn(
            messages=[{"role": "user", "content": "hi"}],
            company_id=None, user_id=None, persona=persona,
            provider=FakeStreamProvider(), tools=[],
            execute_tool_fn=execute_tool, max_iters=1,
            on_text_delta=cancelling_delta, cancel_event=cancel)
        cancelled = False
    except AgentCancelled:
        cancelled = True
    check("cancel stops turn, no tool executed",
          cancelled and executed == [] and len(seen) == 1)

    # 3) Deadline: slow provider aborted by deadline.
    try:
        run_agent_turn(
            messages=[{"role": "user", "content": "hi"}],
            company_id=None, user_id=None, persona=persona,
            provider=FakeStreamProvider(), tools=[],
            execute_tool_fn=execute_tool, max_iters=1,
            on_text_delta=lambda t: None, deadline_seconds=0.01)
        timed_out = False
    except AgentCancelled:
        timed_out = True
    check("deadline aborts slow turn", timed_out)

    # 4) Non-streaming fallback provider (base class): one delta.
    class LegacyProvider(AiProvider):
        provider_key = "legacy"

        def run_turn(self, **kw):
            return ({"text": "كامل", "tool_uses": [],
                     "stop_reason": "end_turn",
                     "assistant_blocks": [
                         {"type": "text", "text": "كامل"}]},
                    {"input_tokens": 1, "output_tokens": 1})

    events = list(LegacyProvider().stream_turn(
        system="s", messages=[], tools=[], model="m"))
    check("legacy provider falls back to single delta + final",
          [e["type"] for e in events] == ["delta", "final"]
          and events[0]["text"] == "كامل")

    # 5) DeepSeek/OpenAI stream accumulation incl. tool fragments.
    ds = DeepseekProvider.__new__(DeepseekProvider)
    ds._client = SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=lambda **kw: iter([
            SimpleNamespace(choices=[SimpleNamespace(
                finish_reason=None, delta=SimpleNamespace(
                    content="مر", tool_calls=None))], usage=None),
            SimpleNamespace(choices=[SimpleNamespace(
                finish_reason=None, delta=SimpleNamespace(
                    content="حبا", tool_calls=[SimpleNamespace(
                        index=0, id="c1", function=SimpleNamespace(
                            name="write_thing",
                            arguments='{"am'))]))], usage=None),
            SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="tool_calls", delta=SimpleNamespace(
                    content=None, tool_calls=[SimpleNamespace(
                        index=0, id=None, function=SimpleNamespace(
                            name=None, arguments='ount": 5}'))]))],
                usage=None),
            SimpleNamespace(choices=[], usage=SimpleNamespace(
                prompt_tokens=10, completion_tokens=4)),
        ]))))
    events = list(ds.stream_turn(system="s", messages=[
        {"role": "user", "content": "hi"}], tools=[], model="m"))
    final = events[-1]
    check("deepseek deltas + tool fragments accumulated",
          [e.get("text") for e in events[:-1]] == ["مر", "حبا"]
          and final["result"]["text"] == "مرحبا"
          and final["result"]["tool_uses"][0]["input"]
          == {"amount": 5}
          and final["usage"] == {"input_tokens": 10,
                                 "output_tokens": 4})

    # 6) Anthropic stream normalization with a fake client.
    an = AnthropicProvider.__new__(AnthropicProvider)

    class _FakeStream:
        text_stream = iter(["أه", "لًا"])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="أهلًا")],
                stop_reason="end_turn",
                usage=SimpleNamespace(input_tokens=2,
                                      output_tokens=3))

    an._client = SimpleNamespace(messages=SimpleNamespace(
        stream=lambda **kw: _FakeStream()))
    events = list(an.stream_turn(system="s", messages=[],
                                 tools=[], model="m"))
    check("anthropic deltas + final normalized",
          [e.get("text") for e in events[:-1]] == ["أه", "لًا"]
          and events[-1]["result"]["text"] == "أهلًا"
          and events[-1]["usage"]["output_tokens"] == 3)

    # 7) SSE helper end-to-end (meta/delta/done, done = old JSON).
    from app.routes.agent import _sse_chat_response
    from flask import g
    with app.test_request_context("/agent/chat", method="POST"):
        g.request_id = "audit-rid-1234"
        resp = _sse_chat_response(
            lambda on_delta, cancel: (
                on_delta("جزء"), {"reply": "جزء كامل",
                                  "proposals": []})[1],
            company_id=None)
        body = resp.get_data(as_text=True)
    check("SSE meta/delta/done framing",
          "event: meta" in body and "event: delta" in body
          and "event: done" in body and "جزء كامل" in body
          and resp.mimetype == "text/event-stream"
          and resp.headers.get("X-Accel-Buffering") == "no")

    # 8) Tracing headers: minted, honoured, hostile rejected,
    #    traceparent continued, ring carries no query/secrets.
    from app.services import tracing
    tracing.clear_traces()
    client = app.test_client()
    r = client.get("/login?secret=xyz")
    rid = r.headers.get("X-Request-Id", "")
    tp = r.headers.get("traceparent", "")
    check("request-id + traceparent + Server-Timing on response",
          len(rid) == 16 and tp.startswith("00-")
          and "app;dur=" in (r.headers.get("Server-Timing") or ""))
    r2 = client.get("/login", headers={
        "X-Request-Id": "support-case-42",
        "traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"})
    check("inbound request-id honoured, trace continued",
          r2.headers.get("X-Request-Id") == "support-case-42"
          and r2.headers.get("traceparent", "").split("-")[1]
          == "a" * 32)
    r3 = client.get("/login", headers={
        "X-Request-Id": "bad id/with spaces!"})
    check("hostile request-id rejected and reminted",
          r3.headers.get("X-Request-Id") not in (
              None, "bad id/with spaces!"))
    rows = tracing.recent_traces()
    check("trace ring: generalised route, no query string",
          rows and all("secret" not in str(x) for x in rows)
          and any(x["route"] == "/login" for x in rows))

    # 9) Superadmin perf page shows tracing section.
    from app.models import User
    from app.services.legal import get_terms_version
    admin = User(email="perfstream-admin@x.test", full_name="admin",
                 is_active=True, is_superadmin=True,
                 email_verified_at=datetime.utcnow(),
                 terms_version=get_terms_version(),
                 terms_accepted_at=datetime.utcnow())
    admin.set_password("x-password-123")
    db.session.add(admin)
    db.session.commit()
    for k in ("_login_user", "active_company", "user_companies"):
        g.pop(k, None)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["_user_id"] = str(admin.id)
        sess["_fresh"] = True
    r = c.get("/admin/perf-metrics")
    body = r.data.decode("utf-8", "ignore")
    check("superadmin page: tracing section + recent traces",
          r.status_code == 200 and "تتبع الطلبات" in body
          and "X-Request-Id" in body)

# 10) Code splitting (static evidence): base ships neither
#     Chart.js nor htmx; journals loads htmx itself; chart pages
#     keep their own pinned build.
base = (ROOT / "app/templates/base.html").read_text("utf-8")
journals = (ROOT / "app/templates/journals/index.html").read_text(
    "utf-8")
check("base.html: no Chart.js / htmx on every page",
      "cdn.jsdelivr.net/npm/chart.js\"></script>" not in base
      and "unpkg.com/htmx" not in base)
check("journals page loads htmx in its head block",
      "unpkg.com/htmx.org@1.9.12" in journals)
for page in ("dashboard/index.html", "tasks/index.html",
             "tasks/stats.html"):
    text = (ROOT / "app/templates" / page).read_text("utf-8")
    check(f"{page} keeps its own pinned Chart.js",
          "chart.umd.min.js" in text)
common = (ROOT / "app/static/js/agent-common.js").read_text("utf-8")
check("shared SSE client with JSON fallback + abort signal",
      "marsoudStreamChat" in common and "signal: opts.signal" in common
      and "opts.signal" in common
      and "text/event-stream" in common)
for page in ("agent/chat.html", "agent/insights.html",
             "agent/guide.html"):
    text = (ROOT / "app/templates" / page).read_text("utf-8")
    check(f"{page} streams with stop button",
          "marsoudStreamChat" in text and "إيقاف الرد" in text)
check("guide FAB in base.html streams too",
      "stream: true" in base and "event === 'delta'" in base)

# 11) Infra decisions documented (batches 5/9/10), nothing applied.
doc = (ROOT / "docs/perf-infra-decisions.md").read_text("utf-8")
check("Redis decision + revisit conditions documented",
      "لا يُضاف الآن" in doc and "شروط إعادة النظر" in doc)
check("Brotli custom-image plan + rollback documented",
      "ngx_brotli" in doc and "الرجوع" in doc)
check("load balancer options + when-it-pays documented",
      "Load Balancer" in doc and "متى يستحق" in doc)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} checks passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
