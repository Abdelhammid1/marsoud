"""MARSOUD-LEADS-AUTOMATION-01 (Abdelhamid 2026-12-17) — lead follow-up
automation (batch C, item 9) + WhatsApp username.

One place for:
  · WhatsApp username cleaning/validation + wa.me link building
    (username first, phone fallback handled by callers' existing links).
  · Unified "new lead arrived" notification for every channel
    (manual / mobile / webhook / website form / Google booking /
    reassignment) — bell + Push to the assignee via opsflow notify().
  · Cron reminder job: first-response deadline, missed follow-up,
    stale lead, upcoming meeting (MEETING_REMINDER), with per-company
    thresholds, dedup (lead_reminder_logs), company timezone/weekend/
    work-hours respect, and escalation to managers. NO automatic
    reassignment and NO automatic contact with the lead (no email /
    WhatsApp sending from here — internal notifications only).
  · Conversion reporting: per-source won/rate, first-response time
    from LeadActivity.created_at (server clock, not the backdatable
    activity_date), controlled lost-reason codes, funnel from
    LeadStatusEvent transitions, one conversion-rate definition.
"""
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from urllib.parse import quote

from app import db

log = logging.getLogger("marsoud.leads_automation")

# ─── WhatsApp username ────────────────────────────────────────────────
# Official WhatsApp usernames: 3–35 chars, Latin letters, digits,
# period and underscore. Stored without the leading "@".
_WA_USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{3,35}$")


def clean_whatsapp_username(raw):
    """Strip whitespace + leading @. Returns '' for empty input."""
    s = str(raw or "").strip()
    s = re.sub(r"\s+", "", s)
    while s.startswith("@"):
        s = s[1:]
    return s.strip()


def validate_whatsapp_username(raw):
    """-> (cleaned_or_None, error_or_None). Empty input is valid (None)."""
    s = clean_whatsapp_username(raw)
    if not s:
        return None, None
    if not _WA_USERNAME_RE.match(s):
        return None, ("يوزر نيم واتساب غير صحيح: من 3 إلى 35 حرفًا، "
                      "حروف لاتينية وأرقام ونقطة وشرطة سفلية فقط")
    return s, None


def whatsapp_username_url(username, text=None):
    """https://wa.me/<username>[?text=...] or None when no username."""
    s = clean_whatsapp_username(username)
    if not s or not _WA_USERNAME_RE.match(s):
        return None
    url = f"https://wa.me/{s}"
    if text:
        url += "?text=" + quote(str(text))
    return url


# ─── Unified arrival notification ─────────────────────────────────────
CHANNEL_LABELS_AR = {
    "manual": "إدخال يدوي",
    "mobile": "تطبيق الموبايل",
    "webhook": "إعلان / نموذج موقع (webhook)",
    "website": "نموذج موقع الشركة",
    "booking": "حجز Google",
    "reassign": "إعادة إسناد",
    "whatsapp": "واتساب",
}


def notify_new_lead(lead, channel="manual", actor_id=None,
                    extra_user_ids=()):
    """Bell + Push (NEW_LEAD is push-enabled) to the assignee for every
    arrival channel, plus any extra recipients (e.g. owners for the
    website form). The actor is not notified about their own action
    (manual self-create / self-reassign stays silent). Best-effort:
    never raises into the creation path. Returns notified user ids."""
    try:
        from app.services.opsflow_extras import notify
        from app.services.url_ids import encode_id
        recipients = []
        for uid in [lead.assigned_to_id, *(extra_user_ids or ())]:
            if uid and uid != actor_id and uid not in recipients:
                recipients.append(uid)
        label = CHANNEL_LABELS_AR.get(channel, channel)
        if channel == "reassign":
            title = f"أُسند إليك عميل محتمل: {lead.client_name}"
        else:
            title = f"عميل محتمل جديد ({label}): {lead.client_name}"
        body_bits = [b for b in (
            lead.number, lead.phone,
            (lead.service_needed or "")[:80] or None) if b]
        for uid in recipients:
            notify(uid, company_id=lead.company_id, kind="NEW_LEAD",
                   title=title, body=" · ".join(body_bits),
                   link_url=f"/leads/{encode_id(lead.id)}")
        return recipients
    except Exception:
        log.exception("notify_new_lead failed lead=%s channel=%s",
                      getattr(lead, "id", "?"), channel)
        try:
            db.session.rollback()
        except Exception:
            pass
        return []


# ─── Controlled lost reasons ──────────────────────────────────────────
LOST_REASON_CODES = {
    "PRICE": "السعر مرتفع",
    "COMPETITOR": "اختار منافسًا",
    "NO_BUDGET": "لا توجد ميزانية",
    "NO_NEED": "لا حاجة حاليًا / توقيت غير مناسب",
    "NO_RESPONSE": "توقف عن الرد",
    "FEATURES": "نقص مزايا مطلوبة",
    "OTHER": "أخرى",
}


def lost_reason_label(code):
    return LOST_REASON_CODES.get(code or "", code or "غير محدد")


# ─── Conversion reporting ─────────────────────────────────────────────
def conversion_rate(won, lost):
    """THE definition, everywhere: won / (won + lost) closed deals.
    Parked (NO_RESPONSE/UNQUALIFIED) and open leads never count."""
    closed = (won or 0) + (lost or 0)
    return round(won * 100.0 / closed, 1) if closed else 0.0


def lead_conversion_report(company_id, date_from=None, date_to=None):
    """Per-source won/rate, first-response time, lost reasons, funnel
    from status transitions. Company-scoped; optional created_at window
    (date objects, inclusive)."""
    from app.models import Lead, LeadStatus, LeadStatusEvent, LeadActivity
    q = Lead.query.filter_by(company_id=company_id).filter(
        Lead.deleted_at.is_(None))
    if date_from:
        q = q.filter(Lead.created_at >= datetime.combine(
            date_from, datetime.min.time()))
    if date_to:
        q = q.filter(Lead.created_at < datetime.combine(
            date_to + timedelta(days=1), datetime.min.time()))
    leads = q.all()
    ids = [l.id for l in leads]

    # First response = first LeadActivity.created_at (server time the
    # activity was recorded) minus lead creation. activity_date is
    # user-typed/backdatable and deliberately NOT used.
    first_act = {}
    if ids:
        rows = (db.session.query(LeadActivity.lead_id,
                                 db.func.min(LeadActivity.created_at))
                .filter(LeadActivity.company_id == company_id,
                        LeadActivity.lead_id.in_(ids))
                .group_by(LeadActivity.lead_id).all())
        first_act = {lid: ts for lid, ts in rows if ts}

    def _resp_hours(lead):
        ts = first_act.get(lead.id)
        if not ts or not lead.created_at:
            return None
        return max(0.0, (ts - lead.created_at).total_seconds() / 3600.0)

    sources = {}
    resp_all = []
    lost_reasons = Counter()
    for l in leads:
        src = (l.source or "").strip() or "غير محدد"
        b = sources.setdefault(src, {"source": src, "leads": 0, "won": 0,
                                     "lost": 0, "_resp": []})
        b["leads"] += 1
        if l.status == LeadStatus.WON:
            b["won"] += 1
        elif l.status == LeadStatus.LOST:
            b["lost"] += 1
            lost_reasons[lost_reason_label(
                getattr(l, "lost_reason_code", None))] += 1
        h = _resp_hours(l)
        if h is not None:
            b["_resp"].append(h)
            resp_all.append(h)
    source_rows = []
    for b in sources.values():
        resp = b.pop("_resp")
        b["conversion_rate"] = conversion_rate(b["won"], b["lost"])
        b["avg_first_response_hours"] = (
            round(sum(resp) / len(resp), 1) if resp else None)
        b["responded"] = len(resp)
        source_rows.append(b)
    source_rows.sort(key=lambda r: (-r["leads"], r["source"]))

    # Funnel from transitions: distinct leads that ever ENTERED each
    # stage (LeadStatusEvent.to_status), not a current-status snapshot.
    funnel = []
    entered = {}
    if ids:
        rows = (db.session.query(LeadStatusEvent.to_status,
                                 db.func.count(db.distinct(
                                     LeadStatusEvent.lead_id)))
                .filter(LeadStatusEvent.lead_id.in_(ids))
                .group_by(LeadStatusEvent.to_status).all())
        entered = {st: n for st, n in rows}
    for st in LeadStatus:
        funnel.append({"status": st, "label_ar": st.label_ar,
                       "entered": entered.get(st, 0)})

    won = sum(1 for l in leads if l.status == LeadStatus.WON)
    lost = sum(1 for l in leads if l.status == LeadStatus.LOST)
    return {
        "total": len(leads), "won": won, "lost": lost,
        "conversion_rate": conversion_rate(won, lost),
        "sources": source_rows,
        "avg_first_response_hours": (
            round(sum(resp_all) / len(resp_all), 1) if resp_all else None),
        "median_first_response_hours": _median(resp_all),
        "responded": len(resp_all),
        "unresponded": len(leads) - len(resp_all),
        "lost_reasons": [{"label": k, "count": v}
                         for k, v in lost_reasons.most_common()],
        "funnel": funnel,
    }


def _median(values):
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    v = s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2
    return round(v, 1)


# ─── Reminder job ─────────────────────────────────────────────────────
MANAGER_ROLES = ("owner", "admin", "sales_manager", "ceo")
OPEN_EXCLUDED = ("WON", "LOST", "NO_RESPONSE", "UNQUALIFIED")


def _company_managers(company_id, exclude_id=None):
    from app.models.user import user_companies
    rows = db.session.execute(
        user_companies.select().where(
            (user_companies.c.company_id == company_id) &
            (user_companies.c.role.in_(MANAGER_ROLES)))).fetchall()
    out = []
    for r in rows:
        if r.user_id != exclude_id and r.user_id not in out:
            out.append(r.user_id)
    return out


def _parse_hm(value, default):
    try:
        h, m = str(value or "").split(":")
        h, m = int(h), int(m)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except (TypeError, ValueError):
        pass
    return default


def _within_work_window(company, now_utc):
    """Company timezone + weekend + work-hours respect."""
    from app.services.time import now_in_company_tz
    # now_in_company_tz reads the wall clock; for an injected now_utc
    # convert explicitly so tests/cron agree.
    from zoneinfo import ZoneInfo
    tz_name = getattr(company, "timezone", None) or "Asia/Riyadh"
    try:
        local = (now_utc.replace(tzinfo=ZoneInfo("UTC"))
                 .astimezone(ZoneInfo(tz_name)).replace(tzinfo=None))
    except Exception:
        local = now_in_company_tz(company)
    if local.weekday() in company.rest_weekdays:
        return False, local
    start = _parse_hm(getattr(company, "lead_work_start", None), 9 * 60)
    end = _parse_hm(getattr(company, "lead_work_end", None), 18 * 60)
    minutes = local.hour * 60 + local.minute
    if start <= end:
        return start <= minutes < end, local
    return minutes >= start or minutes < end, local


def _send_once(company_id, lead, kind, dedupe_key, recipients,
               title, body):
    """Dedup via lead_reminder_logs unique dedupe_key, then bell+Push.
    Returns number of recipients notified (0 when already sent)."""
    from app.models.crm import LeadReminderLog
    from app.services.opsflow_extras import notify
    from app.services.url_ids import encode_id
    recipients = [r for r in dict.fromkeys(recipients) if r]
    if not recipients:
        return 0
    exists = LeadReminderLog.query.filter_by(
        dedupe_key=dedupe_key).first()
    if exists:
        return 0
    db.session.add(LeadReminderLog(
        company_id=company_id, lead_id=lead.id, kind=kind,
        dedupe_key=dedupe_key, recipient_id=recipients[0]))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return 0
    for uid in recipients:
        notify(uid, company_id=company_id, kind=kind, title=title,
               body=body, link_url=f"/leads/{encode_id(lead.id)}")
    return len(recipients)



def _meeting_label(company, mt_utc):
    from app.services.time import to_company_tz_str
    return to_company_tz_str(mt_utc, company, "%Y-%m-%d %H:%M") or \
        mt_utc.strftime("%Y-%m-%d %H:%M")


def process_lead_reminders(now_utc=None, company_id=None):
    """Cron job (cron.tick). Internal notifications only — never
    reassigns a lead and never contacts the lead."""
    from app.models import Company, Lead, LeadStatus, LeadActivity
    now = now_utc or datetime.utcnow()
    q = Company.query.filter_by(is_active=True).filter(
        Company.deleted_at.is_(None))
    if company_id:
        q = q.filter(Company.id == company_id)
    summary = {"companies": 0, "skipped_disabled": 0,
               "skipped_off_hours": 0, "first_response": 0,
               "followup_overdue": 0, "stale": 0, "meeting": 0,
               "escalations": 0}
    for company in q.all():
        if (not getattr(company, "lead_auto_enabled", True)
                or getattr(company, "lead_auto_superadmin_disabled",
                           False)):
            summary["skipped_disabled"] += 1
            continue
        ok, _local = _within_work_window(company, now)
        if not ok:
            summary["skipped_off_hours"] += 1
            continue
        summary["companies"] += 1
        first_h = company.lead_first_response_hours or 4
        grace_h = company.lead_followup_grace_hours or 24
        stale_d = company.lead_stale_days or 7
        meeting_h = company.lead_meeting_reminder_hours or 24
        esc_h = company.lead_escalation_hours or 24

        leads = (Lead.query.filter_by(company_id=company.id)
                 .filter(Lead.deleted_at.is_(None),
                         Lead.converted_at.is_(None),
                         Lead.status.notin_(
                             [LeadStatus[s] for s in OPEN_EXCLUDED]))
                 .all())
        if not leads:
            continue
        acts = defaultdict(list)
        ids = [l.id for l in leads]
        for i in range(0, len(ids), 400):
            rows = (LeadActivity.query.filter(
                LeadActivity.company_id == company.id,
                LeadActivity.lead_id.in_(ids[i:i + 400]))
                .order_by(LeadActivity.created_at.desc(),
                          LeadActivity.id.desc()).all())
            for a in rows:
                acts[a.lead_id].append(a)

        for lead in leads:
            al = acts.get(lead.id, [])
            last_act = al[0] if al else None
            follow_up = next((a.follow_up_date for a in al
                              if a.follow_up_date), None)
            name = lead.client_name

            def escalate(rule, dedupe, overdue_label):
                managers = _company_managers(
                    company.id, exclude_id=lead.assigned_to_id)
                n = _send_once(
                    company.id, lead, "LEAD_ESCALATION", dedupe,
                    managers,
                    f"تصعيد: تأخر متابعة عميل محتمل — {name}",
                    f"{overdue_label} والمسؤول لم يتحرك بعد. "
                    f"الليد لم يُعاد إسناده تلقائيًا.")
                if n:
                    summary["escalations"] += 1

            # 1) First-response deadline: no activity at all yet.
            if not al and lead.created_at:
                age_h = (now - lead.created_at).total_seconds() / 3600
                if age_h >= first_h:
                    n = _send_once(
                        company.id, lead, "LEAD_REMINDER",
                        f"first:{lead.id}:{lead.created_at.isoformat()}",
                        [lead.assigned_to_id],
                        f"أول رد متأخر: {name}",
                        f"وصل الليد من {age_h:.0f} ساعة ولسه مفيش "
                        f"أي نشاط مسجل (المهلة {first_h} ساعة).")
                    if n:
                        summary["first_response"] += 1
                if age_h >= first_h + esc_h:
                    escalate("first",
                             f"esc-first:{lead.id}:"
                             f"{lead.created_at.isoformat()}",
                             f"أول رد متأخر {age_h:.0f} ساعة")
                continue

            # 2) Missed follow-up.
            if follow_up and follow_up < now - timedelta(hours=grace_h):
                overdue_h = (now - follow_up).total_seconds() / 3600
                n = _send_once(
                    company.id, lead, "LEAD_REMINDER",
                    f"fu:{lead.id}:{follow_up.isoformat()}",
                    [lead.assigned_to_id],
                    f"متابعة فائتة: {name}",
                    f"موعد المتابعة فات من {overdue_h:.0f} ساعة.")
                if n:
                    summary["followup_overdue"] += 1
                if overdue_h >= grace_h + esc_h:
                    escalate("fu",
                             f"esc-fu:{lead.id}:{follow_up.isoformat()}",
                             f"متابعة فائتة من {overdue_h:.0f} ساعة")
            # 3) Stale: no recent activity and no future follow-up.
            elif last_act is not None:
                idle = now - (last_act.created_at or now)
                future_fu = follow_up and follow_up >= now
                if not future_fu and idle >= timedelta(days=stale_d):
                    n = _send_once(
                        company.id, lead, "LEAD_REMINDER",
                        f"stale:{lead.id}:{last_act.id}",
                        [lead.assigned_to_id],
                        f"ليد راكد: {name}",
                        f"آخر نشاط من {idle.days} يوم ومفيش متابعة "
                        f"مجدولة (العتبة {stale_d} أيام).")
                    if n:
                        summary["stale"] += 1
                    if idle >= timedelta(days=stale_d, hours=esc_h):
                        escalate("stale",
                                 f"esc-stale:{lead.id}:{last_act.id}",
                                 f"ركود {idle.days} يوم")

            # 4) Upcoming meeting.
            mt = lead.next_meeting
            if mt and now < mt <= now + timedelta(hours=meeting_h):
                n = _send_once(
                    company.id, lead, "MEETING_REMINDER",
                    f"meeting:{lead.id}:{mt.isoformat()}",
                    [lead.assigned_to_id],
                    f"اجتماع قادم: {name}",
                    "الاجتماع " + _meeting_label(company, mt) + ".")
                if n:
                    summary["meeting"] += 1
    return summary
