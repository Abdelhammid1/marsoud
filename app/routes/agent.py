from app.services.url_ids import encode_id, decode_any_id
from flask import (
    Blueprint, render_template, request, jsonify, g, abort,
    current_app,
)
from flask_login import login_required, current_user
from app import db
from app.models import AgentMessage, AgentConversation
from app.agent.accountant import run_agent
from app.services.permissions import require_permission

bp = Blueprint("agent", __name__)


# ─── MARSOUD-PERF-STREAMING-01 (Abdelhamid 2026-12-19) ────────
# Batch 6 of the 31-point checklist (point 13): streamed replies
# for the three agents — فهيم أفندي (accountant), عبدالغفور
# البرعي (insights), ابن الشركة (guide) — over SSE on the SAME
# POST endpoints when the client sends {"stream": true}. Without
# it the endpoints answer plain JSON exactly as before (fallback
# for old clients / mobile). Events: meta / delta / done /
# error / cancelled. The done payload is byte-for-byte the old
# JSON body (reply, tools/proposals, conversation_id), so
# proposal confirm cards render only from the completed turn —
# nothing financial or external executes from a delta.
_STREAM_DEADLINE_SECONDS = 100


def _wants_stream():
    body = request.json or {}
    return bool(body.get("stream")) or (
        "text/event-stream" in (request.headers.get("Accept") or ""))


def _sse_chat_response(build_payload, company_id):
    """Run build_payload(on_delta, cancel_event) -> dict in a
    worker thread (fresh app context + DB session) and stream
    its deltas as SSE. Client disconnect or the deadline sets
    the cancel event; the agent loop checks it between deltas
    and tool calls. Heartbeat comments keep proxies from
    buffering/closing the idle-looking connection."""
    import json as _json
    import queue
    import threading
    from flask import Response, stream_with_context

    events = queue.Queue()
    cancel = threading.Event()
    app = current_app._get_current_object()
    request_id = g.get("request_id")

    def on_delta(text):
        if text:
            events.put(("delta", {"text": text}))

    def worker():
        with app.app_context():
            g.request_id = request_id
            try:
                from app.models import Company
                g.active_company = db.session.get(
                    Company, company_id)
            except Exception:
                pass
            try:
                payload = build_payload(on_delta, cancel)
                events.put(("done", payload))
            except Exception as e:  # noqa: BLE001
                from app.agent.base import AgentCancelled
                if isinstance(e, AgentCancelled):
                    events.put(("cancelled",
                                {"error": str(e)}))
                else:
                    events.put(("error", {"error": str(e)}))
            finally:
                try:
                    db.session.remove()
                except Exception:
                    pass

    threading.Thread(target=worker, daemon=True,
                     name="marsoud-agent-stream").start()

    def generate():
        yield ("event: meta\ndata: "
               + _json.dumps({"request_id": request_id},
                             ensure_ascii=False) + "\n\n")
        try:
            while True:
                try:
                    kind, payload = events.get(timeout=15)
                except queue.Empty:
                    yield ": heartbeat\n\n"
                    continue
                yield (f"event: {kind}\ndata: "
                       + _json.dumps(payload, ensure_ascii=False,
                                     default=str) + "\n\n")
                if kind in ("done", "error", "cancelled"):
                    break
        finally:
            # Client went away (or we finished): tell the loop to
            # stop at the next delta/tool boundary.
            cancel.set()

    resp = Response(stream_with_context(generate()),
                    mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    return resp


# ─── MARSOUD-AGENT-MEMORY-05 (2026-08-06) — history loading ────
# Every load now scopes to a SPECIFIC conversation, not the last N
# messages per user. Load-bearing fix — a two-month-old topic can no
# longer bleed into today's turn because it's in a different
# conversation.
#
# MARSOUD-INSIGHTS-CONVERSATIONS-01 (2026-08-08) — the legacy
# `_load_history_legacy` / `_load_history` shims that used to keep
# the pre-T5 shape alive for insights are gone; the insights route
# now uses the same conversation-scoped loader as the accountant.
def _load_conversation_history(conversation_id, limit=40):
    q = AgentMessage.query.filter_by(
        conversation_id=conversation_id,
    ).order_by(AgentMessage.created_at.desc()).limit(limit)
    rows = list(q)
    rows.reverse()
    return rows


def _backfill_orphan_insights_messages(user_id, company_id):
    """MARSOUD-INSIGHTS-CONVERSATIONS-01 (2026-08-08) — one-shot
    per-user rescue for insights messages that pre-date this ticket.

    Before this ticket the insights route wrote AgentMessage rows
    with `conversation_id = NULL`, so those rows are invisible in the
    new sidebar. Rather than a full migration touching every tenant
    at deploy time, bucket a user's orphans into a single 'archive'
    conversation the first time they open /agent/insights after the
    deploy. Idempotent — subsequent calls find zero orphans and no-op.
    Returns the count of rows re-parented (for logging / tests)."""
    orphans = AgentMessage.query.filter_by(
        user_id=user_id, company_id=company_id,
        agent_type="insights", conversation_id=None,
    ).all()
    if not orphans:
        return 0
    from app.services.agent_conversations import create_conversation
    archive_conv = create_conversation(user_id, company_id, "insights")
    archive_conv.title = "الرسائل السابقة"
    from datetime import datetime
    archive_conv.last_message_at = max(
        (m.created_at for m in orphans if m.created_at),
        default=datetime.utcnow())
    for m in orphans:
        m.conversation_id = archive_conv.id
    db.session.commit()
    return len(orphans)


# ─── Accountant (existing) ─────────────────────────────────────
@bp.route("/")
@login_required
def index():
    """Accountant chat page. Loads the user's most recent open
    conversation as the initial view; the sidebar lists the rest."""
    # MARSOUD-AGENT-UX-P76: default view is a blank new-conversation
    # screen (no DB row is created until the first message). A
    # specific conversation opens only via ?c=<id> (restore flow).
    from app.services.agent_conversations import list_conversations_for
    conv_id = None
    history = []
    cid = request.args.get("c", type=int)
    if cid:
        c = db.session.get(AgentConversation, cid)
        if (c and c.user_id == current_user.id
                and c.company_id == g.active_company.id
                and c.agent_type == "accountant"
                and not c.is_archived):
            conv_id = c.id
            history = _load_conversation_history(c.id, limit=40)
    conversations = list(list_conversations_for(
        current_user.id, g.active_company.id, "accountant"))
    ids = [c.id for c in conversations]
    if ids:
        has = {r[0] for r in db.session.query(
            AgentMessage.conversation_id).filter(
            AgentMessage.conversation_id.in_(ids)).distinct()}
        conversations = [c for c in conversations if c.id in has]
    return render_template(
        "agent/chat.html",
        history=history,
        conversations=conversations,
        active_conversation_id=conv_id,
    )


@bp.route("/chat", methods=["POST"])
@login_required
@require_permission("agent.use")
def chat():
    user_msg = (request.json or {}).get("message", "").strip()
    if not user_msg:
        return jsonify({"error": "رسالة فارغة"}), 400
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400

    # MARSOUD-AGENT-MEMORY-05 (2026-08-06) — resolve the conversation
    # first. The client sends conversation_id when it has one; the
    # first turn (or a stale client) sends nothing and we
    # get-or-create the current one. Cross-user + cross-tenant
    # verified here before anything else touches the row.
    from app.services.agent_conversations import (
        get_or_create_current_conversation, touch_conversation,
    )
    cid_from_body = (request.json or {}).get("conversation_id")
    conv = None
    if cid_from_body:
        conv = db.session.get(AgentConversation, decode_any_id(cid_from_body))
        if (not conv
                or conv.user_id != current_user.id
                or conv.company_id != g.active_company.id
                or conv.agent_type != "accountant"
                or conv.is_archived):
            return jsonify({"error": "المحادثة غير موجودة"}), 404
    if conv is None:
        # MARSOUD-AGENT-UX-P76: no conversation_id means a fresh chat
        # started from the new-conversation screen.
        from app.services.agent_conversations import (
            create_conversation as _p76_create_conversation,
        )
        conv = _p76_create_conversation(
            current_user.id, g.active_company.id, "accountant")

    # Persist user message with conversation_id.
    db.session.add(AgentMessage(
        company_id=g.active_company.id, user_id=current_user.id,
        role="user", content=user_msg, agent_type="accountant",
        conversation_id=conv.id,
    ))
    db.session.commit()
    touch_conversation(conv, first_user_text=user_msg)

    history = _load_conversation_history(conv.id, limit=40)

    messages = [{"role": m.role, "content": m.content}
                for m in history if m.role in ("user", "assistant")]

    # MARSOUD-AGENT-CONTEXT-01 (2026-08-06) — the three-line block
    # this replaced didn't tell the agent what "today" was in the
    # company's timezone (so after-midnight-Riyadh queries returned
    # yesterday's rows), didn't say which modules the plan enabled,
    # and didn't surface the ACTUAL account codes for this company —
    # letting the prompt fall back to hardcoded DEFAULT_COA codes
    # that were wrong for any tenant who edited their tree.
    from app.agent.company_context import build_company_context
    company_context = build_company_context(g.active_company)

    _company_id, _user_id, _conv_id = (
        g.active_company.id, current_user.id, conv.id)

    def _build(on_delta=None, cancel=None):
        reply, _, tool_trace = run_agent(
            messages, _company_id, _user_id,
            company_context=company_context,
            on_text_delta=on_delta, cancel_event=cancel,
            deadline_seconds=(_STREAM_DEADLINE_SECONDS
                              if on_delta else None),
        )
        # MARSOUD-AGENT-SAFETY-03 (2026-08-06) — persist the tool
        # trace on the assistant message so a later audit can
        # answer "what did the agent actually do?" — the exact
        # question that had no answer during the company-37
        # incident. Legacy rows stay NULL.
        import json as _json
        db.session.add(AgentMessage(
            company_id=_company_id, user_id=_user_id,
            role="assistant", content=reply,
            agent_type="accountant",
            conversation_id=_conv_id,
            tool_trace=_json.dumps(
                tool_trace or [], ensure_ascii=False, default=str),
        ))
        db.session.commit()
        _conv = db.session.get(AgentConversation, _conv_id)
        if _conv is not None:
            touch_conversation(_conv)
        return {
            "reply": reply,
            "tools": tool_trace,
            "conversation_id": encode_id(_conv_id),
        }

    if _wants_stream():
        return _sse_chat_response(_build, _company_id)
    try:
        return jsonify(_build())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─── MARSOUD-AGENT-MEMORY-05 (2026-08-06) — conversation endpoints ───
# MARSOUD-INSIGHTS-CONVERSATIONS-01 (2026-08-08) — parameterized on
# agent_type so the same isolation predicate serves both accountant
# and insights routes.
def _resolve_own_conversation(conv_id, agent_type):
    """Fetch a conversation but ONLY if it belongs to the current
    user + active company + given agent_type. Returns the row or
    aborts 404. Same isolation shape AgentMessage would refuse."""
    c = db.session.get(AgentConversation, conv_id)
    if (not c
            or c.user_id != current_user.id
            or c.company_id != g.active_company.id
            or c.agent_type != agent_type):
        abort(404)
    return c


@bp.route("/conversations", methods=["GET"])
@login_required
@require_permission("agent.use")
def conversations_list():
    from app.services.agent_conversations import list_conversations_for
    convs = list_conversations_for(
        current_user.id, g.active_company.id, "accountant")
    return jsonify({
        "conversations": [
            {"id": encode_id(c.id),
             "title": c.title or "محادثة جديدة",
             "last_message_at": c.last_message_at.isoformat()
             if c.last_message_at else None,
             "created_at": c.created_at.isoformat()
             if c.created_at else None}
            for c in convs
        ],
    })


# MARSOUD-AGENT-UX-P76: archived conversations list + restore.
@bp.route("/conversations/archived", methods=["GET"])
@login_required
@require_permission("agent.use")
def conversations_archived():
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400
    q = AgentConversation.query.filter_by(
        user_id=current_user.id, company_id=g.active_company.id,
        agent_type="accountant", is_archived=True,
    ).order_by(AgentConversation.last_message_at.desc()).limit(100)
    rows = list(q)
    ids = [c.id for c in rows]
    has = set()
    if ids:
        has = {r[0] for r in db.session.query(
            AgentMessage.conversation_id).filter(
            AgentMessage.conversation_id.in_(ids)).distinct()}
    return jsonify({
        "conversations": [
            {"id": encode_id(c.id),
             "title": c.title or "محادثة بدون عنوان",
             "last_message_at": c.last_message_at.isoformat()
             if c.last_message_at else None,
             "created_at": c.created_at.isoformat()
             if c.created_at else None}
            for c in rows if c.id in has
        ],
    })


@bp.route("/conversations/<hid:conv_id>/restore", methods=["POST"])
@login_required
@require_permission("agent.use")
def conversations_restore(conv_id):
    conv = _resolve_own_conversation(conv_id, "accountant")
    conv.is_archived = False
    db.session.commit()
    return jsonify({"ok": True, "id": conv.id})


@bp.route("/conversations/new", methods=["POST"])
@login_required
@require_permission("agent.use")
def conversations_new():
    from app.services.agent_conversations import create_conversation
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400
    conv = create_conversation(
        current_user.id, g.active_company.id, "accountant")
    return jsonify({"id": encode_id(conv.id), "title": conv.title or "محادثة جديدة"})


@bp.route("/conversations/<hid:conv_id>/messages", methods=["GET"])
@login_required
@require_permission("agent.use")
def conversations_messages(conv_id):
    conv = _resolve_own_conversation(conv_id, "accountant")
    msgs = _load_conversation_history(conv.id, limit=200)
    import json as _json
    return jsonify({
        "id": conv.id,
        "title": conv.title or "محادثة جديدة",
        "messages": [
            {"role": m.role, "content": m.content,
             "tool_trace": _json.loads(m.tool_trace)
             if m.tool_trace else None,
             "created_at": m.created_at.isoformat()
             if m.created_at else None}
            for m in msgs
        ],
    })


@bp.route("/conversations/<hid:conv_id>", methods=["DELETE"])
@login_required
@require_permission("agent.use")
def conversations_delete(conv_id):
    """Soft-delete — mark archived. Retention cron hard-deletes
    later. Two-step so a future 'restore archive' feature is
    reachable without changing the delete path."""
    from app.services.agent_conversations import archive_conversation
    conv = _resolve_own_conversation(conv_id, "accountant")
    archive_conversation(conv)
    return jsonify({"ok": True, "id": conv.id, "archived": True})


# ─── MARSOUD-AGENT-SAFETY-03 (2026-08-06) — proposal execute/cancel ───
@bp.route("/proposal/<hid:pid>/execute", methods=["POST"])
@login_required
@require_permission("agent.write")
def proposal_execute(pid):
    """Confirm a pending write proposal. gated on agent.write
    (separate from agent.use — a read-only agent user hits 403 here
    without losing chat access)."""
    from app.services.agent_safety import execute_proposal
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400
    result, status = execute_proposal(
        pid, actor_user_id=current_user.id,
        active_company_id=g.active_company.id)
    return jsonify(result), status


@bp.route("/proposal/<hid:pid>/cancel", methods=["POST"])
@login_required
@require_permission("agent.use")
def proposal_cancel(pid):
    """Cancel a pending proposal. Same gate as chat itself — anyone
    who can use the agent can cancel proposals they created."""
    from app.services.agent_safety import cancel_proposal
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400
    result, status = cancel_proposal(
        pid, actor_user_id=current_user.id,
        active_company_id=g.active_company.id)
    return jsonify(result), status


@bp.route("/clear", methods=["POST"])
@login_required
@require_permission("agent.use")
def clear():
    """MARSOUD-AGENT-MEMORY-05 (2026-08-06) — reinterpreted.
    Pre-T5 this deleted every message the user had ever sent to
    the accountant. That is a nuclear button; the ticket asked for
    a "new conversation" button instead — archive the current
    conversation so it drops off the sidebar and the next message
    lands in a fresh one. The archive-sweep cron eventually
    hard-deletes; the user's history is preserved until then and
    the sidebar shows every non-archived chat."""
    from app.services.agent_conversations import (
        get_or_create_current_conversation, archive_conversation,
    )
    conv = get_or_create_current_conversation(
        current_user.id, g.active_company.id, "accountant")
    archive_conversation(conv)
    return jsonify({"ok": True, "archived_conversation_id": encode_id(conv.id)})


# ─── Insights (DeepSeek) ───────────────────────────────────────
# MARSOUD-INSIGHTS-CONVERSATIONS-01 (2026-08-08) — full parity with
# the accountant agent: multi-conversation with sidebar, per-topic
# isolation, soft-delete-as-archive. Uses the same
# agent_conversations service helpers as the accountant with
# agent_type="insights" instead of "accountant".
@bp.route("/insights")
@login_required
@require_permission("insights.use")
def insights_index():
    from app.services.agent_conversations import (
        get_or_create_current_conversation, list_conversations_for,
    )
    # Lazy per-user backfill: rescue pre-ticket orphan messages
    # (conversation_id=NULL) into a dedicated 'الرسائل السابقة'
    # conversation so users don't lose their history. Idempotent.
    _backfill_orphan_insights_messages(
        current_user.id, g.active_company.id)
    # MARSOUD-INSIGHTS-UX-P78: default view is a blank new-conversation
    # screen (no DB row until the first message). A conversation opens
    # only via ?c=<id> (restore flow); the page loads its messages by AJAX.
    conv_id = None
    cid = request.args.get("c", type=int)
    if cid:
        c = db.session.get(AgentConversation, cid)
        if (c and c.user_id == current_user.id
                and c.company_id == g.active_company.id
                and c.agent_type == "insights"
                and not c.is_archived):
            conv_id = c.id
    conversations = list(list_conversations_for(
        current_user.id, g.active_company.id, "insights"))
    ids = [c.id for c in conversations]
    if ids:
        has = {r[0] for r in db.session.query(
            AgentMessage.conversation_id).filter(
            AgentMessage.conversation_id.in_(ids)).distinct()}
        conversations = [c for c in conversations if c.id in has]
    return render_template(
        "agent/insights.html",
        history=[],
        conversations=conversations,
        active_conversation_id=conv_id,
    )


@bp.route("/insights/chat", methods=["POST"])
@login_required
@require_permission("insights.use")
def insights_chat():
    user_msg = (request.json or {}).get("message", "").strip()
    if not user_msg:
        return jsonify({"error": "رسالة فارغة"}), 400
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400

    # Same resolve-or-create dance as accountant chat: honor the
    # conversation_id the client sends, verify it's ours (isolation),
    # else fall back to the current one.
    from app.services.agent_conversations import (
        get_or_create_current_conversation, touch_conversation,
    )
    cid_from_body = (request.json or {}).get("conversation_id")
    conv = None
    if cid_from_body:
        conv = db.session.get(AgentConversation, decode_any_id(cid_from_body))
        if (not conv
                or conv.user_id != current_user.id
                or conv.company_id != g.active_company.id
                or conv.agent_type != "insights"
                or conv.is_archived):
            return jsonify({"error": "المحادثة غير موجودة"}), 404
    if conv is None:
        # MARSOUD-INSIGHTS-UX-P78: no conversation_id means a fresh chat.
        from app.services.agent_conversations import (
            create_conversation as _p78_create_conversation,
        )
        conv = _p78_create_conversation(
            current_user.id, g.active_company.id, "insights")

    db.session.add(AgentMessage(
        company_id=g.active_company.id, user_id=current_user.id,
        role="user", content=user_msg, agent_type="insights",
        conversation_id=conv.id,
    ))
    db.session.commit()
    touch_conversation(conv, first_user_text=user_msg)

    history = _load_conversation_history(conv.id, limit=40)
    messages = [{"role": m.role, "content": m.content}
                for m in history if m.role in ("user", "assistant")]

    company_context = (
        f"اسم الشركة: {g.active_company.name}\n"
        f"العملة الأساسية: {g.active_company.base_currency}\n"
        f"معرّف الشركة (للفلترة الداخلية فقط): "
        f"{g.active_company.id}\n"
    )

    _company_id, _user_id, _conv_id = (
        g.active_company.id, current_user.id, conv.id)

    def _build(on_delta=None, cancel=None):
        from app.agent.base import run_agent_turn, insights_persona
        from app.agent.insights_tools import (
            INSIGHTS_TOOL_SCHEMAS, execute_insights_tool,
        )
        from app.services.ai_providers import DeepseekProvider
        # MARSOUD-INSIGHTS-AGENT-PROFESSIONAL (2026-08-06) —
        # max_iters bumped from 5 → 8 (matches accountant). See
        # app/agent/base.py:130 for the truncation trap this avoids.
        reply, _, tool_trace = run_agent_turn(
            messages=messages,
            company_id=_company_id,
            user_id=_user_id,
            persona=insights_persona(),
            provider=DeepseekProvider(),
            tools=INSIGHTS_TOOL_SCHEMAS,
            execute_tool_fn=execute_insights_tool,
            company_context=company_context,
            max_iters=8,
            on_text_delta=on_delta, cancel_event=cancel,
            deadline_seconds=(_STREAM_DEADLINE_SECONDS
                              if on_delta else None),
        )
        import json as _json
        db.session.add(AgentMessage(
            company_id=_company_id,
            user_id=_user_id, role="assistant",
            content=reply, agent_type="insights",
            conversation_id=_conv_id,
            tool_trace=(_json.dumps(tool_trace, default=str,
                                    ensure_ascii=False)
                        if tool_trace else None),
        ))
        db.session.commit()
        _conv = db.session.get(AgentConversation, _conv_id)
        if _conv is not None:
            touch_conversation(_conv)
        return {
            "reply": reply,
            "tools": tool_trace,
            "conversation_id": encode_id(_conv_id),
        }

    if _wants_stream():
        return _sse_chat_response(_build, _company_id)
    try:
        return jsonify(_build())
    except Exception as e:  # noqa: BLE001
        # A DeepSeek failure MUST NOT affect the accountant.
        # Log the traceback so dev doesn't lose it — the Arabic
        # response body swallows it otherwise.
        try:
            current_app.logger.exception(
                "insights turn failed for co=%s user=%s",
                g.active_company.id if g.active_company else None,
                current_user.id)
        except Exception:
            pass
        return jsonify({
            "error": ("حصل خطأ في مزوّد الذكاء الاصطناعي — "
                      "المحاسب الذكي مايتأثرش. حاول تاني بعد شوية. "
                      f"({str(e)[:200]})"),
        }), 500


@bp.route("/insights/clear", methods=["POST"])
@login_required
@require_permission("insights.use")
def insights_clear():
    """Same reinterpretation as accountant /clear: archive the
    current conversation, don't nuke messages. Retention cron
    hard-deletes later."""
    from app.services.agent_conversations import (
        get_or_create_current_conversation, archive_conversation,
    )
    conv = get_or_create_current_conversation(
        current_user.id, g.active_company.id, "insights")
    archive_conversation(conv)
    return jsonify({"ok": True, "archived_conversation_id": encode_id(conv.id)})


# ─── Insights conversations endpoints (mirror the accountant set) ───
@bp.route("/insights/conversations", methods=["GET"])
@login_required
@require_permission("insights.use")
def insights_conversations_list():
    from app.services.agent_conversations import list_conversations_for
    convs = list_conversations_for(
        current_user.id, g.active_company.id, "insights")
    return jsonify({
        "conversations": [
            {"id": encode_id(c.id),
             "title": c.title or "محادثة جديدة",
             "last_message_at": c.last_message_at.isoformat()
             if c.last_message_at else None,
             "created_at": c.created_at.isoformat()
             if c.created_at else None}
            for c in convs
        ],
    })


# MARSOUD-INSIGHTS-UX-P78: archived insights conversations + restore.
@bp.route("/insights/conversations/archived", methods=["GET"])
@login_required
@require_permission("insights.use")
def insights_conversations_archived():
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400
    q = AgentConversation.query.filter_by(
        user_id=current_user.id, company_id=g.active_company.id,
        agent_type="insights", is_archived=True,
    ).order_by(AgentConversation.last_message_at.desc()).limit(100)
    rows = list(q)
    ids = [c.id for c in rows]
    has = set()
    if ids:
        has = {r[0] for r in db.session.query(
            AgentMessage.conversation_id).filter(
            AgentMessage.conversation_id.in_(ids)).distinct()}
    return jsonify({
        "conversations": [
            {"id": encode_id(c.id),
             "title": c.title or "محادثة بدون عنوان",
             "last_message_at": c.last_message_at.isoformat()
             if c.last_message_at else None,
             "created_at": c.created_at.isoformat()
             if c.created_at else None}
            for c in rows if c.id in has
        ],
    })


@bp.route("/insights/conversations/<hid:conv_id>/restore", methods=["POST"])
@login_required
@require_permission("insights.use")
def insights_conversations_restore(conv_id):
    conv = _resolve_own_conversation(conv_id, "insights")
    conv.is_archived = False
    db.session.commit()
    return jsonify({"ok": True, "id": conv.id})


@bp.route("/insights/conversations/new", methods=["POST"])
@login_required
@require_permission("insights.use")
def insights_conversations_new():
    from app.services.agent_conversations import create_conversation
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400
    conv = create_conversation(
        current_user.id, g.active_company.id, "insights")
    return jsonify({"id": encode_id(conv.id), "title": conv.title or "محادثة جديدة"})


@bp.route("/insights/conversations/<hid:conv_id>/messages", methods=["GET"])
@login_required
@require_permission("insights.use")
def insights_conversations_messages(conv_id):
    conv = _resolve_own_conversation(conv_id, "insights")
    msgs = _load_conversation_history(conv.id, limit=200)
    import json as _json
    return jsonify({
        "id": conv.id,
        "title": conv.title or "محادثة جديدة",
        "messages": [
            {"role": m.role, "content": m.content,
             "tool_trace": _json.loads(m.tool_trace)
             if m.tool_trace else None,
             "created_at": m.created_at.isoformat()
             if m.created_at else None}
            for m in msgs
        ],
    })


@bp.route("/insights/conversations/<hid:conv_id>", methods=["DELETE"])
@login_required
@require_permission("insights.use")
def insights_conversations_delete(conv_id):
    from app.services.agent_conversations import archive_conversation
    conv = _resolve_own_conversation(conv_id, "insights")
    archive_conversation(conv)
    return jsonify({"ok": True, "id": conv.id, "archived": True})


# ─── MARSOUD-P111 — Ibn Al-Sharika (System Guide & Setup Coach) ───
@bp.route("/guide", methods=["GET"])
@login_required
@require_permission("agent.use")
def guide_index():
    from app.services.agent_conversations import list_conversations_for
    conv_id = None
    cid = request.args.get("c", type=int)
    if cid:
        c = db.session.get(AgentConversation, cid)
        if (c and c.user_id == current_user.id
                and c.company_id == g.active_company.id
                and c.agent_type == "guide"
                and not c.is_archived):
            conv_id = c.id
    conversations = list(list_conversations_for(
        current_user.id, g.active_company.id, "guide"))
    ids = [c.id for c in conversations]
    if ids:
        has = {r[0] for r in db.session.query(
            AgentMessage.conversation_id).filter(
            AgentMessage.conversation_id.in_(ids)).distinct()}
        conversations = [c for c in conversations if c.id in has]
    return render_template(
        "agent/guide.html",
        history=[],
        conversations=conversations,
        active_conversation_id=conv_id,
    )


@bp.route("/guide/conversations", methods=["GET"])
@login_required
def guide_conversations_list():
    from app.services.agent_conversations import list_conversations_for
    convs = list_conversations_for(
        current_user.id, g.active_company.id, "guide")
    return jsonify({
        "conversations": [
            {"id": encode_id(c.id),
             "title": c.title or "محادثة جديدة",
             "last_message_at": c.last_message_at.isoformat()
             if c.last_message_at else None,
             "created_at": c.created_at.isoformat()
             if c.created_at else None}
            for c in convs
        ],
    })


@bp.route("/guide/conversations/archived", methods=["GET"])
@login_required
def guide_conversations_archived():
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400
    q = AgentConversation.query.filter_by(
        user_id=current_user.id, company_id=g.active_company.id,
        agent_type="guide", is_archived=True,
    ).order_by(AgentConversation.last_message_at.desc()).limit(100)
    rows = list(q)
    ids = [c.id for c in rows]
    has = set()
    if ids:
        has = {r[0] for r in db.session.query(
            AgentMessage.conversation_id).filter(
            AgentMessage.conversation_id.in_(ids)).distinct()}
    return jsonify({
        "conversations": [
            {"id": encode_id(c.id),
             "title": c.title or "محادثة بدون عنوان",
             "last_message_at": c.last_message_at.isoformat()
             if c.last_message_at else None,
             "created_at": c.created_at.isoformat()
             if c.created_at else None}
            for c in rows if c.id in has
        ],
    })


@bp.route("/guide/conversations/<hid:conv_id>/restore", methods=["POST"])
@login_required
def guide_conversations_restore(conv_id):
    conv = _resolve_own_conversation(conv_id, "guide")
    conv.is_archived = False
    db.session.commit()
    return jsonify({"ok": True, "id": conv.id})


@bp.route("/guide/conversations/new", methods=["POST"])
@login_required
def guide_conversations_new():
    from app.services.agent_conversations import create_conversation
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400
    conv = create_conversation(
        current_user.id, g.active_company.id, "guide")
    return jsonify({"id": encode_id(conv.id), "title": conv.title or "محادثة جديدة"})


@bp.route("/guide/conversations/<hid:conv_id>/messages", methods=["GET"])
@login_required
def guide_conversations_messages(conv_id):
    conv = _resolve_own_conversation(conv_id, "guide")
    msgs = _load_conversation_history(conv.id, limit=200)
    import json as _json
    return jsonify({
        "id": conv.id,
        "title": conv.title or "محادثة جديدة",
        "messages": [
            {"role": m.role, "content": m.content,
             "tool_trace": _json.loads(m.tool_trace)
             if m.tool_trace else None,
             "created_at": m.created_at.isoformat()
             if m.created_at else None}
            for m in msgs
        ],
    })


@bp.route("/guide/conversations/<hid:conv_id>", methods=["DELETE"])
@login_required
def guide_conversations_delete(conv_id):
    from app.services.agent_conversations import archive_conversation
    conv = _resolve_own_conversation(conv_id, "guide")
    archive_conversation(conv)
    return jsonify({"ok": True, "id": conv.id, "archived": True})


# ─── MARSOUD-P111 — Marsoud System Guide & Setup Coach ─────────
# MARSOUD-AI-FAB-HIDE-01 (Abdelhamid 2026-12-17) — per-user
# preference for the floating AI assistant button («ابن الشركة»):
# the × on the button hides it, the account menu / Alt+A brings it
# back. Stored on the user row, so it sticks across refresh,
# navigation and devices. Accepts JSON (fetch) or a plain form
# (account-menu fallback without JS).
@bp.route("/guide/fab-preference", methods=["POST"])
@login_required
def guide_fab_preference():
    from flask import redirect as _redirect
    data = request.get_json(silent=True) or {}
    raw = data.get("hidden", request.form.get("hidden"))
    hidden = raw is True or str(raw).lower() in ("1", "true", "yes")
    current_user.ai_guide_fab_hidden = hidden
    db.session.commit()
    if request.is_json or \
            "application/json" in (request.headers.get("Accept")
                                   or ""):
        return jsonify({"ok": True, "hidden": hidden})
    return _redirect(request.referrer or "/")


@bp.route("/guide/history", methods=["GET"])
@login_required
def guide_history():
    if not g.active_company:
        return jsonify({"messages": [], "conversation_id": None})
    from app.services.agent_conversations import list_conversations_for
    convs = list(list_conversations_for(
        current_user.id, g.active_company.id, "guide"))
    if not convs:
        return jsonify({"messages": [], "conversation_id": None})
    conv = convs[0]
    msgs = _load_conversation_history(conv.id, limit=40)
    return jsonify({
        "conversation_id": encode_id(conv.id),
        "messages": [
            {"role": m.role, "content": m.content}
            for m in msgs if m.role in ("user", "assistant")
        ],
    })


@bp.route("/guide/clear", methods=["POST"])
@login_required
def guide_clear():
    if not g.active_company:
        return jsonify({"ok": True})
    from app.services.agent_conversations import (
        get_or_create_current_conversation, archive_conversation,
    )
    conv = get_or_create_current_conversation(
        current_user.id, g.active_company.id, "guide")
    archive_conversation(conv)
    return jsonify({"ok": True})


@bp.route("/guide/chat", methods=["POST"])
@login_required
def guide_chat():
    data = request.json or {}
    user_msg = (data.get("message") or "").strip()
    current_path = (data.get("current_path") or "").strip()[:200]
    if not user_msg:
        return jsonify({"error": "رسالة فارغة"}), 400
    if not g.active_company:
        return jsonify({"error": "لا توجد شركة نشطة"}), 400

    from app.services.agent_conversations import (
        create_conversation, touch_conversation,
    )
    cid = data.get("conversation_id")
    conv = None
    if cid:
        conv = db.session.get(AgentConversation, int(cid))
        if (not conv
                or conv.user_id != current_user.id
                or conv.company_id != g.active_company.id
                or conv.agent_type != "guide"
                or conv.is_archived):
            conv = None
    if conv is None:
        conv = create_conversation(
            current_user.id, g.active_company.id, "guide")

    db.session.add(AgentMessage(
        company_id=g.active_company.id, user_id=current_user.id,
        role="user", content=user_msg, agent_type="guide",
        conversation_id=conv.id,
    ))
    db.session.commit()
    touch_conversation(conv, first_user_text=user_msg)

    history = _load_conversation_history(conv.id, limit=30)
    messages = [{"role": m.role, "content": m.content}
                for m in history if m.role in ("user", "assistant")]

    from app.agent.guide_context import build_guide_context
    from app.agent.guide import run_guide_turn
    ctx = build_guide_context(g.active_company, current_path=current_path)

    _company_id, _user_id, _conv_id = (
        g.active_company.id, current_user.id, conv.id)

    def _build(on_delta=None, cancel=None):
        reply, _, tool_trace = run_guide_turn(
            messages=messages,
            company_id=_company_id,
            user_id=_user_id,
            company_context=ctx,
            on_text_delta=on_delta, cancel_event=cancel,
            deadline_seconds=(_STREAM_DEADLINE_SECONDS
                              if on_delta else None),
        )
        import json as _json
        db.session.add(AgentMessage(
            company_id=_company_id, user_id=_user_id,
            role="assistant", content=reply,
            agent_type="guide",
            conversation_id=_conv_id,
            tool_trace=(_json.dumps(tool_trace, ensure_ascii=False, default=str)
                        if tool_trace else None),
        ))
        db.session.commit()
        _conv = db.session.get(AgentConversation, _conv_id)
        if _conv is not None:
            touch_conversation(_conv)
        # Proposals are read in the SAME context the tools ran in
        # (worker thread when streaming) and only ship with the
        # completed turn — never mid-stream.
        _t024_props = list(g.get("_t024_props") or [])
        return {
            "reply": reply,
            "conversation_id": encode_id(_conv_id),
            "proposals": _t024_props,
        }

    if _wants_stream():
        return _sse_chat_response(_build, _company_id)
    try:
        return jsonify(_build())
    except Exception as e:
        try:
            current_app.logger.exception(
                "guide turn failed for co=%s user=%s",
                g.active_company.id if g.active_company else None,
                current_user.id)
        except Exception:
            pass
        return jsonify({
            "error": f"تعذر الاتصال بـ «ابن الشركة» حالياً: {str(e)[:180]}"
        }), 500
