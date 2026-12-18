"""MARSOUD-MOBILE-TKT-01 (2026-08-18) — JSON APIs for the three
mobile modules the ticket lists that had no /api/v1 coverage
yet: CRM Leads, Meetings, and Schedules.

Three thin blueprints mounted under /api/v1/my/{leads,meetings,
schedules}. Each blueprint installs the shared bearer-token
gate via `install_api_guard(bp)` — identical pattern to
`api_v1_notifications.py` and `api_v1_me.py`. All queries are
scoped to (current_user, g.active_company); the mobile app only
ever sees the caller's own data (or company data the caller has
permission to read).

Business logic reuses:
  · `app/services/crm.py::change_lead_status` for status
    transitions (event log + notification fanout already
    handled there).
  · `LeadActivity` model directly for activity inserts (no
    service helper yet — thin wrapper here).
  · `CalendarEvent` model for manual meeting creation.
  · `TaskSchedule` model for recurring-task schedules.

None of the routes require a new permission — visibility rules
follow the existing web patterns: leads are visible to their
assigned rep + everyone with `leads.view`; meetings/schedules
are per-user by default.
"""
from datetime import datetime, timedelta

from flask import Blueprint, current_app, jsonify, request, g
from flask_login import current_user

from app import db
from app.models import (
    Lead, LeadStatus, LeadStatusEvent, CalendarEvent, User,
)
from app.models.crm_expansion import LeadActivity, LeadActivityType
from app.models.task_schedule import TaskSchedule
from app.services.api_guard import install_api_guard


# ─── Helpers ──────────────────────────────────────────────────────────
def _err(msg, status=400, extra=None):
    body = {"error": msg}
    if extra:
        body.update(extra)
    r = jsonify(body)
    r.status_code = status
    return r


def _iso(dt):
    from app.services.time import iso_utc
    return iso_utc(dt)


def _body():
    return request.get_json(silent=True) or request.form or {}


def _parse_dt(raw):
    """ISO-8601 or 'YYYY-MM-DD HH:MM' → naive UTC datetime, or None.

    MARSOUD-REALTIME-SPEED-01 — storage is naive UTC. An aware input
    (``Z``/offset) is converted to UTC; a naive input is what the
    user picked on the phone, i.e. company-local wall time, and goes
    through to_utc_from_company exactly like the web forms. The old
    code stored naive local as-is (3h late in Riyadh) and returned
    aware datetimes into naive columns.
    """
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    parsed = None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(s, fmt)
            break
        except ValueError:
            continue
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            return None
    if parsed.tzinfo is not None:
        from datetime import timezone
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    from app.services.time import to_utc_from_company
    return to_utc_from_company(parsed, g.get("active_company"))


def _abs_doc_url(rel):
    """MARSOUD-MOBILE-LEAD-FILES-01 — turn a `/static/docs/...`
    relative path stored on a Lead into an absolute URL the phone
    can hit.  Returns None for empty/None inputs so the mobile can
    skip rendering the section.  Preserves the URL as-is if it's
    already absolute (external CDN case)."""
    if not rel or not str(rel).strip():
        return None
    s = str(rel).strip()
    if s.startswith("http://") or s.startswith("https://"):
        return s
    base = (current_app.config.get("SITE_URL") or "").rstrip("/")
    return f"{base}/{s.lstrip('/')}" if base else s


def _lead_brief(lead):
    return {
        "id": lead.id,
        "number": lead.number,
        "client_name": lead.client_name,
        "email": lead.email,
        "phone": lead.phone,
        "whatsapp_username": getattr(lead, "whatsapp_username", None),
        "service_needed": lead.service_needed,
        "status": lead.status.value if lead.status else None,
        "status_label_ar":
            lead.status.label_ar if lead.status else None,
        "status_badge":
            lead.status.badge_class if lead.status else None,
        "assigned_to_id": lead.assigned_to_id,
        "next_meeting":
            _iso(lead.next_meeting),
        "expected_value":
            float(lead.expected_value)
            if lead.expected_value is not None else None,
        "created_at":
            _iso(lead.created_at),
    }


def _lead_activity_brief(a, attachments=None):
    """attachments: optional pre-fetched list of Document rows tied
    to this activity (source_type='LEAD_ACTIVITY', source_id=a.id).
    Callers that walk N activities should batch-fetch to avoid a
    per-row query — see `lead_detail` for the pattern."""
    return {
        "id": a.id,
        "type": a.type.value if a.type else None,
        "type_label_ar":
            a.type.label_ar if a.type else None,
        "type_icon":
            a.type.icon if a.type else None,
        "subject": a.subject,
        "body": a.body,
        "outcome": getattr(a, "outcome", None),
        "activity_date":
            _iso(a.activity_date),
        "follow_up_date":
            _iso(a.follow_up_date),
        "attachments": [
            {
                "id": d.id,
                "name": d.name,
                "url": _abs_doc_url(d.file_path),
                "mimetype": d.mimetype,
                "size_bytes": d.size_bytes,
            }
            for d in (attachments or [])
        ],
    }


def _lead_event_brief(ev):
    return {
        "id": ev.id,
        "from_status":
            ev.from_status.value if ev.from_status else None,
        "to_status":
            ev.to_status.value if ev.to_status else None,
        "to_status_label_ar":
            ev.to_status.label_ar if ev.to_status else None,
        "note": ev.note,
        "created_at":
            _iso(ev.created_at),
    }


# ══════════════════════════════════════════════════════════════════════
#  A. Leads  — /api/v1/my/leads
# ══════════════════════════════════════════════════════════════════════
leads_bp = Blueprint("api_v1_leads", __name__)
install_api_guard(leads_bp)


@leads_bp.route("/stages", methods=["GET"])
def leads_stages():
    """Return every LeadStatus value with its Arabic label + badge
    class so the mobile UI can render filter chips + a status
    picker without hard-coding the enum."""
    from app.services.http_cache import etag_jsonify
    return etag_jsonify({
        "stages": [
            {
                "code": s.value,
                "label_ar": s.label_ar,
                "badge_class": s.badge_class,
            }
            for s in LeadStatus
        ]
    }, max_age=3600)


@leads_bp.route("", methods=["POST"])
def lead_create():
    """MARSOUD-MOBILE-LEAD-CREATE-01 (2026-09-03) — create a new
    Lead from the mobile app. Mirrors the web-side `leads.new`
    handler in `app/routes/leads.py` so a lead added from the
    phone is indistinguishable from one added on the desktop:
    same required fields, same per-company display number
    (L-####), same auto-created primary Contact, same NEW_LEAD
    LeadStatusEvent so the pipeline history is complete.

    Contract:
      · Required: client_name, phone, service_needed
      · Optional: assigned_to_id (default = current_user),
        lead_type, source, notes, request_description,
        sales_action_required, expected_value, next_meeting,
        campaign_id
      · Returns: 201 {ok, lead: _lead_brief(...)}
                 400 missing required / invalid enum / bad assignee
                 403 caller lacks leads.manage
    """
    from app.services.permissions import has_permission
    from app.services.crm import ensure_primary_contact
    from app.services.numbering import next_number
    if not has_permission("leads.manage"):
        return _err("forbidden", 403)

    body = _body()
    client_name = (body.get("client_name") or "").strip()
    phone = (body.get("phone") or "").strip()
    # Item 12: systems multi-select like the web form; service_needed
    # is derived from it when not sent as free text.
    from app.services.lead_options import (
        parse_selected, parse_single, dumps_list)
    _systems = parse_selected(
        g.active_company.id, "system",
        body.get("systems_needed") or [])
    service_needed = (body.get("service_needed") or "").strip() \
        or "، ".join(_systems)
    if not client_name or not phone or not service_needed:
        return _err(
            "الاسم والهاتف والخدمة حقول مطلوبة", 400,
            {"required": ["client_name", "phone", "service_needed"]})

    email = (body.get("email") or "").strip().lower() or None
    notes = (body.get("notes") or "").strip() or None
    request_description = (
        body.get("request_description") or "").strip() or None
    sales_action_required = (
        body.get("sales_action_required") or "").strip() or None

    # assigned_to_id: caller (default) or an explicit teammate id
    # that actually belongs to the active company.
    assigned_raw = body.get("assigned_to_id")
    if assigned_raw in (None, "", 0):
        assigned_id = current_user.id
    else:
        try:
            assigned_id = int(assigned_raw)
        except (TypeError, ValueError):
            return _err("invalid_assignee", 400)
        # Confirm the target user is in the active company. Reuse
        # the company_users list rather than importing web helpers.
        from app.models.user import user_companies
        ok = db.session.query(user_companies).filter(
            user_companies.c.user_id == assigned_id,
            user_companies.c.company_id == g.active_company.id,
        ).first()
        if not ok:
            return _err(
                "المسؤول يجب أن يكون من فريق هذه الشركة", 400)

    # Optional enums — validate against the enum members if provided.
    from app.models import LeadType, LeadSource
    def _enum_or_none(raw, enum):
        if not raw:
            return None
        s = str(raw).strip().upper()
        if not s:
            return None
        if s not in {m.name for m in enum}:
            return "__BAD__"
        return s
    lead_type = _enum_or_none(body.get("lead_type"), LeadType)
    if lead_type == "__BAD__":
        return _err("invalid_lead_type", 400,
                    {"allowed": [m.value for m in LeadType]})
    source = _enum_or_none(body.get("source"), LeadSource)
    if source == "__BAD__":
        return _err("invalid_source", 400,
                    {"allowed": [m.value for m in LeadSource]})

    # Optional expected_value (numeric).
    expected_value = None
    raw_ev = body.get("expected_value")
    if raw_ev not in (None, "", 0):
        try:
            expected_value = float(raw_ev)
            if expected_value < 0:
                raise ValueError
        except (TypeError, ValueError):
            return _err("invalid_expected_value", 400)

    # Optional campaign_id.
    campaign_id = None
    raw_cid = body.get("campaign_id")
    if raw_cid not in (None, "", 0):
        try:
            campaign_id = int(raw_cid)
        except (TypeError, ValueError):
            return _err("الحملة غير صحيحة", 400)
        from app.models import Campaign
        campaign = Campaign.query.filter_by(
            id=campaign_id, company_id=g.active_company.id).first()
        if not campaign:
            return _err("الحملة غير موجودة في هذه الشركة", 400)

    next_meeting = _parse_dt(body.get("next_meeting"))
    from app.services.leads_automation import validate_whatsapp_username
    wa_user, wa_err = validate_whatsapp_username(
        body.get("whatsapp_username"))
    if wa_err:
        return _err(wa_err, 400)

    # Item 12: duplicate guard like the web (phone/email), explicit
    # dup_ok confirmation required to proceed anyway.
    if body.get("dup_ok") is not True:
        from sqlalchemy import or_ as _or
        _conds = [Lead.phone == phone]
        if email:
            _conds.append(Lead.email == email)
        _dup = Lead.query.filter(
            Lead.company_id == g.active_company.id,
            Lead.deleted_at.is_(None), _or(*_conds)).first()
        if _dup is not None:
            return _err(
                "يوجد عميل محتمل بنفس الهاتف أو البريد بالفعل",
                409, {"code": "duplicate_lead",
                      "duplicate": _lead_brief(_dup)})
    lead = Lead(
        company_id=g.active_company.id,
        number=next_number(g.active_company.id, "LEAD"),
        client_name=client_name[:150],
        phone=phone[:30],
        whatsapp_username=wa_user,
        email=email[:200] if email else None,
        service_needed=service_needed[:200],
        lead_type=lead_type,
        source=source,
        assigned_to_id=assigned_id,
        created_by_id=current_user.id,
        next_meeting=next_meeting,
        notes=notes,
        request_description=request_description,
        sales_action_required=sales_action_required,
        expected_value=expected_value,
        campaign_id=campaign_id,
        systems_needed=dumps_list(_systems),
        industry=parse_single(g.active_company.id, "industry",
                              body.get("industry")),
        idea_stage=parse_single(g.active_company.id, "idea_stage",
                                body.get("idea_stage")),
        meeting_notes=(body.get("meeting_notes") or "").strip() or None,
        status=LeadStatus.NEW_LEAD,
    )
    db.session.add(lead); db.session.flush()

    # Creation event — matches the web `new` handler so the pipeline
    # history shows the same "إنشاء العميل المحتمل" entry regardless
    # of channel.
    db.session.add(LeadStatusEvent(
        lead_id=lead.id, from_status=None,
        to_status=LeadStatus.NEW_LEAD,
        changed_by_id=current_user.id,
        note="إنشاء العميل المحتمل",
    ))

    # Auto primary contact (idempotent helper — safe to call).
    try:
        ensure_primary_contact(lead)
    except Exception:
        # Never block lead creation on contact-cloning; contact
        # backfill can catch it later.
        from flask import current_app
        current_app.logger.exception(
            "ensure_primary_contact failed for lead=%s", lead.id)

    db.session.commit()
    # MARSOUD-LEADS-AUTOMATION-01 — unified arrival bell+Push.
    from app.services.leads_automation import notify_new_lead
    notify_new_lead(lead, channel="mobile", actor_id=current_user.id)
    return jsonify({
        "ok": True,
        "lead": _lead_brief(lead),
    }), 201


@leads_bp.route("", methods=["GET"])
def leads_list():
    """List leads visible to me. Scope:
      · Anyone assigned as `assigned_to_id = me`.
      · Users with `leads.view_all` (owner/admin/sales_manager)
        see every non-deleted lead in the active company.
    """
    from app.services.permissions import has_permission
    q = Lead.query.filter(
        Lead.company_id == g.active_company.id,
        Lead.deleted_at.is_(None),
    )
    if not has_permission("leads.view_all"):
        q = q.filter(Lead.assigned_to_id == current_user.id)
    q_arg = (request.args.get("q") or "").strip()
    if q_arg:
        like = f"%{q_arg}%"
        from sqlalchemy import or_ as _or
        q = q.filter(_or(
            Lead.client_name.ilike(like), Lead.phone.ilike(like),
            Lead.whatsapp_username.ilike(
                "%" + q_arg.lstrip("@") + "%")))
    # Optional status filter.
    status_arg = (request.args.get("status") or "").strip().upper()
    if status_arg:
        try:
            q = q.filter(Lead.status == LeadStatus[status_arg])
        except KeyError:
            pass
    # MARSOUD-MOBILE-UX18-01 (2026-12-18, item 4) —
    # limit/offset/total, no silent stop at 50.
    try:
        limit = min(100, max(1, int(request.args.get("limit", 50))))
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        limit, offset = 50, 0
    total = q.count()
    rows = (q.order_by(Lead.created_at.desc(), Lead.id.desc())
            .offset(offset).limit(limit).all())
    return jsonify({
        "count": len(rows), "total": total,
        "limit": limit, "offset": offset,
        "leads": [_lead_brief(l) for l in rows],
    })


@leads_bp.route("/<int:lead_id>", methods=["GET"])
def lead_detail(lead_id):
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):   # error Response — re-return it
        return lead
    activities = (LeadActivity.query
                   .filter_by(lead_id=lead.id)
                   .order_by(LeadActivity.activity_date.desc())
                   .limit(100).all())
    history = (LeadStatusEvent.query
                .filter_by(lead_id=lead.id)
                .order_by(LeadStatusEvent.created_at.desc())
                .limit(100).all())
    # MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) — one query for
    # every attachment across the returned activities, then bucketed
    # in Python.  Keeps the list endpoint at O(1) queries even for
    # long timelines and lets `_lead_activity_brief` fold the
    # attachments in without knowing how they were fetched.
    from app.models import Document
    activity_ids = [a.id for a in activities]
    docs_by_activity = {}
    if activity_ids:
        docs = (Document.query
                 .filter(Document.company_id == lead.company_id,
                          Document.source_type == "LEAD_ACTIVITY",
                          Document.source_id.in_(activity_ids))
                 .order_by(Document.created_at.asc())
                 .all())
        for d in docs:
            docs_by_activity.setdefault(d.source_id, []).append(d)
    body = _lead_brief(lead)
    body.update({
        "notes": lead.notes,
        "meeting_notes": lead.meeting_notes,
        "request_description": lead.request_description,
        "sales_action_required": lead.sales_action_required,
        "activities": [
            _lead_activity_brief(a, attachments=docs_by_activity.get(a.id))
            for a in activities
        ],
        "history": [_lead_event_brief(e) for e in history],
        # MARSOUD-MOBILE-LEAD-FILES-01 (2026-09-17) — the two file
        # slots that the web /leads/<id>/upload/<kind> endpoint
        # writes.  Stored on the Lead as `/static/docs/...` relative
        # paths; the mobile can't fetch a relative URL so we prepend
        # SITE_URL when set.  Null when the tenant hasn't uploaded
        # a quote/contract yet — the mobile hides the section in
        # that case.
        "quotation_url": _abs_doc_url(lead.quotation_path),
        "contract_url": _abs_doc_url(lead.contract_path),
    })
    return jsonify({"lead": body})


@leads_bp.route("/<int:lead_id>/status", methods=["POST"])
def lead_change_status(lead_id):
    """Move a lead to a new status. Reuses the canonical service
    helper so the LeadStatusEvent row + notification fanout stay
    consistent with the web flow."""
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):   # error Response — re-return it
        return lead
    body = _body()
    new_status = (body.get("new_status") or "").strip().upper()
    note = (body.get("note") or "").strip() or None
    lost_reason = (body.get("lost_reason") or "").strip() or None
    if not new_status:
        return _err("new_status required", 400)
    from app.services.crm import change_lead_status, CRMError
    try:
        change_lead_status(
            lead, new_status,
            changed_by_id=current_user.id,
            note=note,
            lost_reason=lost_reason,
            lost_reason_code=body.get("lost_reason_code"),
        )
    except CRMError as e:
        return _err(str(e), 400)
    return jsonify({"ok": True, "lead": _lead_brief(lead)}), 200


@leads_bp.route("/<int:lead_id>/activities", methods=["GET"])
def lead_activities(lead_id):
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):   # error Response — re-return it
        return lead
    rows = (LeadActivity.query
             .filter_by(lead_id=lead.id)
             .order_by(LeadActivity.activity_date.desc())
             .limit(200).all())
    return jsonify({
        "count": len(rows),
        "activities": [_lead_activity_brief(a) for a in rows],
    })


@leads_bp.route("/<int:lead_id>/activities", methods=["POST"])
def lead_add_activity(lead_id):
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):   # error Response — re-return it
        return lead
    body = _body()
    type_raw = (body.get("type") or "NOTE").strip().upper()
    try:
        atype = LeadActivityType[type_raw]
    except KeyError:
        return _err("invalid_type", 400,
                     {"allowed":
                         [t.value for t in LeadActivityType]})
    subject = (body.get("subject") or "").strip()[:255] or None
    body_text = (body.get("body") or body.get("details") or
                  "").strip() or None
    from app.services.activity_outcomes import outcomes_for, suggest_status
    outcome = (body.get("outcome") or "").strip() or None
    if outcome and outcome not in outcomes_for(atype):
        return _err("اختر نتيجة صحيحة لهذا النوع من النشاط", 400)
    when = _parse_dt(body.get("activity_date")) or datetime.utcnow()
    follow_up = _parse_dt(body.get("follow_up_date"))
    row = LeadActivity(
        company_id=lead.company_id,
        lead_id=lead.id,
        type=atype,
        subject=subject,
        body=body_text,
        activity_date=when,
        follow_up_date=follow_up,
        outcome=outcome,
        created_by_id=current_user.id,
    )
    db.session.add(row)
    db.session.commit()
    suggested = suggest_status(atype, outcome, lead.status)
    return jsonify({
        "ok": True,
        "activity": _lead_activity_brief(row),
        # Web parity: suggest, never auto-apply, a status change.
        "status_suggestion": None if suggested is None else {
            "status": suggested.name,
            "label_ar": suggested.label_ar,
        },
    }), 201


# MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) — Batch 3 tail: mobile
# users can attach a photo/PDF to an activity (proof of a WhatsApp
# send, delivery note from a site visit, scanned quote receipt).
# Reuses the same `save_document` service the web /leads/upload
# endpoint calls; enum was extended to include LEAD_ACTIVITY and the
# whitelist widened accordingly.  Multiple attachments per activity
# are allowed — each POST appends one file.
@leads_bp.route("/<int:lead_id>/activities/<int:activity_id>/attachments",
                methods=["POST"])
def lead_activity_add_attachment(lead_id, activity_id):
    from app.services.opsflow_extras import (
        save_document, DocumentError,
    )
    from app.models import DocumentSourceType, DocumentVisibility
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    activity = (LeadActivity.query
                 .filter_by(id=activity_id, lead_id=lead.id,
                             company_id=lead.company_id)
                 .first())
    if activity is None:
        return _err("activity_not_found", 404)
    file_storage = request.files.get("file")
    if file_storage is None or not file_storage.filename:
        return _err("file_required", 400)
    try:
        doc = save_document(
            company_id=lead.company_id,
            source_type=DocumentSourceType.LEAD_ACTIVITY,
            source_id=activity.id,
            file_storage=file_storage,
            visibility=DocumentVisibility.INTERNAL,
            uploaded_by_id=current_user.id,
            name=file_storage.filename,
        )
    except DocumentError as e:
        return _err(str(e), 400)
    return jsonify({
        "ok": True,
        "attachment": {
            "id": doc.id,
            "name": doc.name,
            "url": _abs_doc_url(doc.file_path),
            "mimetype": doc.mimetype,
            "size_bytes": doc.size_bytes,
        },
    }), 201


def _get_lead_or_404(lead_id):
    """Fetch a lead scoped to the caller. Returns the Lead OR an
    error Response (which the caller re-returns).

    MARSOUD-MOBILE-LEAD-GUARD (2026-08-24) — this used to say "error
    response tuple", and every caller guarded with
    `isinstance(lead, tuple)`. `_err()` builds a Response via jsonify(),
    never a tuple, so that guard was ALWAYS False: a forbidden or
    missing lead fell straight through to `lead.id` and raised
    AttributeError: 'Response' object has no attribute 'id' -> HTTP 500
    on four of the five lead endpoints, for both the 403 and the 404
    path. Callers now test for the positive type instead."""
    from app.services.permissions import has_permission
    lead = db.session.get(Lead, lead_id)
    if (not lead
            or lead.company_id != g.active_company.id
            or lead.deleted_at is not None):
        return _err("lead_not_found", 404)
    # Visibility: assigned rep OR anyone with leads.view_all.
    if (lead.assigned_to_id != current_user.id
            and not has_permission("leads.view_all")):
        return _err("forbidden", 403)
    return lead



# ─── Lead actions parity (trial fixes) ───────────────────────────
# MARSOUD-MOBILE-TRIAL-FIXES-01 (Abdelhamid 2026-12-18) — items
# 9/12: every web lead-page action reachable from mobile, reusing
# the same services as app/routes/leads.py (WhatsApp suggested
# text + click logging, next-step, quick follow-up, edit/delete,
# comments with @mentions, contacts, convert, link customer,
# linked invoices) plus create-form options + duplicate check.

def _lead_manage_or_error():
    from app.services.permissions import has_permission
    if not has_permission("leads.manage"):
        return _err("ليست لديك صلاحية إدارة العملاء المحتملين", 403)
    return None


@leads_bp.route("/options", methods=["GET"])
def lead_options():
    from app.services.lead_options import active_labels
    from app.models import LeadType, LeadSource
    cid = g.active_company.id
    campaigns = []
    try:
        from app.models import Campaign
        rows = (Campaign.query.filter_by(company_id=cid)
                .order_by(Campaign.id.desc()).limit(50).all())
        campaigns = [{"id": c.id, "name": getattr(c, "name", str(c.id))}
                     for c in rows]
    except Exception:
        campaigns = []
    reps = []
    try:
        from app.models.user import user_companies
        rows = db.session.execute(
            user_companies.select().where(
                user_companies.c.company_id == cid)).fetchall()
        user_ids = list(dict.fromkeys(r.user_id for r in rows))
        users = {u.id: u for u in User.query.filter(
            User.id.in_(user_ids),
            User.is_active.is_(True)).all()} if user_ids else {}
        for uid in user_ids:
            u = users.get(uid)
            if u:
                reps.append({"id": u.id,
                             "name": getattr(u, "full_name", None)
                             or getattr(u, "name", "")})
    except Exception:
        reps = []
    from app.services.http_cache import etag_jsonify
    return etag_jsonify({
        "systems": active_labels(cid, "system"),
        "industries": active_labels(cid, "industry"),
        "idea_stages": active_labels(cid, "idea_stage"),
        "unqualified_reasons": active_labels(cid, "unqualified_reason"),
        "lead_types": [{"code": m.name, "label_ar": m.label_ar}
                       for m in LeadType],
        "sources": [{"code": m.name, "label_ar": m.label_ar}
                    for m in LeadSource],
        "campaigns": campaigns,
        "reps": reps,
    }, max_age=300)


@leads_bp.route("/dup-check", methods=["GET"])
def lead_dup_check():
    phone = (request.args.get("phone") or "").strip()
    email = (request.args.get("email") or "").strip().lower()
    q = Lead.query.filter(
        Lead.company_id == g.active_company.id,
        Lead.deleted_at.is_(None))
    from sqlalchemy import or_ as _or
    conds = []
    if phone:
        conds.append(Lead.phone == phone)
    if email:
        conds.append(Lead.email == email)
    if not conds:
        return jsonify({"duplicates": []})
    rows = q.filter(_or(*conds)).limit(5).all()
    return jsonify({"duplicates": [_lead_brief(l) for l in rows]})


@leads_bp.route("/<int:lead_id>/actions", methods=["GET"])
def lead_actions(lead_id):
    """Everything the web lead page shows around the lead: next
    step, suggested WhatsApp text, contacts, comments, linked
    customer + invoices."""
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    from app.routes.leads import _p11_next_step, _p17_wa_pack
    activities = (LeadActivity.query.filter_by(lead_id=lead.id)
                  .order_by(LeadActivity.activity_date.desc())
                  .limit(100).all())
    ns = _p11_next_step(lead, activities)
    wa_kind, wa_text = _p17_wa_pack(lead, ns)
    contacts = []
    try:
        from app.models import LeadContact as Contact
        rows = (Contact.query.filter_by(lead_id=lead.id)
                .order_by(Contact.id).all())
        contacts = [{
            "id": c.id, "name": c.name,
            "role": getattr(c, "role", None),
            "email": c.email, "phone": c.phone,
            "is_primary": bool(getattr(c, "is_primary", False)),
        } for c in rows]
    except Exception:
        contacts = []
    comments = []
    try:
        from app.models.crm import LeadComment
        rows = (LeadComment.query.filter_by(lead_id=lead.id)
                .order_by(LeadComment.created_at.desc())
                .limit(50).all())
        comments = [{
            "id": c.id,
            "user": {"id": c.user_id,
                     "name": getattr(c.user, "full_name", None)
                     or getattr(c.user, "name", "") if c.user else ""},
            "content": c.content,
            "created_at": _iso(c.created_at),
        } for c in rows]
    except Exception:
        comments = []
    invoices = []
    if lead.converted_customer_id:
        from app.models import Invoice
        rows = (Invoice.query.filter_by(
            company_id=lead.company_id,
            customer_id=lead.converted_customer_id)
            .order_by(Invoice.id.desc()).limit(20).all())
        invoices = [{
            "id": i.id, "number": i.number,
            "status": i.status.value if i.status else None,
            "total": float(i.total or 0),
            "paid_amount": float(i.paid_amount or 0),
            "remaining": float(i.balance or 0),
            "currency": i.currency,
        } for i in rows]
    # Files centre (web P19) + activity outcomes + scheduled
    # WhatsApp follow-ups, serialized for mobile.
    from app.routes.leads import _P19_KINDS, _p19_files
    from app.services.activity_outcomes import all_outcomes_json
    from app.services.permissions import has_permission as _has_perm
    p19 = _p19_files(lead)
    file_kinds = []
    for kind, cfg in _P19_KINDS.items():
        items = []
        for it in p19["by_kind"].get(kind, []):
            doc = it["doc"]
            status_label = dict(cfg["statuses"]).get(
                it["status"], "بدون حالة" if it["status"] == "NA"
                else it["status"])
            items.append({
                "id": doc.id, "kind": kind, "name": it["name"],
                "status": it["status"],
                "status_label_ar": status_label,
                "note": it["note"],
                "amount": (float(it["amount"])
                           if it["amount"] is not None else None),
                "url": _abs_doc_url(doc.file_path),
                "mimetype": doc.mimetype,
                "size_bytes": doc.size_bytes,
                "created_at": _iso(doc.created_at),
            })
        sums = p19.get("sums", {}).get(kind) or {}
        file_kinds.append({
            "kind": kind, "label_ar": cfg["label"],
            "one_ar": cfg["one"], "has_amount": bool(cfg["amount"]),
            "statuses": [{"value": v, "label_ar": label}
                         for v, label in cfg["statuses"]],
            "items": items,
            "total": float(sums.get("total") or 0),
            "paid": float(sums.get("paid") or 0),
        })
    wa_followups = []
    wa_templates = []
    can_wa_followup = _has_perm("whatsapp.reply")
    if can_wa_followup:
        from app.models import WhatsAppFollowup, WhatsAppTemplate
        rows = (WhatsAppFollowup.query.filter_by(
            company_id=lead.company_id, lead_id=lead.id)
            .order_by(WhatsAppFollowup.scheduled_at.desc())
            .limit(20).all())
        wa_followups = [{
            "id": f.id,
            "template_id": f.template_id,
            "template_name": (f.template.name if f.template else None),
            "scheduled_at": (_iso(f.scheduled_at)),
            "status": f.status,
            "status_label_ar": f.status_label_ar,
        } for f in rows]
        templates = (WhatsAppTemplate.query.filter_by(
            company_id=lead.company_id, status="APPROVED")
            .order_by(WhatsAppTemplate.name).all())
        wa_templates = [{
            "id": t.id, "name": t.name,
            "title_ar": getattr(t, "title_ar", None) or t.name,
            "category_label_ar": t.category_label_ar,
            "variables": list(t.variables() or []),
        } for t in templates]
    return jsonify({
        "files": file_kinds,
        "can_manage_files": bool(
            _has_perm("leads.view_all")
            or lead.assigned_to_id == current_user.id),
        "activity_outcomes": all_outcomes_json(),
        "currency": g.active_company.base_currency,
        "can_whatsapp_followup": can_wa_followup,
        "whatsapp_followups": wa_followups,
        "whatsapp_templates": wa_templates,
        "next_step": None if ns is None else {
            "level": ns["level"], "last_days": ns["last_days"],
            "follow_up_days": ns["fu_days"],
            "follow_up_overdue": ns["fu_overdue"],
            "follow_up_date": _iso(ns["fu"]),
            "meeting": _iso(ns["meeting"]),
        },
        "whatsapp_suggestion": (
            {"kind": wa_kind, "text": wa_text} if wa_text else None),
        "contacts": contacts,
        "comments": comments,
        "linked_customer_id": lead.converted_customer_id,
        "is_converted": bool(lead.is_converted),
        "invoices": invoices,
        "systems": lead.systems_list or [],
        "industry": lead.industry,
        "idea_stage": lead.idea_stage,
    })


@leads_bp.route("/<int:lead_id>/files/<kind>", methods=["POST"])
def lead_file_upload(lead_id, kind):
    """Web files-centre upload parity (P19)."""
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    from app.routes.leads import _P19_KINDS, _p19_parse_amount
    if kind not in _P19_KINDS:
        return _err("نوع الملف غير معروف", 400)
    file_storage = request.files.get("file")
    if file_storage is None or not file_storage.filename:
        return _err("اختر ملفًا أولًا", 400)
    from app.services.opsflow_extras import save_document, DocumentError
    from app.models import DocumentSourceType, DocumentVisibility
    from app.models.crm import LeadQuotationMeta
    try:
        doc = save_document(
            company_id=lead.company_id,
            source_type=DocumentSourceType.LEAD,
            source_id=lead.id,
            file_storage=file_storage,
            visibility=DocumentVisibility.INTERNAL,
            uploaded_by_id=current_user.id,
            name=f"{kind}: {file_storage.filename}",
        )
    except DocumentError as e:
        return _err(str(e), 400)
    if kind == "quotation":
        lead.quotation_path = doc.file_path
    elif kind == "contract":
        lead.contract_path = doc.file_path
    cfg = _P19_KINDS[kind]
    codes = [c for c, _ in cfg["statuses"]]
    status = (request.form.get("status") or "").strip()
    if status not in codes:
        status = codes[0] if codes else "NA"
    db.session.add(LeadQuotationMeta(
        company_id=lead.company_id, lead_id=lead.id,
        document_id=doc.id, status=status,
        note=((request.form.get("note") or "").strip()[:500] or None),
        amount=(_p19_parse_amount(request.form.get("amount"))
                if cfg["amount"] else None)))
    db.session.commit()
    return jsonify({"ok": True, "file": {
        "id": doc.id, "kind": kind,
        "name": file_storage.filename,
        "url": _abs_doc_url(doc.file_path),
    }}), 201


@leads_bp.route("/<int:lead_id>/files/<int:doc_id>", methods=["PUT", "PATCH"])
def lead_file_update(lead_id, doc_id):
    """Web files-centre edit parity: status / amount / note."""
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    from app.services.permissions import has_permission
    if not (has_permission("leads.view_all")
            or lead.assigned_to_id == current_user.id):
        return _err("غير مسموح بتعديل ملفات هذا العميل", 403)
    from app.models.opsflow_extras import Document
    from app.models.crm import LeadQuotationMeta
    from app.routes.leads import _P19_KINDS, _p19_parse_amount
    doc = Document.query.filter_by(
        id=doc_id, company_id=lead.company_id,
        source_type="LEAD", source_id=lead.id).first()
    if doc is None:
        return _err("الملف غير موجود", 404)
    pre, sep, _rest = (doc.name or "").partition(":")
    kind = pre.strip() if sep and pre.strip() in _P19_KINDS else "other"
    cfg = _P19_KINDS[kind]
    body = _body()
    meta = LeadQuotationMeta.query.filter_by(document_id=doc.id).first()
    if meta is None:
        meta = LeadQuotationMeta(
            company_id=lead.company_id, lead_id=lead.id,
            document_id=doc.id,
            status=("SENT" if kind == "quotation" else "NA"))
        db.session.add(meta)
    if "status" in body:
        status = (body.get("status") or "").strip()
        if status not in [c for c, _ in cfg["statuses"]]:
            return _err("حالة غير معروفة", 400)
        meta.status = status
    if "amount" in body and cfg["amount"]:
        raw = body.get("amount")
        meta.amount = _p19_parse_amount(
            "" if raw is None else str(raw))
    if "note" in body:
        meta.note = (body.get("note") or "").strip()[:500] or None
    meta.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"ok": True})


@leads_bp.route("/<int:lead_id>/whatsapp-followups", methods=["POST"])
def lead_whatsapp_followup_create(lead_id):
    """Schedule a WhatsApp template follow-up like the web lead
    page. External send is future/scheduled, so explicit confirm
    is required; nothing is sent by this call itself."""
    from app.services.permissions import has_permission
    if not has_permission("whatsapp.reply"):
        return _err("ليست لديك صلاحية متابعات واتساب", 403)
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    body = _body()
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل جدولة رسالة واتساب", 400,
                    {"code": "confirmation_required"})
    from app.models import WhatsAppTemplate
    try:
        template_id = int(body.get("template_id") or 0)
    except (TypeError, ValueError):
        template_id = 0
    template = WhatsAppTemplate.query.filter_by(
        id=template_id, company_id=lead.company_id).first()
    if template is None:
        return _err("اختر قالبًا معتمدًا للمتابعة", 400)
    when = _parse_dt(body.get("scheduled_at"))
    if when is None:
        return _err("اختر موعد إرسال المتابعة", 400)
    params = body.get("params") or []
    if not isinstance(params, list):
        return _err("متغيرات القالب غير صحيحة", 400)
    params = [str(x) for x in params if str(x).strip()] or None
    import uuid
    from app.services import whatsapp_automation as auto
    from app.services.whatsapp_inbox import WhatsAppError
    try:
        row, _created = auto.schedule_followup(
            lead.company_id, template, when,
            dedupe_key=f"manual:{uuid.uuid4().hex}",
            lead=lead, params=params, source="manual",
            actor_id=current_user.id,
            respect_work_hours=body.get("respect_work_hours") is not False)
    except WhatsAppError as e:
        return _err(str(e), 400)
    db.session.commit()
    return jsonify({"ok": True, "followup": {
        "id": row.id, "status": row.status,
        "status_label_ar": row.status_label_ar,
        "scheduled_at": _iso(row.scheduled_at),
    }}), 201


@leads_bp.route(
    "/<int:lead_id>/whatsapp-followups/<int:followup_id>/cancel",
    methods=["POST"])
def lead_whatsapp_followup_cancel(lead_id, followup_id):
    from app.services.permissions import has_permission
    if not has_permission("whatsapp.reply"):
        return _err("ليست لديك صلاحية متابعات واتساب", 403)
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    body = _body()
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل إلغاء المتابعة", 400,
                    {"code": "confirmation_required"})
    from app.models import WhatsAppFollowup
    row = WhatsAppFollowup.query.filter_by(
        id=followup_id, company_id=lead.company_id,
        lead_id=lead.id).first()
    if row is None:
        return _err("المتابعة غير موجودة", 404)
    from app.services import whatsapp_automation as auto
    auto.cancel_followup(row, reason="manual",
                         actor_id=current_user.id)
    db.session.commit()
    return jsonify({"ok": True, "status": row.status,
                    "status_label_ar": row.status_label_ar})


@leads_bp.route("/<int:lead_id>/whatsapp-click", methods=["POST"])
def lead_whatsapp_click(lead_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    from app.models.crm_expansion import LeadActivityType as _T
    body = _body()
    wa_text = (body.get("wa_text") or "").strip()
    wa_kind = (body.get("wa_kind") or "").strip()
    status_changed = False
    if lead.status == LeadStatus.NEW_LEAD and not lead.is_converted:
        from app.services.crm import change_lead_status, CRMError
        try:
            change_lead_status(
                lead, LeadStatus.CONTACTED.name,
                changed_by_id=current_user.id,
                note="تم التواصل عبر واتساب من التطبيق")
            status_changed = True
        except CRMError:
            pass
    subject = (f"واتساب ({wa_kind}) — إرسال عرض للنظام"
               if wa_kind else "إرسال عرض للنظام عبر واتساب")
    lines = ["تم إرسال عرض للنظام عبر واتساب من التطبيق."]
    if wa_text:
        lines += ["", "نص الرسالة:", wa_text]
    act = LeadActivity(
        company_id=lead.company_id, lead_id=lead.id,
        type=_T.WHATSAPP, subject=subject, body="\n".join(lines),
        activity_date=datetime.utcnow(), outcome="تم الإرسال",
        created_by_id=current_user.id)
    db.session.add(act)
    db.session.commit()
    return jsonify({"ok": True, "status_changed": status_changed,
                    "lead": _lead_brief(lead)})


@leads_bp.route("/<int:lead_id>/followup", methods=["POST"])
def lead_followup(lead_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    body = _body()
    when = _parse_dt(body.get("follow_up_date"))
    if when is None:
        days = body.get("days")
        try:
            days = int(days)
        except (TypeError, ValueError):
            return _err("اختر موعد المتابعة", 400)
        when = datetime.utcnow() + timedelta(days=days)
        when = when.replace(hour=10, minute=0, second=0, microsecond=0)
    latest = (LeadActivity.query.filter_by(lead_id=lead.id)
              .order_by(LeadActivity.activity_date.desc()).first())
    if latest is None:
        latest = LeadActivity(
            company_id=lead.company_id, lead_id=lead.id,
            type=LeadActivityType.NOTE,
            subject="متابعة مجدولة من التطبيق",
            activity_date=datetime.utcnow(),
            created_by_id=current_user.id)
        db.session.add(latest)
    latest.follow_up_date = when
    db.session.commit()
    return jsonify({"ok": True,
                    "follow_up_date": _iso(when)})


@leads_bp.route("/<int:lead_id>", methods=["PUT", "PATCH"])
def lead_update(lead_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    body = _body()
    from app.services.leads_automation import validate_whatsapp_username
    if "whatsapp_username" in body:
        wa_user, wa_err = validate_whatsapp_username(
            body.get("whatsapp_username"))
        if wa_err:
            return _err(wa_err, 400)
        lead.whatsapp_username = wa_user
    for field in ("client_name", "phone", "email", "service_needed",
                  "notes", "request_description",
                  "sales_action_required", "meeting_notes",
                  "industry", "idea_stage"):
        if field in body:
            v = (body.get(field) or "").strip() or None
            setattr(lead, field, v)
    if "expected_value" in body:
        try:
            lead.expected_value = (
                float(body["expected_value"])
                if body["expected_value"] not in (None, "") else None)
        except (TypeError, ValueError):
            return _err("القيمة المتوقعة غير صحيحة", 400)
    if "next_meeting" in body:
        lead.next_meeting = _parse_dt(body.get("next_meeting"))
    if "assigned_to_id" in body and body["assigned_to_id"]:
        lead.assigned_to_id = int(body["assigned_to_id"])
    if "systems_needed" in body:
        from app.services.lead_options import parse_selected, dumps_list
        systems = parse_selected(
            lead.company_id, "system", body.get("systems_needed") or [],
            keep=lead.systems_list or [])
        lead.systems_needed = dumps_list(systems)
        if systems:
            lead.service_needed = "، ".join(systems)[:200]
    if not lead.client_name or not lead.phone:
        db.session.rollback()
        return _err("الاسم والهاتف مطلوبان", 400)
    db.session.commit()
    return jsonify({"ok": True, "lead": _lead_brief(lead)})


@leads_bp.route("/<int:lead_id>", methods=["DELETE"])
def lead_delete(lead_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    body = _body()
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل حذف العميل المحتمل", 400,
                    {"code": "confirmation_required",
                     "summary": f"حذف العميل المحتمل «{lead.client_name}»"})
    if lead.is_converted:
        return _err("لا يمكن حذف عميل محتمل تم تحويله بالفعل", 422)
    lead.deleted_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"ok": True, "message": "تم حذف العميل المحتمل."})


@leads_bp.route("/<int:lead_id>/comments", methods=["POST"])
def lead_comment_add(lead_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    body = _body()
    content = (body.get("content") or "").strip()
    if not content:
        return _err("اكتب التعليق أولًا", 400)
    from app.models.crm import LeadComment
    c = LeadComment(lead_id=lead.id, company_id=lead.company_id,
                    user_id=current_user.id, content=content)
    db.session.add(c)
    db.session.commit()
    try:
        from app.services.mentions import parse_mention_ids, notify_mentions
        mids = parse_mention_ids(content)
        if mids:
            notify_mentions(
                actor_user_id=current_user.id,
                mentioned_user_ids=mids,
                company_id=lead.company_id,
                entity_kind="lead",
                entity_label=f"عميل محتمل: {lead.client_name}",
                link_url=f"/leads/{lead.id}",
                snippet=content[:200])
    except Exception:
        db.session.rollback()
    return jsonify({"ok": True, "comment": {"id": c.id}}), 201


@leads_bp.route("/<int:lead_id>/contacts", methods=["POST"])
def lead_contact_add(lead_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    body = _body()
    name = (body.get("name") or "").strip()
    if not name:
        return _err("اسم جهة الاتصال مطلوب", 400)
    from app.models import LeadContact as Contact
    c = Contact(
        company_id=lead.company_id, lead_id=lead.id, name=name,
        role=(body.get("role") or "").strip() or None,
        email=(body.get("email") or "").strip() or None,
        phone=(body.get("phone") or "").strip() or None,
        is_primary=bool(body.get("is_primary")))
    db.session.add(c)
    db.session.commit()
    return jsonify({"ok": True, "contact": {"id": c.id}}), 201


@leads_bp.route("/<int:lead_id>/contacts/<int:contact_id>",
                methods=["DELETE"])
def lead_contact_delete(lead_id, contact_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    from app.models import LeadContact as Contact
    c = Contact.query.filter_by(
        id=contact_id, lead_id=lead.id,
        company_id=lead.company_id).first()
    if not c:
        return _err("contact not found", 404)
    db.session.delete(c)
    db.session.commit()
    return jsonify({"ok": True})


@leads_bp.route("/<int:lead_id>/convert", methods=["POST"])
def lead_convert(lead_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    if lead.status != LeadStatus.WON:
        return _err("لا يمكن التحويل قبل الوصول لحالة (ربحناها)", 422)
    if lead.is_converted:
        return _err("تم تحويل هذا العميل المحتمل مسبقًا", 422)
    body = _body()
    if body.get("confirm") is not True:
        return _err("يلزم تأكيد صريح قبل التحويل لمشروع", 400,
                    {"code": "confirmation_required",
                     "summary": f"تحويل «{lead.client_name}» إلى مشروع"})
    from app.services.crm import convert_lead_to_project, CRMError
    try:
        project = convert_lead_to_project(
            lead,
            project_name=(body.get("project_name") or "").strip()
            or f"مشروع: {lead.service_needed} — {lead.client_name}",
            project_type=(body.get("project_type") or "").strip()
            or (lead.service_needed or ""),
            manager_id=int(body.get("manager_id") or current_user.id),
            start_date=(_parse_dt(body.get("start_date"))
                        or datetime.utcnow()).date(),
            end_date=(_parse_dt(body.get("end_date"))
                      or (datetime.utcnow()
                          + timedelta(days=30))).date(),
            created_by_id=current_user.id,
            customer_id=lead.converted_customer_id or None)
    except (CRMError, ValueError, TypeError) as e:
        db.session.rollback()
        return _err(str(e), 400)
    return jsonify({"ok": True,
                    "project": {"id": project.id,
                                "name": project.name}})


@leads_bp.route("/<int:lead_id>/link-customer", methods=["POST"])
def lead_link_customer(lead_id):
    denied = _lead_manage_or_error()
    if denied:
        return denied
    lead = _get_lead_or_404(lead_id)
    if not isinstance(lead, Lead):
        return lead
    body = _body()
    from app.models import Customer
    cid = body.get("customer_id")
    if cid in (None, "", 0):
        lead.converted_customer_id = None
        db.session.commit()
        return jsonify({"ok": True, "linked_customer_id": None})
    customer = Customer.query.filter_by(
        id=int(cid), company_id=lead.company_id).first()
    if not customer:
        return _err("customer not found", 404)
    lead.converted_customer_id = customer.id
    db.session.commit()
    return jsonify({"ok": True,
                    "linked_customer_id": customer.id})



# ══════════════════════════════════════════════════════════════════════
#  B. Meetings — /api/v1/my/meetings
# ══════════════════════════════════════════════════════════════════════
meetings_bp = Blueprint("api_v1_meetings", __name__)
install_api_guard(meetings_bp)


def _calendar_event_brief(ce):
    return {
        "id": ce.id,
        "source": "calendar_event",
        "title": ce.title,
        "description": ce.description,
        "starts_at":
            _iso(ce.starts_at),
        "ends_at":
            _iso(ce.ends_at),
        "location": ce.location,
        "lead_id": None,
        "created_by_id": ce.created_by_id,
        # MARSOUD-MOBILE-UX18-01 (item 9) — card is live:
        # creator (or company leadership) can edit/cancel.
        "can_edit": _can_edit_meeting(ce),
    }


def _lead_meeting_brief(activity):
    """LeadActivity where type=MEETING is a "meeting". Return it in
    the same shape as _calendar_event_brief so the mobile app can
    render one merged list."""
    return {
        "id": activity.id,
        "source": "lead_activity",
        "title": activity.subject or "اجتماع مع عميل محتمل",
        "description": activity.body,
        "starts_at":
            _iso(activity.activity_date),
        "ends_at": None,
        "location": None,
        "lead_id": activity.lead_id,
        "created_by_id": activity.created_by_id,
        "can_edit": False,
    }


@meetings_bp.route("", methods=["GET"])
def meetings_list():
    """Merged meetings source:
      · CalendarEvent rows created by me OR company-wide
        (no per-attendee schema yet — see out-of-scope in plan).
      · LeadActivity rows with type=MEETING on leads assigned
        to me.
    Query params:
      · ?upcoming_only=1   (default 1 — hide past events)
      · ?days=30           (window; default 30)
    """
    upcoming_only = (request.args.get("upcoming_only", "1")
                     in ("1", "true", "yes"))
    try:
        days = min(365, max(1, int(request.args.get("days", 30))))
    except (TypeError, ValueError):
        days = 30
    now = datetime.utcnow()
    horizon = now + timedelta(days=days)

    # Calendar events — my creations or company-wide (creator_id
    # NULL means it's not user-tagged; safest to include).
    ce_q = CalendarEvent.query.filter(
        CalendarEvent.company_id == g.active_company.id,
        CalendarEvent.is_deleted.is_(False),
    )
    if upcoming_only:
        ce_q = ce_q.filter(CalendarEvent.starts_at >= now)
    ce_q = ce_q.filter(CalendarEvent.starts_at <= horizon)
    ce_rows = ce_q.order_by(CalendarEvent.starts_at.asc()).all()

    # Lead activity meetings for leads assigned to me.
    la_q = (LeadActivity.query
             .join(Lead, LeadActivity.lead_id == Lead.id)
             .filter(LeadActivity.company_id == g.active_company.id)
             .filter(LeadActivity.type == LeadActivityType.MEETING)
             .filter(Lead.assigned_to_id == current_user.id)
             .filter(Lead.deleted_at.is_(None)))
    if upcoming_only:
        la_q = la_q.filter(LeadActivity.activity_date >= now)
    la_q = la_q.filter(LeadActivity.activity_date <= horizon)
    la_rows = la_q.order_by(LeadActivity.activity_date.asc()).all()

    merged = [_calendar_event_brief(ce) for ce in ce_rows] \
             + [_lead_meeting_brief(la) for la in la_rows]
    merged.sort(key=lambda m: m["starts_at"] or "")
    return jsonify({
        "count": len(merged),
        "meetings": merged,
    })


@meetings_bp.route("", methods=["POST"])
def meetings_create():
    """Create a meeting. If `lead_id` is present, insert a
    LeadActivity of type=MEETING; else create a CalendarEvent."""
    body = _body()
    title = (body.get("title") or "").strip()
    starts_at = _parse_dt(body.get("starts_at"))
    if not title:
        return _err("title_required", 400)
    if not starts_at:
        return _err("starts_at_required", 400)
    ends_at = _parse_dt(body.get("ends_at"))
    location = (body.get("location") or "").strip() or None
    notes = (body.get("notes") or body.get("description")
              or "").strip() or None
    lead_id = body.get("lead_id")

    if lead_id:
        # Attach to a lead as a MEETING activity — reuses the
        # existing model so the meeting shows up in the lead
        # timeline AND on the meetings screen.
        try:
            lid = int(lead_id)
        except (TypeError, ValueError):
            return _err("invalid_lead_id", 400)
        lead = _get_lead_or_404(lid)
        if not isinstance(lead, Lead):   # error Response — re-return it
            return lead
        row = LeadActivity(
            company_id=lead.company_id,
            lead_id=lead.id,
            type=LeadActivityType.MEETING,
            subject=title,
            body=notes,
            activity_date=starts_at,
            created_by_id=current_user.id,
        )
        db.session.add(row)
        db.session.commit()
        return jsonify({
            "ok": True,
            "meeting": _lead_meeting_brief(row),
        }), 201

    # Free-standing calendar event.
    ce = CalendarEvent(
        company_id=g.active_company.id,
        created_by_id=current_user.id,
        title=title,
        description=notes,
        starts_at=starts_at,
        ends_at=ends_at,
        location=location,
    )
    db.session.add(ce)
    db.session.commit()
    return jsonify({
        "ok": True,
        "meeting": _calendar_event_brief(ce),
    }), 201



def _can_edit_meeting(ce):
    if ce.created_by_id == current_user.id:
        return True
    from app.services.permissions import get_user_role
    return get_user_role(current_user.id, ce.company_id) in (
        "owner", "admin", "ceo")


def _meeting_or_error(meeting_id):
    ce = CalendarEvent.query.filter_by(
        id=meeting_id, company_id=g.active_company.id,
        is_deleted=False).first()
    if ce is None:
        return None, _err("meeting_not_found", 404)
    if not _can_edit_meeting(ce):
        return None, _err("forbidden", 403)
    return ce, None


@meetings_bp.route("/<int:meeting_id>", methods=["PATCH"])
def meetings_update(meeting_id):
    """MARSOUD-MOBILE-UX18-01 (item 9) — edit a calendar
    meeting from mobile (same fields as web calendar edit)."""
    ce, err = _meeting_or_error(meeting_id)
    if err:
        return err
    body = _body()
    title = (body.get("title") or ce.title or "").strip()
    starts_at = _parse_dt(body.get("starts_at")) or ce.starts_at
    if not title or not starts_at:
        return _err("title_and_starts_at_required", 400)
    ends_at = _parse_dt(body.get("ends_at")) if body.get(
        "ends_at") else ce.ends_at
    if ends_at and ends_at < starts_at:
        return _err("ends_before_starts", 400)
    ce.title = title[:255]
    ce.starts_at = starts_at
    ce.ends_at = ends_at
    if "location" in body:
        ce.location = (body.get("location") or "").strip()[:500] or None
    if "description" in body or "notes" in body:
        ce.description = (body.get("description")
                          or body.get("notes") or "").strip() or None
    db.session.commit()
    return jsonify({"ok": True, "meeting": _calendar_event_brief(ce)})


@meetings_bp.route("/<int:meeting_id>/cancel", methods=["POST"])
def meetings_cancel(meeting_id):
    """Cancel (soft-delete) a meeting; confirm guard required."""
    ce, err = _meeting_or_error(meeting_id)
    if err:
        return err
    if _body().get("confirm") is not True:
        return _err("confirmation_required", 400,
                    extra={"summary": f"إلغاء اجتماع «{ce.title}»"})
    ce.is_deleted = True
    db.session.commit()
    return jsonify({"ok": True, "cancelled_id": ce.id})

# ══════════════════════════════════════════════════════════════════════
#  C. Schedules — /api/v1/my/schedules
# ══════════════════════════════════════════════════════════════════════
schedules_bp = Blueprint("api_v1_schedules", __name__)
install_api_guard(schedules_bp)


def _schedule_brief(s):
    return {
        "id": s.id,
        "title": s.title,
        "description": s.description,
        "priority": s.priority.value
                    if hasattr(s.priority, "value") else s.priority,
        "recurrence": s.recurrence,
        "start_date":
            s.start_date.isoformat() if s.start_date else None,
        "end_date":
            s.end_date.isoformat() if s.end_date else None,
        "active": s.active,
        "generated_count": s.generated_count,
        "last_generated_date":
            s.last_generated_date.isoformat()
            if s.last_generated_date else None,
        "project_id": s.project_id,
        "project_name": (s.project.name
                         if getattr(s, "project", None) else None),
        "assigned_to_id": s.assigned_to_id,
    }


@schedules_bp.route("", methods=["GET"])
def schedules_list():
    """List task-schedules scoped to me: either primary assignee OR
    a member of task_schedule_assignees M2M."""
    from app.models.task_schedule import task_schedule_assignees
    my_ids = {
        row.schedule_id
        for row in db.session.execute(
            task_schedule_assignees.select().where(
                task_schedule_assignees.c.user_id == current_user.id
            )
        ).all()
    }
    # MARSOUD-MOBILE-SCHEDULES-FIX-01 (2026-09-03) — was
    # `TaskSchedule.id.in_(my_ids) if my_ids else False` inside
    # db.or_(). The literal Python `False` isn't a valid SQL
    # expression on SQLAlchemy 2.x → the whole query 500'd, mobile
    # showed "internal error" on /جدولي. Now build the OR clauses
    # list conditionally so we only pass real SQL predicates.
    or_clauses = [TaskSchedule.assigned_to_id == current_user.id]
    if my_ids:
        or_clauses.append(TaskSchedule.id.in_(my_ids))
    q = TaskSchedule.query.filter(
        TaskSchedule.company_id == g.active_company.id,
    ).filter(db.or_(*or_clauses))
    rows = q.order_by(TaskSchedule.start_date.desc()).limit(200).all()
    return jsonify({
        "count": len(rows),
        "schedules": [_schedule_brief(s) for s in rows],
    })


@schedules_bp.route("/<int:schedule_id>", methods=["GET"])
def schedule_detail(schedule_id):
    from app.models.task_schedule import task_schedule_assignees
    s = db.session.get(TaskSchedule, schedule_id)
    if not s or s.company_id != g.active_company.id:
        return _err("schedule_not_found", 404)
    # Visibility guard.
    is_assigned = s.assigned_to_id == current_user.id
    is_member = db.session.execute(
        task_schedule_assignees.select().where(
            (task_schedule_assignees.c.schedule_id == s.id) &
            (task_schedule_assignees.c.user_id == current_user.id)
        )
    ).first() is not None
    from app.services.permissions import has_permission
    if not (is_assigned or is_member or has_permission("tasks.view_all")):
        return _err("forbidden", 403)
    return jsonify({"schedule": _schedule_brief(s)})


@schedules_bp.route("/<int:schedule_id>/toggle", methods=["POST"])
def schedule_toggle(schedule_id):
    """MARSOUD-MOBILE-UX18-01 (item 9) — pause/resume a
    recurring schedule from mobile. Same visibility guard as
    the detail read; confirm guard required."""
    from app.models.task_schedule import task_schedule_assignees
    s = db.session.get(TaskSchedule, schedule_id)
    if not s or s.company_id != g.active_company.id:
        return _err("schedule_not_found", 404)
    is_assigned = s.assigned_to_id == current_user.id
    is_member = db.session.execute(
        task_schedule_assignees.select().where(
            (task_schedule_assignees.c.schedule_id == s.id) &
            (task_schedule_assignees.c.user_id == current_user.id)
        )
    ).first() is not None
    from app.services.permissions import has_permission
    if not (is_assigned or is_member
            or has_permission("tasks.view_all")):
        return _err("forbidden", 403)
    if _body().get("confirm") is not True:
        return _err("confirmation_required", 400,
                    extra={"summary": ("إيقاف" if s.active else "تشغيل")
                           + f" جدولة «{s.title}»"})
    s.active = not s.active
    db.session.commit()
    return jsonify({"ok": True, "schedule": _schedule_brief(s)})
