from app.services.url_ids import encode_id
"""Tasks blueprint — Kanban + task CRUD + multi-assignee (MARSOUD-TASKS-02).

Visibility:
  - owner / admin: every task in the company.
  - project_manager: tasks in projects they manage OR they're assigned to
    (legacy primary OR member of task_assignees).
  - team_member: only tasks they're assigned to (primary or member).
Status changes are allowed for anyone with task visibility.
"""
from datetime import datetime, date
from flask import (
    Blueprint, render_template, redirect, url_for, flash, request, g, abort,
    jsonify,
)
from flask_login import login_required, current_user
from sqlalchemy import or_

from app import db
from app.models import (
    Task, TaskStatus, TaskPriority, KANBAN_ORDER,
    Project, ProjectStatus, Milestone, User,
)
from app.models.user import user_companies
from app.services.crm import set_task_status, CRMError
from app.services.permissions import (
    require_permission, get_user_role, has_permission,
)
from app.services.tasks_extras import (
    TaskError,
    visible_tasks_query, is_visible_to,
    set_assignees, assignee_ids_for,
    add_comment, apply_inline_edit, log_activity,
    team_stats, delete_task_fully,
)
from app.services.rich_text import sanitize_html


def _read_description(form):
    """MARSOUD-RICH-TEXT-EDITOR-01 (2026-09-17) — every write path
    for Task.description now runs through the sanitizer.  The
    editor emits HTML, so the plain `.strip() or None` we used
    before would happily store a `<script>` payload.  bleach drops
    every tag / attribute / URL scheme we don't allow; an empty
    result (after bleach) collapses to None so the DB doesn't hold
    an empty `<p><br></p>` husk."""
    raw = form.get("description") or ""
    cleaned = sanitize_html(raw).strip()
    return cleaned or None

bp = Blueprint("tasks", __name__)


# MARSOUD-PERM-FIX-01 — legacy role list kept as a fallback. Canonical
# check is the `tasks.view_all` permission (auto-attached to these roles
# on boot by roles_seed.seed_system_roles_for_company).
FULL_VISIBILITY = {"owner", "admin"}


def _role():
    return get_user_role(current_user.id, g.active_company.id)


def _has_full_task_visibility():
    """Permission-based, with role-name fallback for the first-boot window."""
    if has_permission("tasks.view_all"):
        return True
    return _role() in FULL_VISIBILITY


def _pm_project_ids():
    cid = g.active_company.id
    rows = db.session.query(Project.id).filter(
        Project.company_id == cid, Project.manager_id == current_user.id,
    ).all()
    return [r[0] for r in rows]


def _visible_tasks_query():
    # MARSOUD-PM-TASKS-VIS (Abdelhamid 2026-07-22) — used to gate the
    # PM-projects lookup on _role() == "project_manager". That was too
    # tight: a user who is the manager of a specific project (via
    # Project.manager_id FK) should see all tasks in that project even
    # if their global role in the company isn't "project_manager"
    # (e.g. a team_member who was just promoted to manage one project).
    # Always pass the list — empty means no expansion, so no regression
    # for users who don't manage any project.
    cid = g.active_company.id
    full = _has_full_task_visibility()
    pm_pids = _pm_project_ids() or None
    return visible_tasks_query(cid, current_user.id, full, pm_pids)


def _company_users():
    cid = g.active_company.id
    rows = db.session.execute(
        user_companies.select().where(user_companies.c.company_id == cid)
    ).fetchall()
    return [db.session.get(User, r.user_id) for r in rows]


def _company_projects():
    cid = g.active_company.id
    return Project.query.filter_by(company_id=cid).order_by(Project.name).all()


# MARSOUD-TASKS-P42 - days until the deadline for the detail page (None = no deadline)
def _p42_days(t):
    try:
        from datetime import date as _d
        return (t.deadline - _d.today()).days if t.deadline else None
    except Exception:
        return None


# MARSOUD-TASKS-P40 - per-card counters (comments / subtasks / attachments)
def _p40_counts(tasks):
    """{task_id: {"c": comments, "s": subtasks, "sd": done subtasks, "a": attachments}}.
    Three grouped queries for the whole page. Never raises: on any error the
    page simply renders without counters."""
    out = {}
    try:
        ids = [t.id for t in tasks if getattr(t, "id", None)]
        if not ids:
            return out
        from sqlalchemy import text, bindparam
        ses = Task.query.session

        def run(sql, chunk):
            q = text(sql).bindparams(bindparam("ids", expanding=True))
            return ses.execute(q, {"ids": chunk}).fetchall()

        def slot(tid):
            return out.setdefault(int(tid), {"c": 0, "s": 0, "sd": 0, "a": 0})

        for i in range(0, len(ids), 400):
            ch = ids[i:i + 400]
            for tid, n, na in run(
                    "select task_id, count(*), sum(case when attachment_url is not null "
                    "and attachment_url != '' then 1 else 0 end) "
                    "from task_comments where task_id in :ids group by task_id", ch):
                d = slot(tid); d["c"] = int(n or 0); d["a"] += int(na or 0)
            for pid, n, nd in run(
                    "select parent_task_id, count(*), sum(case when status = 'DONE' "
                    "then 1 else 0 end) from tasks where parent_task_id in :ids "
                    "and archived_at is null group by parent_task_id", ch):
                d = slot(pid); d["s"] = int(n or 0); d["sd"] = int(nd or 0)
            for sid, n in run(
                    "select source_id, count(*) from documents "
                    "where lower(source_type) = 'task' and source_id in :ids "
                    "group by source_id", ch):
                d = slot(sid); d["a"] += int(n or 0)
    except Exception:
        try:
            Task.query.session.rollback()
        except Exception:
            pass
        return {}
    return out


def _task_or_403(task_id):
    t = db.session.get(Task, task_id)
    if not t or t.company_id != g.active_company.id:
        abort(404)
    full = _has_full_task_visibility()
    pm_pids = _pm_project_ids() if _role() == "project_manager" else None
    if not is_visible_to(t, current_user.id, full, pm_pids):
        abort(403)
    return t


def _can_edit_description(task):
    """MARSOUD — the task description belongs to whoever created it.
    Nobody else (not even admin) can change the wording. Other fields
    (status/priority/deadline/assignees) follow the normal tasks.manage
    permission as before."""
    return (task.created_by_id is not None
            and task.created_by_id == current_user.id)


def _parse_date(s):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _parse_assignee_ids(form):
    """Read either multi-select assignee_ids or fall back to single field."""
    ids = form.getlist("assignee_ids") or []
    if not ids and form.get("assigned_to_id"):
        ids = [form.get("assigned_to_id")]
    out = []
    for raw in ids:
        try:
            out.append(int(raw))
        except (TypeError, ValueError):
            pass
    return out


def _safe_next(default):
    """MARSOUD-TASK-CONTEXT — preserve the caller's viewport across a
    CRUD round-trip.

    Reads a `return_to` field from POST form → query args → referrer,
    in that order. Only returns it when it's a same-origin path
    (leading '/', no protocol, no CRLF injection). Otherwise falls
    back to `default`.

    Used by new()/edit()/delete()/status() so that a task created
    from /tasks/?scope=employees&user_id=15 lands the user back
    inside that view, not on the default 'mine' Kanban.
    """
    from urllib.parse import urlparse
    candidate = (request.form.get("return_to")
                 or request.args.get("return_to")
                 or "")
    candidate = candidate.strip()
    if not candidate:
        return default
    # Reject anything that isn't a local path — the leading `/` alone
    # isn't enough because `//attacker.com/x` is protocol-relative and
    # would let a phisher hijack the redirect.
    if not candidate.startswith("/") or candidate.startswith("//"):
        return default
    if "\r" in candidate or "\n" in candidate:
        return default
    # Bounce parsed check as a belt-and-braces guard: netloc must be
    # empty for a path-only URL.
    parsed = urlparse(candidate)
    if parsed.scheme or parsed.netloc:
        return default
    return candidate


# ─── Kanban + filters ────────────────────────────────────────────────────
# MARSOUD-TASK-SCOPE-01 — 4 tabs over the Kanban board, visible to
# owner/manager (anyone with tasks.view_all). Regular employees still
# see only "my tasks + tasks I created" with no tabs.
TASK_SCOPES = {"mine", "created", "employees", "all"}


def _employee_monthly_stats(company_id, user_id, months=6):
    """MARSOUD-TASK-ARCHIVE-01 — last N months of tasks-closed-per-month
    for a single employee, used by the drill-down view to surface
    performance trend over time. Counts INCLUDE archived rows (the
    ticket says 'كل ما يخص الموظف').
    """
    import json as _json
    from datetime import datetime as _dt
    from app.models import Task, TaskActivityLog, task_assignees as _ta
    # Step 1: get every task this user is involved with.
    rows = db.session.execute(
        _ta.select().where(_ta.c.user_id == user_id)
    ).fetchall()
    task_ids = {r.task_id for r in rows}
    # Also include legacy primary-assignee tasks
    legacy = db.session.query(Task.id).filter(
        Task.company_id == company_id,
        Task.assigned_to_id == user_id,
    ).all()
    task_ids.update(r[0] for r in legacy)
    if not task_ids:
        return {"labels": [], "closed": [], "user_total": 0}
    # Step 2: walk STATUS_CHANGED events, ORDERED by created_at so the
    # FIRST assignee-closing transition per task wins.
    #
    # MARSOUD-TASK-REVIEW-NOT-INCOMPLETE (2026-08-06) — was DONE-only;
    # a task the assignee shipped to REVIEW never surfaced on their
    # monthly chart even though the work landed that month. Now
    # REVIEW counts too. The `seen` set ensures REVIEW→DONE later in
    # the same month doesn't double-count — the assignee gets one
    # credit at the moment they handed the task off.
    close_events = db.session.query(TaskActivityLog).filter(
        TaskActivityLog.task_id.in_(task_ids),
        TaskActivityLog.action == "STATUS_CHANGED",
    ).order_by(TaskActivityLog.created_at.asc()).all()
    _CLOSED_STATUSES = {"DONE", "REVIEW"}
    # Build monthly buckets for the last `months` months (oldest → newest)
    today = _dt.utcnow()
    buckets = []
    for i in range(months - 1, -1, -1):
        m = today.month - i
        y = today.year
        while m <= 0:
            m += 12; y -= 1
        buckets.append((y, m))
    closed_by_month = {(y, m): 0 for y, m in buckets}
    seen = set()
    for ev in close_events:
        if ev.task_id in seen:
            continue
        try:
            after = _json.loads(ev.after_json or "{}")
        except (TypeError, ValueError):
            continue
        if (after.get("status") or "").upper() not in _CLOSED_STATUSES:
            continue
        ts = ev.created_at
        key = (ts.year, ts.month)
        if key in closed_by_month:
            closed_by_month[key] += 1
        seen.add(ev.task_id)
    ar_months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
                  "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
    labels = [f"{ar_months[m-1]}" for y, m in buckets]
    return {
        "labels": labels,
        "closed": [closed_by_month[k] for k in buckets],
        "user_total": len(task_ids),
    }


def _employee_task_buckets(company_id):
    """Aggregate per-employee task counters for the "Employees" tab.
    Returns one dict per active company member sorted by total task
    count desc. Cheap enough for v1 (small companies) — single Task
    table scan + a few in-Python groupings."""
    from datetime import date as _date
    from app.models import User, Task, TaskStatus, task_assignees
    members = db.session.execute(
        user_companies.select().where(
            user_companies.c.company_id == company_id,
        )
    ).fetchall()
    user_ids = [m.user_id for m in members]
    users = {u.id: u for u in User.query.filter(User.id.in_(user_ids)).all()}
    rows = db.session.execute(
        task_assignees.select().where(
            task_assignees.c.user_id.in_(user_ids),
        )
    ).fetchall()
    task_id_to_uids = {}
    for r in rows:
        task_id_to_uids.setdefault(r.task_id, set()).add(r.user_id)
    # Exclude archived rows so the cards reflect what's still on the board.
    tasks = Task.query.filter_by(company_id=company_id).filter(
        Task.archived_at.is_(None),
    ).all()
    # MARSOUD-TASK-REVIEW-NOT-INCOMPLETE (2026-08-06) — `done` folds
    # REVIEW into DONE (both mean "assignee shipped it"), a new
    # `review` bucket exposes REVIEW separately so the UI can chip it,
    # and `overdue` no longer blames the assignee for a task past its
    # deadline that they already handed off. progress_pct uses the
    # combined figure.
    by_user = {uid: {"user": users[uid], "total": 0, "done": 0,
                     "in_progress": 0, "review": 0, "overdue": 0}
                for uid in user_ids if uid in users}
    today = _date.today()
    for t in tasks:
        uids = task_id_to_uids.get(t.id, set())
        if t.assigned_to_id:
            uids = uids | {t.assigned_to_id}
        for uid in uids:
            if uid not in by_user:
                continue
            b = by_user[uid]
            b["total"] += 1
            if t.is_closed_for_assignee:
                b["done"] += 1
                if t.status == TaskStatus.REVIEW:
                    b["review"] += 1
            elif t.status == TaskStatus.IN_PROGRESS:
                b["in_progress"] += 1
            if (t.deadline and t.deadline < today
                    and not t.is_closed_for_assignee):
                b["overdue"] += 1
    out = []
    for b in by_user.values():
        b["progress_pct"] = (round(b["done"] / b["total"] * 100)
                              if b["total"] else 0)
        out.append(b)
    out.sort(key=lambda r: -r["total"])
    return out


@bp.route("/")
@login_required
@require_permission("tasks.view")
def index():
    project_filter = request.args.get("project_id")
    priority_filter = request.args.get("priority")
    assignee_filter = request.args.get("assignee")

    # MARSOUD-TASK-SCOPE-01 — tabs for owner/manager.
    can_see_all = _has_full_task_visibility()
    scope = (request.args.get("scope") or "mine").lower()
    emp_user_id = request.args.get("user_id", type=int)
    # Defence-in-depth: a regular employee posting ?scope=all gets ignored
    # — they always see their own + created. The scope query parameter is
    # only honoured when the user actually has tasks.view_all.
    if not can_see_all:
        scope = "mine_or_created"   # synthetic — see assignees ∪ creator

    cid = g.active_company.id
    if not can_see_all:
        # MARSOUD-PM-TASKS-VIS (Abdelhamid 2026-07-22) — used to build
        # a manual assignee-OR-creator query here, which silently
        # dropped tasks in projects the user MANAGES (Project.manager_id
        # FK). Route through _visible_tasks_query() so PM projects are
        # included via the same helper the detail view uses.
        q = _visible_tasks_query()
    else:
        if scope == "created":
            q = Task.query.filter_by(
                company_id=cid, created_by_id=current_user.id,
            )
        elif scope == "all":
            q = Task.query.filter_by(company_id=cid)
        elif scope == "employees":
            from app.models import task_assignees as _ta
            if emp_user_id:
                # Drill-down: tasks where the picked employee is an assignee.
                sub = db.session.query(_ta.c.task_id).filter(
                    _ta.c.user_id == emp_user_id,
                )
                q = Task.query.filter(Task.company_id == cid).filter(or_(
                    Task.assigned_to_id == emp_user_id,
                    Task.id.in_(sub),
                ))
            else:
                # Cards landing — placeholder query (no rows will render
                # because employee_cards branch in the template fires).
                q = Task.query.filter(Task.id == 0)
        else:
            # Default: "mine" — tasks assigned to current_user.
            scope = "mine"
            from app.models import task_assignees as _ta
            sub = db.session.query(_ta.c.task_id).filter(
                _ta.c.user_id == current_user.id,
            )
            q = Task.query.filter(Task.company_id == cid).filter(or_(
                Task.assigned_to_id == current_user.id,
                Task.id.in_(sub),
            ))

    # MARSOUD-TASK-ARCHIVE-01 — every Kanban view hides archived tasks.
    q = q.filter(Task.archived_at.is_(None))

    # MARSOUD-CONTRACTS-UX-01 — future-scheduled sprint tasks stay out
    # of daily work lists until their start_date (sprint start);
    # ?show_scheduled=1 reveals them for planning.
    show_scheduled = request.args.get("show_scheduled") == "1"
    if not show_scheduled:
        from datetime import date as _today
        q = q.filter(or_(Task.start_date.is_(None),
                         Task.start_date <= _today.today(),
                         Task.status != TaskStatus.TODO))

    # Employees-tab landing (no specific user yet) — render the cards page.
    employee_cards = None
    if can_see_all and scope == "employees" and not emp_user_id:
        employee_cards = _employee_task_buckets(cid)

    # Standard filters apply on top of the scope filter.
    if project_filter:
        try:
            q = q.filter(Task.project_id == int(project_filter))
        except (TypeError, ValueError):
            pass
    if priority_filter:
        try:
            q = q.filter(Task.priority == TaskPriority[priority_filter])
        except KeyError:
            pass
    if assignee_filter:
        try:
            from app.models import task_assignees
            aid = int(assignee_filter)
            sub = db.session.query(task_assignees.c.task_id).filter(
                task_assignees.c.user_id == aid,
            )
            q = q.filter(or_(Task.assigned_to_id == aid, Task.id.in_(sub)))
        except (TypeError, ValueError):
            pass

    # MARSOUD-TASK-CREATED-AT (Abdelhamid 2026-07-22) — sort + range
    # filter on created_at. Sort default stays "deadline first" to
    # preserve legacy card ordering; users pick newest/oldest via
    # ?sort=. Range filter narrows the base query to tasks created
    # within a named window OR a custom (from, to) pair.
    from datetime import datetime as _dt, timedelta as _td
    created_range = (request.args.get("created_range") or "").strip().lower()
    date_from_raw = (request.args.get("from") or "").strip()
    date_to_raw   = (request.args.get("to") or "").strip()
    sort_arg = (request.args.get("sort") or "").strip().lower()

    def _parse(iso):
        try:
            return _dt.strptime(iso, "%Y-%m-%d")
        except (TypeError, ValueError):
            return None

    now = _dt.utcnow()
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    range_lo = range_hi = None
    if created_range == "today":
        range_lo, range_hi = start_of_today, start_of_today + _td(days=1)
    elif created_range == "yesterday":
        range_lo = start_of_today - _td(days=1)
        range_hi = start_of_today
    elif created_range == "last7":
        range_lo = start_of_today - _td(days=6)
        range_hi = start_of_today + _td(days=1)
    elif created_range == "last30":
        range_lo = start_of_today - _td(days=29)
        range_hi = start_of_today + _td(days=1)
    elif created_range == "this_month":
        range_lo = start_of_today.replace(day=1)
        # Naive next-month: works for the query (any date works).
        range_hi = (range_lo + _td(days=32)).replace(day=1)
    elif created_range == "last_month":
        first_this = start_of_today.replace(day=1)
        range_hi = first_this
        range_lo = (first_this - _td(days=1)).replace(day=1)
    elif created_range == "custom":
        d_from = _parse(date_from_raw)
        d_to = _parse(date_to_raw)
        if d_from:
            range_lo = d_from
        if d_to:
            range_hi = d_to + _td(days=1)   # inclusive end

    if range_lo is not None:
        q = q.filter(Task.created_at >= range_lo)
    if range_hi is not None:
        q = q.filter(Task.created_at < range_hi)

    # MARSOUD-TASKS-P34 - search in the task title
    search_q = (request.args.get("q") or "").strip()[:80]
    if search_q:
        _like = "%" + search_q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        q = q.filter(Task.title.ilike(_like, escape="\\"))

    if employee_cards is None:
        if sort_arg == "newest":
            tasks = q.order_by(Task.created_at.desc()).all()
        elif sort_arg == "oldest":
            tasks = q.order_by(Task.created_at.asc()).all()
        else:
            tasks = q.order_by(Task.deadline.asc().nullslast(),
                                Task.created_at.desc()).all()
    else:
        tasks = []
    # MARSOUD-TASKS-P34 - overdue / due-soon chips (same definitions as the card badges)
    p34_over = sum(1 for _t in tasks if _t.is_overdue)
    p34_soon = sum(1 for _t in tasks if _t.deadline_soon and not _t.is_overdue)
    due_arg = (request.args.get("due") or "").strip().lower()
    if due_arg == "overdue":
        tasks = [_t for _t in tasks if _t.is_overdue]
    elif due_arg == "soon":
        tasks = [_t for _t in tasks if _t.deadline_soon and not _t.is_overdue]
    else:
        due_arg = ""
    columns = {s: [] for s in KANBAN_ORDER}
    for t in tasks:
        columns.setdefault(t.status, []).append(t)

    # If drill-down, surface the employee for the back-link banner +
    # build the monthly performance stats for the chart at the top.
    drill_user = None
    drill_monthly = None
    drill_archived_count = 0
    if can_see_all and scope == "employees" and emp_user_id:
        drill_user = db.session.get(User, emp_user_id)
        if drill_user:
            drill_monthly = _employee_monthly_stats(cid, emp_user_id)
            # Count archived tasks too so the drill page surfaces them.
            from app.models import task_assignees as _ta
            sub = db.session.query(_ta.c.task_id).filter(
                _ta.c.user_id == emp_user_id,
            )
            drill_archived_count = Task.query.filter(
                Task.company_id == cid,
                Task.archived_at.isnot(None),
            ).filter(or_(
                Task.assigned_to_id == emp_user_id,
                Task.id.in_(sub),
            )).count()

    return render_template(
        "tasks/index.html",
        columns=columns, kanban=KANBAN_ORDER,
        projects=_company_projects(),
        users=_company_users(),
        priorities=TaskPriority,
        project_filter=project_filter,
        priority_filter=priority_filter,
        assignee_filter=assignee_filter,
        # MARSOUD-TASK-SCOPE-01 context
        can_see_all=can_see_all,
        scope=scope,
        employee_cards=employee_cards,
        drill_user=drill_user,
        drill_monthly=drill_monthly,
        drill_archived_count=drill_archived_count,
        # MARSOUD-TASK-CREATED-AT — surface for the filter UI so the
        # form pre-selects the active option and the quick-pill row
        # highlights the active range.
        sort=sort_arg or "",
        created_range=created_range,
        date_from=date_from_raw,
        date_to=date_to_raw,
        q_search=search_q, due=due_arg, p34_over=p34_over, p34_soon=p34_soon,
        # MARSOUD-TASKS-P39 - board (default) or flat list
        # MARSOUD-TASKS-P44 - board | list | calendar
        view_mode=(lambda _v: _v if _v in ("list", "calendar") else "board")((request.args.get("view") or "").lower()),
        flat_tasks=tasks,
        p40=_p40_counts(tasks),
    )


# MARSOUD-TASKS-P38 - quick add from the Kanban board (title only; same steps as new())
@bp.route("/quick", methods=["POST"])
@login_required
@require_permission("tasks.manage")
def quick_add():
    cid = g.active_company.id
    try:
        title = " ".join((request.form.get("title") or "").split())[:200]
        if not title:
            raise CRMError("اكتب عنوان المهمة")
        try:
            st = TaskStatus[(request.form.get("status") or "TODO").upper()]
        except KeyError:
            raise CRMError("حالة غير صالحة")
        project = None
        pid = request.form.get("project_id", type=int)
        if pid:
            project = db.session.get(Project, pid)
            if not project or project.company_id != cid:
                raise CRMError("المشروع غير موجود")
        assignee_id = request.form.get("assignee", type=int) or current_user.id
        if assignee_id != current_user.id:
            if assignee_id not in {u.id for u in _company_users() if u}:
                raise CRMError("المكلَّف غير صالح")
        t = Task(
            company_id=cid, title=title, project_id=pid,
            assigned_to_id=assignee_id, created_by_id=current_user.id,
            priority=TaskPriority.MEDIUM, status=TaskStatus.TODO,
        )
        db.session.add(t)
        db.session.flush()
        set_assignees(t, [assignee_id], actor_id=current_user.id)
        log_activity(t, "CREATED",
                     after={"title": t.title, "ids": [assignee_id]},
                     user_id=current_user.id)
        if project:
            project.recompute_progress()
        db.session.commit()
    except (CRMError, TaskError, ValueError, TypeError, KeyError) as e:
        db.session.rollback()
        return jsonify(ok=False, error=str(e)), 400
    warn = None
    if st != TaskStatus.TODO:
        try:
            log_activity(t, "STATUS_CHANGED",
                         before={"status": TaskStatus.TODO.value},
                         after={"status": st.value},
                         user_id=current_user.id)
            set_task_status(t, st.name, by_user_id=current_user.id)
        except CRMError as e:
            db.session.rollback()
            warn = "اتسجلت في «للقيام» لأن: " + str(e)
    return jsonify(ok=True, id=t.id, status=t.status.name, warn=warn)


# MARSOUD-TASKS-P45 - add a subtask straight from the parent's page
@bp.route("/<hid:task_id>/subtask", methods=["POST"])
@login_required
@require_permission("tasks.manage")
def subtask_add(task_id):
    parent = _task_or_403(task_id)
    role = _role()
    can_edit = _has_full_task_visibility() or current_user.id in assignee_ids_for(parent) \
        or (role == "project_manager" and parent.project_id in set(_pm_project_ids()))
    if not can_edit:
        return jsonify(ok=False, error="ليس لديك صلاحية على هذه المهمة"), 403
    try:
        title = " ".join((request.form.get("title") or "").split())[:200]
        if not title:
            raise CRMError("اكتب عنوان المهمة الفرعية")
        deadline = _parse_date(request.form.get("deadline"))
        ids = [u.id for u in parent.all_assignees if u is not None] or [current_user.id]
        t = Task(
            company_id=parent.company_id, title=title,
            project_id=parent.project_id, milestone_id=parent.milestone_id,
            assigned_to_id=ids[0], created_by_id=current_user.id,
            priority=TaskPriority.MEDIUM, status=TaskStatus.TODO,
            deadline=deadline,
        )
        from app.services.task_hierarchy import validate_parent, TaskHierarchyError
        try:
            p = validate_parent(t, parent.id)
        except TaskHierarchyError as e:
            raise CRMError(str(e))
        t.parent_task_id = p.id if p else None
        db.session.add(t)
        db.session.flush()
        set_assignees(t, ids, actor_id=current_user.id)
        log_activity(t, "CREATED",
                     after={"title": t.title, "ids": ids, "parent": parent.id},
                     user_id=current_user.id)
        if parent.project:
            parent.project.recompute_progress()
        db.session.commit()
    except (CRMError, TaskError, ValueError, TypeError, KeyError) as e:
        db.session.rollback()
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(
        ok=True, id=t.id, title=t.title,
        url=url_for("tasks.detail", task_id=t.id),
        status_url=url_for("tasks.status", task_id=t.id),
        status=t.status.name, label=t.status.label_ar,
        status_badge=t.status.badge_class,
        priority_label=t.priority.label_ar,
        priority_badge=t.priority.badge_class,
        deadline=t.deadline.isoformat() if t.deadline else "",
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
@require_permission("tasks.manage")
def new():
    cid = g.active_company.id
    projects = _company_projects()
    users = _company_users()
    if request.method == "POST":
        try:
            pid_raw = request.form.get("project_id") or None
            pid = int(pid_raw) if pid_raw else None
            project = None
            if pid:
                project = db.session.get(Project, pid)
                if not project or project.company_id != cid:
                    raise CRMError("المشروع غير موجود")

            assignee_ids = _parse_assignee_ids(request.form)
            if not assignee_ids:
                raise CRMError("يجب اختيار مكلَّف واحد على الأقل")

            milestone_raw = request.form.get("milestone_id") or None
            milestone_id = int(milestone_raw) if milestone_raw else None
            if milestone_id:
                if not project:
                    raise CRMError("لا يمكن ربط مرحلة بدون مشروع")
                m = db.session.get(Milestone, milestone_id)
                if not m or m.project_id != pid:
                    raise CRMError("المرحلة لا تنتمي لهذا المشروع")
            priority_str = request.form.get("priority", "MEDIUM")

            # MARSOUD-TASK-SCHEDULE (Abdelhamid 2026-07-11) — if the
            # user picked ONCE or DAILY, we DON'T create a Task now;
            # we insert a TaskSchedule row and let the daily cron
            # materialize it. Falls through to the normal Task-create
            # path for `NONE`.
            mode = (request.form.get("schedule_mode") or "NONE").upper()
            if mode in ("ONCE", "DAILY"):
                title = (request.form.get("title") or "").strip()
                if not title:
                    raise CRMError("عنوان المهمة مطلوب")
                start_d = _parse_date(
                    request.form.get("schedule_start_date"))
                end_d = _parse_date(
                    request.form.get("schedule_end_date")) \
                        if mode == "DAILY" else None
                if not start_d:
                    raise CRMError("تاريخ البدء مطلوب للجدولة")
                if mode == "DAILY" and not end_d:
                    raise CRMError("تاريخ الانتهاء مطلوب للتكرار اليومي")
                # MARSOUD-TASK-P73 — optional run time + exclusions
                _p73_time = (request.form.get("schedule_time") or "").strip() or None
                _p73_wd = []
                for _x in request.form.getlist("schedule_exclude_weekdays"):
                    if _x.isdigit() and 0 <= int(_x) <= 6 and int(_x) not in _p73_wd:
                        _p73_wd.append(int(_x))
                _p73_ex = []
                for _x in (request.form.get("schedule_exclude_dates") or "").split(","):
                    _d = _parse_date(_x.strip()) if _x.strip() else None
                    if _d and _d not in _p73_ex:
                        _p73_ex.append(_d)
                from app.services.task_schedules import (
                    create_schedule, ScheduleError,
                )
                try:
                    s = create_schedule(
                        company_id=cid,
                        created_by_id=current_user.id,
                        title=title,
                        description=_read_description(request.form),
                        priority=priority_str,
                        project_id=pid,
                        milestone_id=milestone_id,
                        notes=(request.form.get("notes") or "").strip()
                              or None,
                        assignee_ids=assignee_ids,
                        recurrence=mode,
                        start_date=start_d,
                        end_date=end_d,
                        run_time=_p73_time,
                        exclude_weekdays=_p73_wd if mode == "DAILY" else None,
                        exclude_dates=_p73_ex if mode == "DAILY" else None,
                    )
                except ScheduleError as e:
                    raise CRMError(str(e))
                if mode == "ONCE":
                    flash(f"تمت جدولة المهمة «{s.title}» "
                          f"لتاريخ {start_d.isoformat()}"
                          + (f" الساعة {_p73_time}" if _p73_time else ""), "success")
                else:
                    flash(f"تم إنشاء تكرار يومي للمهمة «{s.title}» "
                          f"من {start_d.isoformat()} إلى "
                          f"{end_d.isoformat()}"
                          + (f" الساعة {_p73_time}" if _p73_time else "")
                          + (f" (مستثنى: {len(_p73_wd)} أيام أسبوع و{len(_p73_ex)} تواريخ)"
                             if (_p73_wd or _p73_ex) else ""), "success")
                return redirect(_safe_next(url_for("tasks.index")))

            t = Task(
                company_id=cid,
                title=(request.form.get("title") or "").strip(),
                description=_read_description(request.form),
                project_id=pid,
                milestone_id=milestone_id,
                assigned_to_id=assignee_ids[0],
                created_by_id=current_user.id,
                priority=TaskPriority[priority_str],
                status=TaskStatus.TODO,
                deadline=_parse_date(request.form.get("deadline")),
                notes=(request.form.get("notes") or "").strip() or None,
            )
            if not t.title:
                raise CRMError("عنوان المهمة مطلوب")

            # MARSOUD-PARENT-CHILD-TASK-HIERARCHY (2026-08-09) —
            # optional parent. validate_parent enforces same-company
            # and (once t is persisted) no-self / no-cycle. task.id
            # is None here → self/descendant short-circuit; the
            # remaining checks (unknown id, cross-tenant) still fire.
            from app.services.task_hierarchy import (
                validate_parent, TaskHierarchyError,
            )
            try:
                parent = validate_parent(
                    t, request.form.get("parent_task_id"))
            except TaskHierarchyError as e:
                raise CRMError(str(e))
            t.parent_task_id = parent.id if parent else None

            db.session.add(t)
            db.session.flush()  # need t.id for the assignee rows

            set_assignees(t, assignee_ids, actor_id=current_user.id)
            log_activity(t, "CREATED",
                         after={"title": t.title, "ids": assignee_ids},
                         user_id=current_user.id)
            if project:
                project.recompute_progress()
            db.session.commit()

            # MARSOUD — multi-attachment upload at creation. Each file
            # goes through save_document() (same path the lead/project
            # uploads use), so size + extension validation is shared.
            # Failures on individual files don't roll back the task.
            uploaded = 0
            failed = []
            files = [fs for fs in request.files.getlist("attachments")
                     if fs and fs.filename]
            if files:
                from app.services.opsflow_extras import (
                    save_document, DocumentError,
                )
                from app.models import DocumentSourceType, DocumentVisibility
                for fs in files:
                    try:
                        save_document(
                            company_id=cid,
                            source_type=DocumentSourceType.TASK,
                            source_id=t.id,
                            file_storage=fs,
                            visibility=DocumentVisibility.INTERNAL,
                            uploaded_by_id=current_user.id,
                        )
                        uploaded += 1
                    except DocumentError as e:
                        failed.append(f"{fs.filename}: {e}")

            msg = f"تم إنشاء المهمة: {t.title}"
            if uploaded:
                msg += f" + {uploaded} مرفق"
            flash(msg, "success")
            for f in failed:
                flash(f"⚠ تعذّر رفع: {f}", "warning")
            return redirect(_safe_next(
                url_for("tasks.detail", task_id=t.id)))
        except (CRMError, TaskError, ValueError, TypeError, KeyError) as e:
            db.session.rollback()
            flash(str(e), "error")
    # MARSOUD-TASKS-P59 - /tasks/new?copy_from=<id> pre-fills the form from an existing
    # task the user is allowed to see (title, description, priority, notes, project,
    # milestone, assignees, parent). Deadline is left empty on purpose. Attachments,
    # comments and subtasks are NOT copied.
    _p59_src = None
    _p59_prefill = None
    _p59_assignees = []
    _p59_raw = (request.args.get("copy_from") or "").strip()
    if request.method == "GET" and _p59_raw.isdigit():
        try:
            _p59_src = _task_or_403(int(_p59_raw))
            _p59_prefill = {
                "id": _p59_src.id,
                "title": _p59_src.title or "",
                "description": _p59_src.description or "",
                "priority": _p59_src.priority.name if _p59_src.priority else "MEDIUM",
                "notes": _p59_src.notes or "",
                "milestone_id": _p59_src.milestone_id,
            }
            _p59_assignees = list(assignee_ids_for(_p59_src))
        except Exception:
            _p59_src = None
            _p59_prefill = None
            _p59_assignees = []
    # MARSOUD-TASKS-P61 - saved templates: list for the picker + /tasks/new?template=<id> prefill
    _p61_list = []
    _p61_project = None
    _p61_parent = None
    try:
        import json as _p61_json
        from sqlalchemy import text as _p61_text
        _p61_list = [{"id": _x[0], "name": _x[1]} for _x in db.session.execute(
            _p61_text("SELECT id, name FROM task_templates WHERE company_id = :c ORDER BY name"),
            {"c": cid}).fetchall()]
        _p61_raw = (request.args.get("template") or "").strip()
        if request.method == "GET" and _p61_raw.isdigit() and _p59_prefill is None:
            _p61_row = db.session.execute(
                _p61_text("SELECT id, name, payload_json FROM task_templates WHERE id = :i AND company_id = :c"),
                {"i": int(_p61_raw), "c": cid}).first()
            if _p61_row is not None:
                _pl = _p61_json.loads(_p61_row[2])
                _p61_uids = set(u.id for u in users)
                _p61_pids = set(p.id for p in projects)
                _p59_prefill = {
                    "id": None, "kind": "template", "tid": _p61_row[0], "name": _p61_row[1],
                    "title": _pl.get("title") or "",
                    "description": _pl.get("description") or "",
                    "priority": _pl.get("priority") or "MEDIUM",
                    "notes": _pl.get("notes") or "",
                    "milestone_id": _pl.get("milestone_id"),
                }
                _p59_assignees = [i for i in (_pl.get("assignee_ids") or []) if i in _p61_uids]
                if _pl.get("project_id") in _p61_pids:
                    _p61_project = _pl.get("project_id")
                _p61_parent = _pl.get("parent_task_id")
    except Exception:
        db.session.rollback()
        _p61_list = []
    selected_project = request.args.get("project_id") or (
        str(_p59_src.project_id) if _p59_src is not None and _p59_src.project_id else None)
    if selected_project is None and _p61_project:
        selected_project = str(_p61_project)
    # Map every project → its milestones so the form's milestone <select>
    # can swap options the instant the user picks a project. Without this
    # the dropdown only shows "— بدون —" because at GET time we don't
    # know which project they'll choose.
    milestones_by_project = {
        p.id: [{"id": m.id, "name": m.name} for m in p.milestones]
        for p in projects
    }
    initial_milestones = []
    if selected_project:
        try:
            initial_milestones = milestones_by_project.get(
                int(selected_project), [])
        except (TypeError, ValueError):
            initial_milestones = []
    # MARSOUD-PARENT-CHILD-TASK-HIERARCHY (2026-08-09) — parent
    # picker candidates + pre-selected parent from ?parent_task_id
    # (used by the "+ subtask" button on a parent's detail page).
    #
    # MARSOUD-TASK-PARENT-BY-PROJECT-01 (2026-09-17) — the picker
    # now filters by the currently-selected Project. `parent_choices`
    # still ships the initial list the server renders on page load
    # (either the "no-project" bucket or the picked-project bucket),
    # and `parents_by_project` ships every bucket so the JS in
    # form.html can switch the visible options on project change
    # without a round-trip.
    from app.services.task_hierarchy import (
        available_parents_for, parents_by_project_grouped,
    )
    _full_vis = _has_full_task_visibility()
    _pm_ids = _pm_project_ids() or None
    parents_by_project = parents_by_project_grouped(
        cid, current_user.id, _full_vis, _pm_ids)
    # Initial dropdown content = the bucket for the pre-selected
    # project (or "none" if no project). Matches whatever the JS
    # would show after the first `refreshParents()` call, so the
    # user sees the right list even before touching the picker.
    _initial_key = (str(selected_project)
                    if selected_project else "none")
    parent_choices = [
        {"id": t["id"], "title": t["title"]}
        for t in parents_by_project.get(_initial_key, [])
    ]
    raw_parent = (request.args.get("parent_task_id") or "").strip()
    selected_parent_id = int(raw_parent) if raw_parent.isdigit() else None
    if selected_parent_id is None and _p59_src is not None:
        selected_parent_id = _p59_src.parent_task_id
    if selected_parent_id is None and _p61_parent:
        selected_parent_id = _p61_parent
    return render_template("tasks/form.html",
                           task=None, prefill=_p59_prefill, task_templates=_p61_list, projects=projects, users=users,
                           priorities=TaskPriority,
                           milestones=initial_milestones,
                           milestones_by_project=milestones_by_project,
                           selected_project=selected_project,
                           selected_assignee_ids=_p59_assignees,
                           parent_choices=parent_choices,
                           parents_by_project=parents_by_project,
                           selected_parent_id=selected_parent_id)


@bp.route("/<hid:task_id>")
@login_required
@require_permission("tasks.view")
def detail(task_id):
    t = _task_or_403(task_id)
    from app.services.opsflow_extras import documents_for
    from app.services.tasks_extras import activity_description
    # MARSOUD-PARENT-CHILD-TASK-HIERARCHY (2026-08-09) — parent
    # chip + subtasks section + hierarchy breadcrumb.
    from app.services.task_hierarchy import breadcrumb
    docs = documents_for("TASK", t.id)
    role = _role()
    can_edit = _has_full_task_visibility() or current_user.id in assignee_ids_for(t) \
        or (role == "project_manager"
            and t.project_id in set(_pm_project_ids()))
    return render_template(
        "tasks/detail.html",
        task=t, statuses=TaskStatus, priorities=TaskPriority,
        docs=docs, can_edit=can_edit,
        users=_company_users(),
        current_assignee_ids=assignee_ids_for(t),
        activity_description=activity_description,
        parent=t.parent,
        subtasks=list(t.subtasks),
        breadcrumb=breadcrumb(t),
        p42_days=_p42_days(t),
    )


@bp.route("/<hid:task_id>/edit", methods=["GET", "POST"])
@login_required
@require_permission("tasks.manage")
def edit(task_id):
    t = _task_or_403(task_id)
    cid = g.active_company.id
    projects = _company_projects()
    users = _company_users()
    if request.method == "POST":
        try:
            new_title = (request.form.get("title") or t.title).strip()
            new_desc = _read_description(request.form)
            # MARSOUD-TASK-EDIT-PROJECT-STAGE (2026-08-06) — before this
            # ticket the edit form ignored project_id (the template also
            # disabled the <select> and re-submitted the current value
            # from a hidden input, keeping the two layers consistent).
            # A user who created a task without picking a project had no
            # way to add one later. Now we resolve the new project the
            # same way new() does (line 509-512 above) — company-scope
            # check, unknown id raises. The milestone_id check below
            # runs against the NEW project so a coordinated
            # project + stage swap works atomically.
            pid_raw = request.form.get("project_id") or None
            new_pid = int(pid_raw) if pid_raw else None
            new_project = None
            if new_pid:
                new_project = db.session.get(Project, new_pid)
                if not new_project or new_project.company_id != cid:
                    raise CRMError("المشروع غير موجود")
            milestone_raw = request.form.get("milestone_id") or None
            new_milestone = int(milestone_raw) if milestone_raw else None
            if new_milestone:
                # Milestone must belong to the project the caller is
                # picking in this same request — not the OLD project.
                # Same rule new() enforces at line 520-525.
                if not new_project:
                    raise CRMError("لا يمكن ربط مرحلة بدون مشروع")
                m = db.session.get(Milestone, new_milestone)
                if not m or m.project_id != new_pid:
                    raise CRMError("المرحلة لا تنتمي لهذا المشروع")
            priority_str = request.form.get("priority", t.priority.value)
            new_priority = TaskPriority[priority_str]
            new_deadline = _parse_date(request.form.get("deadline"))

            ids = _parse_assignee_ids(request.form)
            if not ids:
                raise TaskError("يجب اختيار مكلَّف واحد على الأقل")

            if new_title != t.title:
                log_activity(t, "TITLE_CHANGED",
                             before={"title": t.title},
                             after={"title": new_title})
                t.title = new_title
            if new_desc != t.description:
                if _can_edit_description(t):
                    log_activity(t, "DESCRIPTION_CHANGED",
                                 before={"description": (t.description or "")[:200]},
                                 after={"description": (new_desc or "")[:200]})
                    t.description = new_desc
                else:
                    flash("لا يمكن تعديل الوصف — هذا الحقل محجوز لمن أنشأ المهمة فقط.",
                          "warning")
            if new_priority != t.priority:
                log_activity(t, "PRIORITY_CHANGED",
                             before={"priority": t.priority.value},
                             after={"priority": new_priority.value})
                t.priority = new_priority
            if new_deadline != t.deadline:
                log_activity(t, "DEADLINE_CHANGED",
                             before={"deadline": str(t.deadline) if t.deadline else None},
                             after={"deadline": str(new_deadline) if new_deadline else None})
                t.deadline = new_deadline
            # Both project and milestone get logged and applied together
            # so the activity feed shows the pair moved atomically — a
            # reviewer looking at "PROJECT_CHANGED from X to Y" doesn't
            # have to hunt for a separate MILESTONE_CHANGED to know the
            # stage came along with it.
            old_pid = t.project_id
            if new_pid != old_pid:
                log_activity(t, "PROJECT_CHANGED",
                             before={"project_id": old_pid},
                             after={"project_id": new_pid})
                t.project_id = new_pid
            if new_milestone != t.milestone_id:
                log_activity(t, "MILESTONE_CHANGED",
                             before={"milestone_id": t.milestone_id},
                             after={"milestone_id": new_milestone})
                t.milestone_id = new_milestone
            # MARSOUD-PARENT-CHILD-TASK-HIERARCHY (2026-08-09) —
            # validate_parent is the single home for the
            # same-company + no-cycle rules (see docstring on
            # services/task_hierarchy.py:validate_parent). Wrap
            # its Arabic message as CRMError so the existing
            # rollback / flash branch below handles it uniformly
            # with the project + milestone validation.
            from app.services.task_hierarchy import (
                validate_parent, TaskHierarchyError,
            )
            try:
                new_parent = validate_parent(
                    t, request.form.get("parent_task_id"))
            except TaskHierarchyError as e:
                raise CRMError(str(e))
            new_parent_id = new_parent.id if new_parent else None
            if t.parent_task_id != new_parent_id:
                log_activity(t, "PARENT_CHANGED",
                             before={"parent_task_id": t.parent_task_id},
                             after={"parent_task_id": new_parent_id})
                t.parent_task_id = new_parent_id
            t.notes = (request.form.get("notes") or "").strip() or None

            db.session.flush()
            set_assignees(t, ids, actor_id=current_user.id)
            # When a task moves between projects BOTH sides need their
            # completion bar recomputed — the old project just lost a
            # task, the new one just gained one. Fetching by id (not
            # via the ORM relationship) so a None old_pid is skipped
            # cleanly.
            if new_pid != old_pid:
                for pid in (old_pid, new_pid):
                    if pid:
                        p = db.session.get(Project, pid)
                        if p:
                            p.recompute_progress()
            db.session.commit()

            # MARSOUD-TASK-NOTIFY-CREATOR — full edit doesn't route
            # through apply_inline_edit, so ping every watcher
            # (assignees + creator, minus the actor) once here.
            # watchers_for's `exclude` handles the self-ping guard;
            # we do NOT gate on "actor is creator" here — that would
            # silently drop the assignee's ping when the creator
            # is the one editing.
            try:
                from app.services.tasks_extras import (
                    _notify, watchers_for,
                )
                from app.models import NotificationKind
                for rid in watchers_for(t, exclude={current_user.id}):
                    _notify(rid, company_id=t.company_id,
                             kind=NotificationKind.TASK_UPDATED,
                             title=f"✏️ تحديث على مهمة: {t.title}",
                             body=None,
                             link_url=f"/tasks/{encode_id(t.id)}",
                             task=t)
                db.session.commit()
            except Exception:
                import logging
                logging.getLogger("ledgeros.tasks").exception(
                    "watcher notify on full edit failed")

            flash("تم حفظ التعديلات", "success")
            return redirect(_safe_next(
                url_for("tasks.detail", task_id=t.id)))
        # CRMError comes from the project/milestone validation added
        # for MARSOUD-TASK-EDIT-PROJECT-STAGE (2026-08-06). Without it
        # in the tuple a cross-tenant or mismatched-stage POST would
        # 500 instead of flashing back.
        except (TaskError, CRMError, ValueError, TypeError, KeyError) as e:
            db.session.rollback()
            flash(str(e), "error")
    # Same shape new() ships (line 647-650 above) — the client-side
    # cascade in form.html:170-193 keys off this map to swap the Stage
    # <select> options the moment the user picks a different project.
    # Passing it here (previously only new() did) is what lets the
    # edit page cascade at all.
    milestones_by_project = {
        p.id: [{"id": m.id, "name": m.name} for m in p.milestones]
        for p in projects
    }
    # MARSOUD-PARENT-CHILD-TASK-HIERARCHY (2026-08-09) — picker
    # feeds the <select name="parent_task_id"> in form.html;
    # excludes self + descendants so the user can't build a cycle
    # by picking (see services/task_hierarchy.py).
    #
    # MARSOUD-TASK-PARENT-BY-PROJECT-01 (2026-09-17) — same
    # project-filter as `new()`. Initial dropdown shows only the
    # task's current-project bucket; JS switches on project change.
    from app.services.task_hierarchy import (
        available_parents_for, parents_by_project_grouped,
    )
    _full_vis = _has_full_task_visibility()
    _pm_ids = _pm_project_ids() or None
    parents_by_project = parents_by_project_grouped(
        cid, current_user.id, _full_vis, _pm_ids,
        exclude_task=t)
    _initial_key = str(t.project_id) if t.project_id else "none"
    parent_choices = [
        {"id": tt["id"], "title": tt["title"]}
        for tt in parents_by_project.get(_initial_key, [])
    ]
    return render_template("tasks/form.html",
                           task=t, projects=projects, users=users,
                           priorities=TaskPriority,
                           milestones=t.project.milestones if t.project else [],
                           milestones_by_project=milestones_by_project,
                           selected_assignee_ids=list(assignee_ids_for(t)),
                           parent_choices=parent_choices,
                           parents_by_project=parents_by_project,
                           selected_parent_id=t.parent_task_id)


@bp.route("/<hid:task_id>/status", methods=["POST"])
@login_required
@require_permission("tasks.view")
def status(task_id):
    t = _task_or_403(task_id)
    # MARSOUD-TASKS-P33 - board drag & drop talks to this route with fetch()
    _p33_ajax = request.headers.get("X-Requested-With") == "fetch"
    _p33_err = None
    try:
        new_status = request.form.get("new_status")
        try:
            new_enum = TaskStatus[new_status]
        except (KeyError, TypeError):
            raise CRMError("حالة غير صالحة")
        if new_enum != t.status:
            log_activity(t, "STATUS_CHANGED",
                         before={"status": t.status.value},
                         after={"status": new_enum.value},
                         user_id=current_user.id)
        set_task_status(t, new_status, by_user_id=current_user.id)
        if not _p33_ajax:
            flash(f"تم تحديث الحالة إلى: {t.status.label_ar}", "success")
    except CRMError as e:
        _p33_err = str(e)
        if not _p33_ajax:
            flash(str(e), "error")
    if _p33_ajax:
        from flask import jsonify as _p33_jsonify
        if _p33_err:
            db.session.rollback()
            return _p33_jsonify(ok=False, error=_p33_err), 400
        return _p33_jsonify(ok=True, label=t.status.label_ar, status=t.status.name)
    # MARSOUD-TASK-CONTEXT — the legacy `return_to=kanban` sentinel
    # kept meaning "go back to /tasks/". _safe_next() now also
    # accepts a full URL path so the Kanban card status form can
    # send the exact scoped URL (e.g. /tasks/?scope=employees&user_id=15)
    # and land the user back inside the same drill-down.
    rt = request.form.get("return_to", "")
    if rt == "kanban":
        return redirect(url_for("tasks.index"))
    return redirect(_safe_next(url_for("tasks.detail", task_id=t.id)))


# ─── MARSOUD-67 + PERM-FIX (PM scope): full task delete (owner/admin) ──
@bp.route("/<hid:task_id>/delete", methods=["POST"])
@login_required
@require_permission("tasks.delete")
def delete(task_id):
    """Hard-delete a task + all its dependents in one transaction:
    attachments (files on disk + documents rows), comments, activity
    log, assignee m2m rows, then the task row itself. Gated to
    owner/admin via the dedicated `tasks.delete` permission so a
    project_manager assigned to a task cannot delete it — only edit."""
    t = _task_or_403(task_id)
    try:
        delete_task_fully(t)
        flash("تم حذف المهمة وكل ما يتعلق بها", "success")
    except Exception as e:
        from flask import current_app
        current_app.logger.exception("delete_task_fully failed for %s", task_id)
        flash(f"تعذّر حذف المهمة: {e}", "error")
        return redirect(url_for("tasks.detail", task_id=task_id))
    # MARSOUD-TASK-CONTEXT — return_to lands the user back on whichever
    # list they came from (employee drill-down, project detail, etc)
    # instead of forcing them to the default 'mine' Kanban.
    return redirect(_safe_next(url_for("tasks.index")))


# ─── MARSOUD-TASK-ARCHIVE-01: archive lifecycle ──────────────────────────
@bp.route("/<hid:task_id>/archive", methods=["POST"])
@login_required
@require_permission("tasks.archive")
def archive(task_id):
    """Soft-archive a single task. Owner/admin only."""
    from app.services.task_archive import archive_task
    t = _task_or_403(task_id)
    if archive_task(t, actor_id=current_user.id):
        flash(f"تم أرشفة المهمة: {t.title}", "success")
    else:
        flash("المهمة مؤرشفة بالفعل", "info")
    return redirect(request.referrer or url_for("tasks.index"))


@bp.route("/archive-all-done", methods=["POST"])
@login_required
@require_permission("tasks.archive")
def archive_all_done():
    """Archive every DONE + non-archived task in the company."""
    from app.services.task_archive import archive_all_done_in_company
    n = archive_all_done_in_company(g.active_company.id,
                                     actor_id=current_user.id)
    flash(f"تم أرشفة {n} مهمة مكتملة", "success")
    return redirect(request.referrer or url_for("tasks.index"))


@bp.route("/<hid:task_id>/unarchive", methods=["POST"])
@login_required
@require_permission("tasks.archive")
def unarchive(task_id):
    """Restore an archived task to the board."""
    from app.services.task_archive import unarchive_task
    t = db.session.get(Task, task_id)
    if not t or t.company_id != g.active_company.id:
        abort(404)
    if unarchive_task(t):
        flash(f"تم استعادة المهمة: {t.title}", "success")
    else:
        flash("المهمة ليست مؤرشفة", "info")
    return redirect(request.referrer or url_for("tasks.archive_list"))


@bp.route("/archive", methods=["GET"])
@login_required
@require_permission("tasks.archive")
def archive_list():
    """Read-only listing of archived tasks. Owner/admin only."""
    archived = Task.query.filter(
        Task.company_id == g.active_company.id,
        Task.archived_at.isnot(None),
    ).order_by(Task.archived_at.desc()).all()
    return render_template("tasks/archive.html", tasks=archived)


# ── MARSOUD-TASK-ARCHIVE-MINE (2026-08-08) — personal archive ─────
@bp.route("/archive/mine", methods=["GET"])
@login_required
@require_permission("tasks.view")
def archive_mine():
    """Personal archive: only the current user's own archived tasks
    (assignee OR m2m member OR creator scope — the same union used
    by the non-owner Kanban view). Every business role gets this;
    the visibility scope is enforced in the query, NOT the
    permission (which would leak everyone else's rows if loosened).
    """
    from app.services.task_archive import my_archived_tasks
    rows = my_archived_tasks(
        g.active_company.id, current_user.id).all()
    return render_template("tasks/archive_mine.html", tasks=rows)


@bp.route("/<hid:task_id>/unarchive-mine", methods=["POST"])
@login_required
@require_permission("tasks.view")
def unarchive_mine(task_id):
    """Self-restore. 404 (not 403) on a stranger's task id so the
    archive stays opaque about existence."""
    from app.services.task_archive import (
        unarchive_task, can_restore_mine,
    )
    t = db.session.get(Task, task_id)
    if (t is None
        or t.company_id != g.active_company.id
        or not can_restore_mine(t, current_user.id)):
        abort(404)
    unarchive_task(t, actor_id=current_user.id)
    flash(f"↩ تم استعادة المهمة: {t.title}", "success")
    return redirect(url_for("tasks.archive_mine"))


# ─── Inline field edits (AJAX form posts) ────────────────────────────────
@bp.route("/<hid:task_id>/inline", methods=["POST"])
@login_required
@require_permission("tasks.view")
def inline_edit(task_id):
    t = _task_or_403(task_id)
    # MARSOUD-RICH-TEXT-EDITOR-01 — the inline description edit
    # comes via the same rich-text editor macro, so sanitize before
    # apply_inline_edit sees it. `desc_in = None` when the field
    # wasn't submitted (partial update); an EMPTY submitted field
    # is a distinct signal that the user cleared the description.
    _raw_desc = request.form.get("description")
    if _raw_desc is None:
        desc_in = None
    else:
        desc_in = sanitize_html(_raw_desc).strip() or ""
    # MARSOUD — description is creator-only. Silently drop the submitted
    # value when a non-creator sends it (the editor form is hidden in the
    # template, but defence-in-depth covers direct POSTs).
    if desc_in is not None and not _can_edit_description(t):
        desc_in = None
        flash("لا يمكن تعديل الوصف — هذا الحقل محجوز لمن أنشأ المهمة فقط.",
              "warning")
    try:
        apply_inline_edit(
            t,
            title=request.form.get("title"),
            description=desc_in,
            priority=request.form.get("priority"),
            deadline=request.form.get("deadline"),
            status=request.form.get("status"),
            user_id=current_user.id,
        )
        flash("تم الحفظ", "success")
    except TaskError as e:
        flash(str(e), "error")
    return redirect(url_for("tasks.detail", task_id=task_id))


@bp.route("/<hid:task_id>/assignees", methods=["POST"])
@login_required
@require_permission("tasks.view")
def update_assignees(task_id):
    t = _task_or_403(task_id)
    ids = _parse_assignee_ids(request.form)
    try:
        set_assignees(t, ids, actor_id=current_user.id)
        flash("تم تحديث المكلَّفين", "success")
    except TaskError as e:
        flash(str(e), "error")
    return redirect(url_for("tasks.detail", task_id=task_id))


# ─── Comments ─────────────────────────────────────────────────────────────
@bp.route("/<hid:task_id>/comments", methods=["POST"])
@login_required
@require_permission("tasks.view")
def comment_add(task_id):
    t = _task_or_403(task_id)
    content = request.form.get("content", "")
    try:
        add_comment(t, content, user_id=current_user.id)
        # MARSOUD-MENTIONS — parse @-tokens and notify. Errors are
        # logged but not raised so a broken email delivery can't
        # roll back the comment insert.
        try:
            from app.services.mentions import (
                parse_mention_ids, notify_mentions,
            )
            ids = parse_mention_ids(content)
            if ids:
                notify_mentions(
                    actor_user_id=current_user.id,
                    mentioned_user_ids=ids,
                    company_id=t.company_id,
                    entity_kind="task",
                    entity_label=f"مهمة: {t.title}",
                    # MARSOUD-MENTION-EMAIL-FIX (2026-08-13) —
                    # _external=True so the email button is a
                    # clickable absolute URL, not a relative
                    # path that Gmail refuses to render.
                    link_url=(
                        url_for("tasks.detail", task_id=t.id,
                                 _external=True)
                        + "#comments"
                    ),
                    snippet=content,
                )
        except Exception:
            import logging
            logging.getLogger("marsoud.mentions").exception(
                "mention fan-out failed on task %s", t.id,
            )
        flash("تم إضافة التعليق", "success")
    except TaskError as e:
        flash(str(e), "error")
    return redirect(url_for("tasks.detail", task_id=task_id) + "#comments")


# ─── Team statistics ─────────────────────────────────────────────────────
@bp.route("/stats")
@login_required
@require_permission("tasks.view")
def stats():
    """MARSOUD — analytics-grade team-stats page.

    Query string:
      range=7|30|90|all  — restricts the count buckets to tasks created
                           within that window (velocity_30d ignores this).
    """
    from datetime import datetime, timedelta
    role = _role()
    cid = g.active_company.id

    range_arg = (request.args.get("range") or "all").lower()
    days_map = {"7": 7, "30": 30, "90": 90}
    since = None
    if range_arg in days_map:
        since = datetime.utcnow() - timedelta(days=days_map[range_arg])

    data = team_stats(cid, since=since)
    rows = data["rows"]
    if not _has_full_task_visibility() and role != "project_manager":
        rows = [r for r in rows if r["user"] and r["user"].id == current_user.id]
    return render_template(
        "tasks/stats.html",
        rows=rows,
        closed_per_week=data["closed_per_week"],
        status_dist=data["status_dist"],
        role=role, today=date.today(),
        range_arg=range_arg,
    )


# ─── MARSOUD-TASKS-P61: saved task templates ──────────────────────────────
@bp.route("/<hid:task_id>/save-template", methods=["POST"])
@login_required
@require_permission("tasks.manage")
def save_template(task_id):
    import json as _json
    from sqlalchemy import text as _text
    t = _task_or_403(task_id)
    cid = g.active_company.id
    name = ((request.form.get("name") or "").strip() or (t.title or "قالب"))[:120]
    payload = {
        "title": t.title or "",
        "description": t.description or "",
        "priority": t.priority.name if t.priority else "MEDIUM",
        "notes": t.notes or "",
        "project_id": t.project_id,
        "milestone_id": t.milestone_id,
        "parent_task_id": t.parent_task_id,
        "assignee_ids": list(assignee_ids_for(t)),
    }
    try:
        n = db.session.execute(_text("SELECT COUNT(*) FROM task_templates WHERE company_id = :c"),
                               {"c": cid}).scalar() or 0
        if n >= 200:
            flash("وصلت للحد الأقصى من القوالب (200). احذف قالب قديم الأول.", "warning")
            return redirect(url_for("tasks.detail", task_id=task_id))
        db.session.execute(
            _text("INSERT INTO task_templates (company_id, name, payload_json, created_by_id, created_at) "
                  "VALUES (:c, :n, :p, :u, :t)"),
            {"c": cid, "n": name, "p": _json.dumps(payload, ensure_ascii=False),
             "u": current_user.id, "t": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")})
        db.session.commit()
        flash("تم حفظ القالب «%s». هتلاقيه في قائمة «ابدأ من قالب» عند إنشاء مهمة جديدة." % name, "success")
    except Exception:
        db.session.rollback()
        from flask import current_app
        current_app.logger.exception("save_template failed for task %s", task_id)
        flash("تعذّر حفظ القالب", "error")
    return redirect(url_for("tasks.detail", task_id=task_id))


@bp.route("/templates/<hid:tid>/delete", methods=["POST"])
@login_required
@require_permission("tasks.manage")
def template_delete(tid):
    from sqlalchemy import text as _text
    try:
        db.session.execute(_text("DELETE FROM task_templates WHERE id = :i AND company_id = :c"),
                           {"i": tid, "c": g.active_company.id})
        db.session.commit()
        flash("تم حذف القالب", "success")
    except Exception:
        db.session.rollback()
        flash("تعذّر حذف القالب", "error")
    return redirect(url_for("tasks.new"))


# ═══ MARSOUD-TASK-P73 — quick create project / milestone from the task form ═══
from flask import jsonify as _p73_jsonify


def _p73_user_name(u):
    return (getattr(u, "name", None) or getattr(u, "full_name", None)
            or getattr(u, "email", None) or ("#%s" % getattr(u, "id", "?")))


def _p73_managers():
    from app.routes.projects import _project_managers
    out = []
    try:
        raw = _project_managers() or []
    except Exception:
        raw = []
    for x in raw:
        u = x[0] if isinstance(x, (tuple, list)) else x
        if getattr(u, "id", None):
            out.append({"id": u.id, "name": _p73_user_name(u)})
    if not out:
        out = [{"id": current_user.id, "name": _p73_user_name(current_user)}]
    return out


@bp.route("/quick/options")
@login_required
@require_permission("projects.create")
def quick_options():
    from app.models.partner import Customer
    from app.models.crm import Project
    cid = g.active_company.id
    customers = [{"id": c.id, "name": c.name}
                 for c in Customer.query.filter_by(company_id=cid)
                 .order_by(Customer.name).all()]
    pms = _p73_managers()
    ids = [m["id"] for m in pms]
    types = [r[0] for r in db.session.query(Project.type)
             .filter(Project.company_id == cid, Project.type.isnot(None))
             .distinct().limit(20).all() if r[0]]
    return _p73_jsonify({
        "ok": True, "customers": customers, "managers": pms,
        "manager_id": current_user.id if current_user.id in ids else ids[0],
        "types": types,
    })


@bp.route("/quick/project", methods=["POST"])
@login_required
@require_permission("projects.create")
def quick_project():
    from app.models.partner import Customer
    from app.models.crm import Project, ProjectStatus, ProjectStatusEvent
    cid = g.active_company.id
    try:
        name = (request.form.get("name") or "").strip()
        ptype = (request.form.get("type") or "").strip()
        if not name or not ptype:
            raise CRMError("اسم المشروع والنوع مطلوبان")
        customer_id = int(request.form.get("customer_id") or 0)
        cust = db.session.get(Customer, customer_id)
        if not cust or cust.company_id != cid:
            raise CRMError("العميل غير موجود في هذه الشركة")
        manager_id = int(request.form.get("manager_id") or 0)
        ok_ids = [m["id"] for m in _p73_managers()]
        if manager_id not in ok_ids:
            raise CRMError("مدير المشروع غير صالح")
        sd = _parse_date(request.form.get("start_date"))
        ed = _parse_date(request.form.get("end_date"))
        if not sd or not ed:
            raise CRMError("تواريخ البداية والنهاية مطلوبة")
        if ed <= sd:
            raise CRMError("تاريخ النهاية يجب أن يكون بعد البداية")
        from app.services.numbering import next_number
        p = Project(
            company_id=cid, number=next_number(cid, "PROJECT"),
            name=name, customer_id=customer_id, type=ptype,
            manager_id=manager_id, start_date=sd, end_date=ed,
            status=ProjectStatus.PLANNING,
        )
        db.session.add(p)
        db.session.flush()
        db.session.add(ProjectStatusEvent(
            project_id=p.id, from_status=None,
            to_status=ProjectStatus.PLANNING,
            changed_by_id=current_user.id, note="إنشاء المشروع",
        ))
        db.session.commit()
        return _p73_jsonify({"ok": True, "id": p.id, "name": p.name})
    except (CRMError, ValueError, TypeError) as e:
        db.session.rollback()
        return _p73_jsonify({"ok": False, "error": str(e) or "بيانات غير صحيحة"}), 400


@bp.route("/quick/milestone", methods=["POST"])
@login_required
@require_permission("projects.manage")
def quick_milestone():
    from app.routes.projects import _project_or_403, _user_can_edit_project
    try:
        pid = int(request.form.get("project_id") or 0)
    except (TypeError, ValueError):
        pid = 0
    p = _project_or_403(pid)
    if not _user_can_edit_project(p):
        return _p73_jsonify({"ok": False, "error": "مش مسموح لك تعدّل المشروع ده"}), 403
    name = (request.form.get("name") or "").strip()
    if not name:
        return _p73_jsonify({"ok": False, "error": "اسم المرحلة مطلوب"}), 400
    next_order = (db.session.query(db.func.coalesce(db.func.max(Milestone.order), 0))
                  .filter_by(project_id=p.id).scalar() or 0) + 1
    m = Milestone(project_id=p.id, name=name,
                  target_date=_parse_date(request.form.get("target_date")),
                  order=next_order)
    db.session.add(m)
    db.session.commit()
    return _p73_jsonify({"ok": True, "id": m.id, "name": m.name, "project_id": p.id})
