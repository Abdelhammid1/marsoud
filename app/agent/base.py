"""MARSOUD-INSIGHTS-AGENT-01 (Batch 9 Ticket 6, 2026-08-01) —
Provider-agnostic agent loop.

Both the accountant (Anthropic) and the insights agent
(DeepSeek) go through `run_agent_turn()` with different
personas, tools, and providers. The loop is unchanged from the
old accountant.py — same iterations, same tool_use handling,
same quota-check-before-call, same usage-log-after-call.

Design notes:
- Persona goes FIRST in the system prompt so DeepSeek's
  automatic prompt-cache lands on the stable prefix.
- Company context appends below the persona so it varies
  per-tenant without breaking the cache.
- `execute_tool_fn` is injected so the accountant + insights
  can dispatch to different tool implementations without a
  global registry.
"""
from __future__ import annotations
import json
import time
from flask import current_app
from app import db


class AgentCancelled(Exception):
    """MARSOUD-PERF-STREAMING-01 — user pressed stop / client
    disconnected / deadline hit mid-turn. Raised between deltas
    and iterations; no tool runs after it, and a proposal created
    earlier in the turn still needs its explicit confirm click."""


def run_agent_turn(*, messages, company_id, user_id, persona,
                   provider, tools, execute_tool_fn,
                   company_context=None, max_iters=8,
                   on_text_delta=None, cancel_event=None,
                   deadline_seconds=None):
    """Run one user turn end-to-end.

    Args:
        messages: list of role/content dicts (agent-native
            shape, Anthropic-style even for DeepSeek — the
            DeepseekProvider translates internally).
        company_id: int, tenant id (also passed to tools).
        user_id: int, the caller (for quota + audit).
        persona: dict {system_prompt: str, model: str,
            key: str}. `key` is stored as `AiTokenUsage.model`
            hint + optional log tag.
        provider: an AiProvider instance.
        tools: list of tool schemas in Anthropic shape.
        execute_tool_fn: callable(name, args, company_id,
            user_id) → JSON-serializable result.
        company_context: extra system-prompt text appended
            below the persona (per-tenant, cache-unfriendly).
        max_iters: safety cap on tool-use turns.

    Returns:
        (final_text, updated_messages, tool_trace)
    """
    system = persona["system_prompt"]
    _caller_ctx = ""
    if user_id:
        try:
            from app.models.user import User
            _u = db.session.get(User, user_id)
            if _u:
                _uname = (_u.full_name or _u.email or f"User #{user_id}").strip()
                _caller_ctx = f"المستخدم الحالي الذي يتحدث معك الآن: {_uname} (user_id={user_id})"
        except Exception:
            _caller_ctx = f"المستخدم الحالي الذي يتحدث معك الآن: user_id={user_id}"
    from datetime import date as _date
    _today = _date.today()
    _days_ar = ["الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    _date_ctx = f"تاريخ اليوم الحالي: {_today.isoformat()} ({_days_ar[_today.weekday()]})"
    _parts = [p for p in (company_context, _caller_ctx, _date_ctx) if p]
    system += "\n\nسياق الشركة والجلسة الحالية:\n" + "\n".join(_parts)
    model = persona["model"]

    tool_trace = []
    final_text = ""
    # MARSOUD-INSIGHTS-AGENT-PROFESSIONAL (2026-08-06) — timing
    # wrappers land in every trace entry so the audit / dashboard
    # can distinguish "provider was slow" from "one tool was slow"
    # from "we ran 8 tools in one turn". Also enables the
    # scripts/measure_insights_latency.py before/after harness.
    turn_start = time.perf_counter()
    provider_ms_total = 0.0
    tool_ms_total = 0.0
    provider_iters = 0
    tool_iters = 0
    first_token_ms = None
    deadline = (turn_start + deadline_seconds
                if deadline_seconds else None)

    def _check_cancelled():
        if cancel_event is not None and cancel_event.is_set():
            raise AgentCancelled("أُلغي الرد بطلبك")
        if deadline is not None and time.perf_counter() > deadline:
            raise AgentCancelled(
                "استغرق الرد وقتًا أطول من المسموح، حاول مرة أخرى")

    for _ in range(max_iters):
        _check_cancelled()
        # Quota pre-flight (kept identical to old accountant.py
        # so existing tests + prod behaviour don't drift).
        try:
            from app.services.quotas import (
                check_quota, QUOTA_AI_TOKENS_MONTH,
                QuotaBlockedError,
            )
            from app.models import Company
            _co = (db.session.get(Company, company_id)
                    if company_id else None)
            if _co:
                check_quota(_co, QUOTA_AI_TOKENS_MONTH,
                             incoming=1, user_id=user_id)
        except QuotaBlockedError:
            raise
        except Exception:
            pass

        _prov_t0 = time.perf_counter()
        if on_text_delta is not None:
            # Streaming path (MARSOUD-PERF-STREAMING-01): deltas go
            # to the UI as they arrive; tool_uses only exist in
            # the final event, so a write proposal is created —
            # and still needs its confirm click — only after the
            # provider turn completes. A provider without real
            # streaming falls back to one whole-text delta.
            result = usage = None
            remaining = (max(1.0, deadline - time.perf_counter())
                         if deadline else None)
            for event in provider.stream_turn(
                    system=system, messages=messages, tools=tools,
                    model=model, timeout=remaining):
                _check_cancelled()
                if event.get("type") == "delta":
                    if first_token_ms is None:
                        first_token_ms = round(
                            (time.perf_counter() - turn_start)
                            * 1000, 1)
                    on_text_delta(event.get("text") or "")
                elif event.get("type") == "final":
                    result, usage = event["result"], event["usage"]
            if result is None:
                raise RuntimeError(
                    "انقطع بث رد الذكاء الاصطناعي، حاول مرة أخرى")
        else:
            result, usage = provider.run_turn(
                system=system, messages=messages, tools=tools,
                model=model,
            )
        _prov_ms = (time.perf_counter() - _prov_t0) * 1000
        provider_ms_total += _prov_ms
        provider_iters += 1

        # Log actual token usage — provider_key + model land in
        # AiTokenUsage so the super-admin dashboard can split
        # accountant (anthropic) vs insights (deepseek).
        try:
            from app.services.quotas import log_ai_usage
            log_ai_usage(
                company_id=company_id, user_id=user_id,
                provider=provider.provider_key, model=model,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
            )
        except Exception:
            pass

        # Persist the assistant's blocks back into `messages` in
        # the Anthropic-native shape so subsequent iterations —
        # and the DeepseekProvider's Anthropic-→-OpenAI shim —
        # both work off the same source of truth.
        messages.append({
            "role": "assistant",
            "content": result["assistant_blocks"],
        })
        final_text += result["text"]

        if (result["stop_reason"] != "tool_use"
                or not result["tool_uses"]):
            break

        # Execute each tool and feed results back.
        tool_results = []
        for tu in result["tool_uses"]:
            _check_cancelled()
            _tool_t0 = time.perf_counter()
            try:
                data = execute_tool_fn(
                    tu["name"], tu["input"],
                    company_id, user_id)
            except Exception as e:  # noqa: BLE001
                data = {"error": str(e)[:400]}
            _tool_ms = (time.perf_counter() - _tool_t0) * 1000
            tool_ms_total += _tool_ms
            tool_iters += 1
            tool_trace.append({"tool": tu["name"],
                                "input": tu["input"],
                                "result": data,
                                "ms": round(_tool_ms, 1)})
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tu["id"],
                "content": json.dumps(data, default=str,
                                       ensure_ascii=False),
            })
        messages.append({"role": "user",
                         "content": tool_results})
        # Reset — the final assistant text should come from the
        # last iteration only.
        final_text = ""

    # Trailing summary — the UI can skip entries with "summary"
    # key; the audit + latency script read them.
    total_ms = (time.perf_counter() - turn_start) * 1000
    tool_trace.append({"summary": {
        "total_ms": round(total_ms, 1),
        "provider_ms": round(provider_ms_total, 1),
        "tool_ms": round(tool_ms_total, 1),
        "provider_iters": provider_iters,
        "tool_iters": tool_iters,
        # MARSOUD-PERF-STREAMING-01: time to first streamed token
        # (None on the non-streaming path).
        "first_token_ms": first_token_ms,
    }})
    try:
        from app.services.tracing import stage as _trace_stage
        _trace_stage("ai-provider", provider_ms_total)
        _trace_stage("ai-tools", tool_ms_total)
    except Exception:
        pass
    try:
        current_app.logger.info(
            "agent[%s co=%s user=%s] total_ms=%.0f "
            "provider_ms=%.0f tool_ms=%.0f tools=%d iters=%d",
            persona.get("key", "?"), company_id, user_id,
            total_ms, provider_ms_total, tool_ms_total,
            tool_iters, provider_iters,
        )
    except Exception:
        pass
    return final_text, messages, tool_trace


# ─── Persona registry ──────────────────────────────────────────
# MARSOUD-AGENT-DEEPSEEK-02 (2026-08-06) — the accountant used to be
# hardwired to AnthropicProvider + ANTHROPIC_MODEL from Flask config.
# A super-admin can now flip provider + model via PlatformSetting
# without a code change or a restart. Same shape the insights agent
# already uses (accountant reuses insights' knob mechanism, not the
# other way around — accountant is the higher-stakes agent so we
# want the RUNTIME rollback path available first).

_ACCOUNTANT_DEFAULT_MODEL_BY_PROVIDER = {
    "anthropic": "claude-sonnet-4-5",
    # DeepSeek's strongest reasoning model — Zyad flagged by name in
    # T2's ticket text: "أقوى موديل reasoning عند DeepSeek، مش موديل
    # الـ flash المستخدم في التحليلات". The setting-page lets the
    # operator type a different name if DeepSeek renames it.
    "deepseek": "deepseek-reasoner",
}


def get_accountant_provider_and_model():
    """Return (provider_key, model) from PlatformSetting.

    Defaults: provider = "anthropic" (no behaviour change on deploy;
    a fresh install must NOT flip to DeepSeek by accident).
    model = ANTHROPIC_MODEL from Flask config when provider is
    anthropic, else the per-provider default above.
    """
    from app.models.platform_setting import PlatformSetting

    prov_row = PlatformSetting.query.filter_by(
        key="accountant_provider").first()
    provider = (prov_row.value if prov_row else None) or "anthropic"
    if provider not in _ACCOUNTANT_DEFAULT_MODEL_BY_PROVIDER:
        # Anything the settings page could not have written — a data
        # fix, a stale value — falls back to anthropic. Safer than
        # picking whichever the string alphabetises to first.
        provider = "anthropic"

    model_row = PlatformSetting.query.filter_by(
        key="accountant_model").first()
    model = (model_row.value if model_row else None)
    if not model:
        if provider == "anthropic":
            model = current_app.config.get(
                "ANTHROPIC_MODEL",
                _ACCOUNTANT_DEFAULT_MODEL_BY_PROVIDER["anthropic"])
        else:
            model = _ACCOUNTANT_DEFAULT_MODEL_BY_PROVIDER[provider]
    return provider, model


def accountant_persona():
    """The 17-tool accountant persona. Model resolved via
    get_accountant_provider_and_model() so a super-admin flip lands
    on the NEXT turn without a restart."""
    from app.agent.prompts import SYSTEM_PROMPT
    _prov, model = get_accountant_provider_and_model()
    return {
        "key": "accountant",
        "system_prompt": SYSTEM_PROMPT,
        "model": model,
    }


def insights_persona():
    """The read-only insights persona (DeepSeek)."""
    from app.agent.insights_prompt import INSIGHTS_SYSTEM_PROMPT
    from app.models.platform_setting import PlatformSetting
    # Model override lives in PlatformSetting so a super-admin
    # can flip it without redeploying. Falls back to the
    # ticket's default.
    row = PlatformSetting.query.filter_by(
        key="insights_model").first() if PlatformSetting else None
    model = ((row.value if row else None)
             or "deepseek-v4-flash")
    return {
        "key": "insights",
        "system_prompt": INSIGHTS_SYSTEM_PROMPT,
        "model": model,
    }


def whatsapp_persona(provider_key=None):
    """MARSOUD-WHATSAPP-AI-01 (batch 4) — customer smart-reply
    persona. Tool-less by design (the caller passes tools=[]):
    it may only use the company's instructions/knowledge in
    company_context, never financial writes. Provider/model are
    PlatformSetting-tunable (whatsapp_ai_provider /
    whatsapp_ai_model); defaults follow the insights agent
    (DeepSeek flash) with the platform fallback chain."""
    from app.agent.whatsapp_prompt import WHATSAPP_SYSTEM_PROMPT
    from app.models.platform_setting import PlatformSetting

    def _setting(key):
        row = PlatformSetting.query.filter_by(key=key).first()
        return (row.value or "").strip() if row and row.value else ""

    provider = (provider_key or _setting("whatsapp_ai_provider")
                or "deepseek").lower()
    model = _setting("whatsapp_ai_model")
    if not model:
        if provider == "anthropic":
            model = current_app.config.get(
                "ANTHROPIC_MODEL", "claude-sonnet-4-5")
        else:
            model = _setting("insights_model") or "deepseek-v4-flash"
    return {"key": "whatsapp", "system_prompt": WHATSAPP_SYSTEM_PROMPT,
            "model": model, "provider": provider}
