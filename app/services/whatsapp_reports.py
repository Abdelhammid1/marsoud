"""MARSOUD-WHATSAPP-REPORTS-01 (Abdelhamid 2026-12-17) — batch 6
(final): company WhatsApp reports + completion.

- Reports: inbound/outbound volume + failure states, first-response
  time, SLA met/breached + breach-risk forecast BEFORE the deadline,
  estimated conversation cost per external system / template /
  employee / ad campaign (company-entered rates — an estimate,
  never presented as Meta's invoice), Excel/PDF export.
- CSAT: quick-reply buttons after a conversation closes; report
  per employee + department.
- Safe segmented broadcast: opt-in list only, gradual batches +
  daily cap, auto-stop on opt-out/complaint rate, A/B two
  templates, confirm guard + documented reason to start.
- Catalog: products from Marsoud inventory sent as an interactive
  list; a draft order converts to a DRAFT invoice behind a guard.
- WhatsApp Flows: definitions kept here; sending needs the flow
  published in Meta first (explicit plan in docs/whatsapp-flows.md);
  nfm_reply responses are recorded + turned into draft orders /
  lead activities. Simulated in audits.
- Unified identity: phone + username + external systems in one
  profile; duplicate-lead prevention.
- Customer data export / deletion on request, guard + reason.
- Mobile push deep link: WHATSAPP_MESSAGE is push-enabled and
  carries /whatsapp/<id> (see services/opsflow_extras).
- Superadmin completion stats + export (no bodies, no secrets).

Graph calls go through the batch-2 injectable opener (mocked in
audits — nothing is ever sent for real while building).
"""
import hashlib
import io
import json
import logging
import statistics
from datetime import datetime, timedelta

from app import db
from app.services.whatsapp_foundation import WhatsAppError, audit

log = logging.getLogger("marsoud.whatsapp")

GRAPH_OPENER = None  # tests inject a fake Graph opener here

CSAT_BUTTONS = (("csat:5", "ممتاز"), ("csat:3", "جيد"),
                ("csat:1", "يحتاج تحسين"))
COST_CATEGORIES = ("UTILITY", "MARKETING", "AUTHENTICATION",
                   "SERVICE")
COST_CATEGORY_LABELS_AR = {
    "UTILITY": "خدمة (قوالب متابعة/فاتورة/موعد)",
    "MARKETING": "تسويق",
    "AUTHENTICATION": "رمز تحقق",
    "SERVICE": "رد داخل مهلة الـ24 ساعة",
}


def _company(company_id):
    from app.models import Company
    return db.session.get(Company, company_id)


def _integration_for(conv):
    from app.models import WhatsAppIntegration
    if conv is not None and conv.integration_id:
        row = WhatsAppIntegration.query.filter_by(
            id=conv.integration_id,
            company_id=conv.company_id).first()
        if row:
            return row
    return WhatsAppIntegration.default_for_company(conv.company_id)


# ─── Reports ────────────────────────────────────────────────────
def _rate_lookup(company_id):
    from app.models import WhatsAppCostRate
    rows = WhatsAppCostRate.query.filter_by(
        company_id=company_id).all()
    by_template, by_external, by_category = {}, {}, {}
    for row in rows:
        if row.template_name:
            by_template[row.template_name] = float(row.rate or 0)
        elif row.external_system_id:
            by_external[row.external_system_id] = float(row.rate or 0)
        else:
            by_category[(row.category or "UTILITY").upper()] = \
                float(row.rate or 0)
    return by_template, by_external, by_category


def set_cost_rates(company_id, rates, actor_id=None):
    """rates: {CATEGORY: rate} company-entered estimates."""
    from app.models import WhatsAppCostRate
    company = _company(company_id)
    for category, raw in (rates or {}).items():
        category = (category or "").upper()
        if category not in COST_CATEGORIES:
            continue
        try:
            rate = max(0.0, float(raw))
        except (TypeError, ValueError):
            raise WhatsAppError(
                "سعر التكلفة لازم يكون رقمًا (مثال: 0.05).")
        row = WhatsAppCostRate.query.filter_by(
            company_id=company_id, category=category,
            template_name=None, external_system_id=None).first()
        if row is None:
            row = WhatsAppCostRate(
                company_id=company_id, category=category,
                currency=(company.base_currency if company
                          else "SAR"))
            db.session.add(row)
        row.rate = rate
    audit(company_id, "cost_rates_set", actor_id=actor_id,
          detail=",".join(sorted(rates or {})))
    db.session.commit()
    return _rate_lookup(company_id)[2]


def sla_risk_rows(company_id=None, now=None, limit=50):
    """Open conversations whose first-response SLA is breached or
    about to breach (≤25% of the window left, min 10 minutes) —
    the forecast that warns BEFORE the deadline passes."""
    from app.models import WhatsAppConversation
    now = now or datetime.utcnow()
    query = WhatsAppConversation.query.filter(
        WhatsAppConversation.sla_due_at.isnot(None),
        WhatsAppConversation.first_response_at.is_(None),
        WhatsAppConversation.status != "resolved")
    if company_id:
        query = query.filter(
            WhatsAppConversation.company_id == company_id)
    rows = []
    for conv in query.order_by(
            WhatsAppConversation.sla_due_at).limit(500).all():
        remaining = (conv.sla_due_at - now).total_seconds() / 60.0
        window = 60.0
        if conv.first_inbound_at:
            window = max(1.0, (conv.sla_due_at
                               - conv.first_inbound_at
                               ).total_seconds() / 60.0)
        warn_at = max(10.0, window * 0.25)
        if remaining < 0:
            level = "breached"
        elif remaining <= warn_at:
            level = "at_risk"
        else:
            continue
        rows.append({
            "conversation": conv, "level": level,
            "remaining_minutes": round(remaining),
            "level_label_ar": ("عدّت المهلة ولسه مفيش رد"
                               if level == "breached" else
                               "قربت تعدّي المهلة — رد دلوقتي"),
        })
        if len(rows) >= limit:
            break
    return rows


def check_sla_risk(now=None):
    """Cron: warn assignee + managers BEFORE first-response SLA
    breach (once per conversation), push deep-links to the thread."""
    now = now or datetime.utcnow()
    warned = 0
    for row in sla_risk_rows(now=now, limit=200):
        conv = row["conversation"]
        if row["level"] != "at_risk" or conv.sla_risk_notified_at:
            continue
        conv.sla_risk_notified_at = now
        warned += 1
        try:
            from app.models.user import user_companies
            from app.services.opsflow_extras import notify
            recipients = set()
            if conv.assigned_to_id:
                recipients.add(conv.assigned_to_id)
            rows = db.session.execute(
                user_companies.select().where(
                    user_companies.c.company_id == conv.company_id,
                    user_companies.c.role.in_(
                        ("owner", "admin", "sales_manager",
                         "ceo")))).fetchall()
            recipients.update(r.user_id for r in rows)
            for uid in recipients:
                notify(uid, company_id=conv.company_id,
                       kind="WHATSAPP_MESSAGE",
                       title="قربت تعدّي مهلة أول رد: "
                             f"{conv.display_name}",
                       body=f"باقي حوالي "
                            f"{max(1, row['remaining_minutes'])} "
                            "دقيقة على مهلة أول رد — افتح المحادثة "
                            "ورد على العميل.",
                       link_url=f"/whatsapp/{conv.id}")
        except Exception:
            log.exception("whatsapp SLA risk notify failed")
    if warned:
        db.session.commit()
    return {"warned": warned}


def company_report(company_id, days=30, now=None):
    """One company report dict (period = last `days` days)."""
    from app.models import (User, WhatsAppBroadcast,
                            WhatsAppCatalogOrder, WhatsAppConversation,
                            WhatsAppCsatSurvey,
                            WhatsAppExternalSystem, WhatsAppMessage,
                            WhatsAppTemplate)
    now = now or datetime.utcnow()
    days = max(1, min(365, int(days or 30)))
    since = now - timedelta(days=days)
    company = _company(company_id)
    messages = (WhatsAppMessage.query.filter(
        WhatsAppMessage.company_id == company_id,
        WhatsAppMessage.created_at >= since).all())
    inbound = [m for m in messages if m.direction == "in"]
    outbound = [m for m in messages if m.direction == "out"]
    by_status = {}
    for msg in outbound:
        by_status[msg.status] = by_status.get(msg.status, 0) + 1
    failures = [m for m in outbound if m.status == "failed"]
    failure_reasons = {}
    for msg in failures:
        key = msg.error_code or "بدون كود"
        failure_reasons[key] = failure_reasons.get(key, 0) + 1

    convs = (WhatsAppConversation.query.filter_by(
        company_id=company_id).all())
    first_minutes = []
    sla_met = sla_breached = 0
    for conv in convs:
        if conv.first_inbound_at and conv.first_response_at and \
                conv.first_response_at >= since:
            first_minutes.append(
                (conv.first_response_at - conv.first_inbound_at
                 ).total_seconds() / 60.0)
        if conv.sla_due_at and conv.sla_due_at >= since:
            if conv.first_response_at and \
                    conv.first_response_at <= conv.sla_due_at:
                sla_met += 1
            elif now > conv.sla_due_at:
                sla_breached += 1
    first_minutes.sort()

    def _pct(p):
        if not first_minutes:
            return None
        idx = min(len(first_minutes) - 1,
                  int(round(p * (len(first_minutes) - 1))))
        return round(first_minutes[idx], 1)

    # ── Estimated cost ──
    template_category = {
        t.name: (t.category or "UTILITY").upper()
        for t in WhatsAppTemplate.query.filter_by(
            company_id=company_id).all()}
    by_template_rate, by_external_rate, by_category_rate = \
        _rate_lookup(company_id)
    conv_campaign = {c.id: c.referral_campaign for c in convs}
    user_names = {u.id: u.full_name for u in User.query.all()}
    system_names = {s.id: s.name for s in
                    WhatsAppExternalSystem.query.filter_by(
                        company_id=company_id).all()}
    cost_total = 0.0
    cost_by = {"category": {}, "template": {}, "employee": {},
               "external": {}, "campaign": {}}
    billable = 0
    for msg in outbound:
        if msg.status not in ("sent", "delivered", "read"):
            continue
        billable += 1
        category = template_category.get(
            msg.template_name, "SERVICE") if msg.template_name \
            else "SERVICE"
        rate = by_template_rate.get(msg.template_name)
        if rate is None and msg.external_system_id:
            rate = by_external_rate.get(msg.external_system_id)
        if rate is None:
            rate = by_category_rate.get(category, 0.0)
        cost_total += rate
        for bucket, key in (
                ("category", COST_CATEGORY_LABELS_AR.get(
                    category, category)),
                ("template", msg.template_name or "رد حر/وسائط"),
                ("employee", user_names.get(msg.sent_by_id)
                 or "تلقائي/نظام"),
                ("external", system_names.get(
                    msg.external_system_id) or "مرصود مباشرة"),
                ("campaign", conv_campaign.get(msg.conversation_id)
                 or "بدون حملة إعلان")):
            entry = cost_by[bucket].setdefault(
                key, {"count": 0, "cost": 0.0})
            entry["count"] += 1
            entry["cost"] = round(entry["cost"] + rate, 4)
    referral_cost = {}
    for conv in convs:
        if conv.referral_campaign and conv.referral_cost:
            referral_cost[conv.referral_campaign] = round(
                referral_cost.get(conv.referral_campaign, 0.0)
                + float(conv.referral_cost), 2)

    csat = csat_report(company_id, since=since)
    broadcasts = (WhatsAppBroadcast.query.filter_by(
        company_id=company_id)
        .order_by(WhatsAppBroadcast.id.desc()).limit(20).all())
    orders = (WhatsAppCatalogOrder.query.filter(
        WhatsAppCatalogOrder.company_id == company_id,
        WhatsAppCatalogOrder.created_at >= since).all())
    return {
        "company": company, "days": days, "since": since,
        "until": now,
        "currency": company.base_currency if company else "SAR",
        "inbound": len(inbound), "outbound": len(outbound),
        "by_status": by_status, "failed": len(failures),
        "failure_reasons": failure_reasons,
        "conversations": len(convs),
        "open_conversations": sum(
            1 for c in convs if c.status != "resolved"),
        "first_response": {
            "count": len(first_minutes),
            "avg_minutes": (round(statistics.mean(first_minutes), 1)
                            if first_minutes else None),
            "median_minutes": _pct(0.5), "p90_minutes": _pct(0.9),
        },
        "sla": {"met": sla_met, "breached": sla_breached,
                "at_risk": sla_risk_rows(company_id, now=now)},
        "cost": {
            "total": round(cost_total, 2), "billable": billable,
            "by_category": cost_by["category"],
            "by_template": cost_by["template"],
            "by_employee": cost_by["employee"],
            "by_external": cost_by["external"],
            "by_campaign": cost_by["campaign"],
            "referral_cost_by_campaign": referral_cost,
            "rates": by_category_rate,
            "rates_configured": bool(by_category_rate
                                     or by_template_rate
                                     or by_external_rate),
        },
        "csat": csat,
        "broadcasts": broadcasts,
        "orders": {"count": len(orders),
                   "converted": sum(1 for o in orders
                                    if o.status == "converted"),
                   "total": round(sum(float(o.total or 0)
                                      for o in orders), 2)},
    }


def _report_rows(report):
    """Flat (section, label, value) rows shared by Excel/PDF."""
    rows = [
        ("الحجم", "رسائل واردة", report["inbound"]),
        ("الحجم", "رسائل صادرة", report["outbound"]),
        ("الحجم", "إرسال فاشل", report["failed"]),
        ("الحجم", "محادثات مفتوحة", report["open_conversations"]),
    ]
    for status, count in sorted(report["by_status"].items()):
        rows.append(("حالات الصادر", status, count))
    for code, count in sorted(report["failure_reasons"].items()):
        rows.append(("أسباب الفشل (كود Meta)", code, count))
    fr = report["first_response"]
    rows += [
        ("زمن أول رد (دقيقة)", "المتوسط", fr["avg_minutes"]),
        ("زمن أول رد (دقيقة)", "الوسيط", fr["median_minutes"]),
        ("زمن أول رد (دقيقة)", "90% ردّوا خلال",
         fr["p90_minutes"]),
        ("مهلة أول رد SLA", "اتحققت", report["sla"]["met"]),
        ("مهلة أول رد SLA", "فاتت", report["sla"]["breached"]),
        ("مهلة أول رد SLA", "في خطر دلوقتي",
         len(report["sla"]["at_risk"])),
        ("التكلفة التقديرية", "الإجمالي",
         f"{report['cost']['total']} {report['currency']}"),
    ]
    for bucket, title in (("by_category", "تكلفة حسب الفئة"),
                          ("by_template", "تكلفة حسب القالب"),
                          ("by_employee", "تكلفة حسب الموظف"),
                          ("by_external", "تكلفة حسب النظام الخارجي"),
                          ("by_campaign", "تكلفة حسب حملة الإعلان")):
        for key, entry in sorted(report["cost"][bucket].items()):
            rows.append((title, key,
                         f"{entry['count']} رسالة · "
                         f"{entry['cost']} {report['currency']}"))
    csat = report["csat"]
    rows += [
        ("رضا العملاء CSAT", "قيّموا", csat["answered"]),
        ("رضا العملاء CSAT", "المتوسط من 5", csat["avg_score"]),
        ("رضا العملاء CSAT", "نسبة الرضا %", csat["satisfied_pct"]),
    ]
    for name, entry in sorted(csat["by_employee"].items()):
        rows.append(("رضا حسب الموظف", name,
                     f"{entry['count']} تقييم · متوسط "
                     f"{entry['avg']}"))
    for name, entry in sorted(csat["by_department"].items()):
        rows.append(("رضا حسب القسم", name,
                     f"{entry['count']} تقييم · متوسط "
                     f"{entry['avg']}"))
    rows += [
        ("طلبات الكتالوج", "طلبات", report["orders"]["count"]),
        ("طلبات الكتالوج", "حُوّلت لفواتير مسودة",
         report["orders"]["converted"]),
    ]
    return rows


def export_report_excel(report):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "تقرير واتساب"
    ws.sheet_view.rightToLeft = True
    company = report["company"]
    ws["A1"] = f"تقرير واتساب — {company.name if company else ''}"
    ws["A1"].font = Font(size=15, bold=True, color="0A2540")
    ws["A2"] = (f"آخر {report['days']} يوم · التكلفة تقديرية "
                "بأسعار الشركة المضبوطة، ليست فاتورة Meta")
    ws["A2"].font = Font(size=10, color="64748B")
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 42
    ws.column_dimensions["C"].width = 26
    header_fill = PatternFill("solid", fgColor="0A2540")
    row = 4
    for col, title in enumerate(("القسم", "البند", "القيمة"), 1):
        cell = ws.cell(row=row, column=col, value=title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="right")
    for section, label, value in _report_rows(report):
        row += 1
        ws.cell(row=row, column=1, value=section)
        ws.cell(row=row, column=2, value=label)
        ws.cell(row=row, column=3,
                value="—" if value is None else value)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def export_report_pdf(report):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.pdfgen import canvas
    from app.services.export import ar
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    company = report["company"]
    y = 28 * cm
    pdf.setFont("Amiri-Bold", 16)
    pdf.drawRightString(
        19.5 * cm, y,
        ar(f"تقرير واتساب — {company.name if company else ''}"))
    y -= 0.8 * cm
    pdf.setFont("Amiri", 11)
    pdf.drawRightString(
        19.5 * cm, y,
        ar(f"آخر {report['days']} يوم · التكلفة تقديرية بأسعار "
           "الشركة المضبوطة، ليست فاتورة Meta"))
    y -= 1.1 * cm
    for section, label, value in _report_rows(report):
        if y < 2 * cm:
            pdf.showPage()
            y = 28 * cm
            pdf.setFont("Amiri", 11)
        pdf.drawRightString(19.5 * cm, y, ar(f"{section} — {label}"))
        pdf.drawString(1.5 * cm, y,
                       ar("—" if value is None else str(value)))
        y -= 0.62 * cm
    pdf.showPage()
    pdf.save()
    buf.seek(0)
    return buf


# ─── CSAT (رضا العملاء بعد الإغلاق) ────────────────────────────
def send_csat(conv, actor_id=None, opener=None, force=False):
    """Send the satisfaction buttons for a CLOSED conversation.
    Inside the 24h window only (buttons are a service message);
    outside it we say so plainly instead of failing at Meta.
    Idempotent per close cycle."""
    from app.models import WhatsAppCsatSurvey
    from app.services.whatsapp_inbox import enqueue_send, window_state
    company = _company(conv.company_id)
    if company is not None and company.whatsapp_superadmin_disabled:
        raise WhatsAppError("واتساب موقوف لشركتك من إدارة المنصة.")
    if conv.status != "resolved" and not force:
        raise WhatsAppError(
            "تقييم الرضا يُرسل بعد إغلاق المحادثة — أغلقها أولًا.")
    state = window_state(conv)
    if not state["open"]:
        raise WhatsAppError(
            "عدّت مهلة الـ24 ساعة، فلا يمكن إرسال أزرار التقييم "
            "دلوقتي. هيُرسل تلقائيًا عند إغلاق محادثة لسه في "
            "مهلتها لو فعّلت التقييم من شاشة التقارير.")
    closed_key = (conv.closed_at or datetime.utcnow()
                  ).strftime("%Y%m%d%H%M%S")
    existing = WhatsAppCsatSurvey.query.filter_by(
        company_id=conv.company_id, conversation_id=conv.id,
        closed_key=closed_key).first()
    if existing is not None:
        return existing
    integration = _integration_for(conv)
    if integration is None:
        raise WhatsAppError("لا رقم واتساب مربوط بشركتك بعد.")
    survey = WhatsAppCsatSurvey(
        company_id=conv.company_id, conversation_id=conv.id,
        closed_key=closed_key, assigned_to_id=conv.assigned_to_id,
        department=conv.department, status="sent")
    db.session.add(survey)
    db.session.flush()
    payload = {
        "messaging_product": "whatsapp", "to": conv.wa_id,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": "شكرًا لتواصلك معنا. إزاي كانت "
                             "تجربتك؟ قيّمنا بضغطة واحدة:"},
            "action": {"buttons": [
                {"type": "reply",
                 "reply": {"id": bid, "title": title}}
                for bid, title in CSAT_BUTTONS]},
        },
    }
    message = enqueue_send(
        conv, integration, payload, msg_type="interactive",
        body="تقييم رضا: ممتاز / جيد / يحتاج تحسين",
        actor_id=actor_id, source="system",
        opener=opener or GRAPH_OPENER)
    survey.message_id = message.id
    if message.status == "failed":
        survey.status = "failed"
    audit(conv.company_id, "csat_sent",
          integration_id=integration.id, actor_id=actor_id,
          detail=f"conv#{conv.id} survey#{survey.id}")
    db.session.commit()
    return survey


def maybe_send_csat_on_close(conv, actor_id=None, opener=None):
    """Hook from the inbox close action: only when the company
    opted in; failures never break closing the conversation."""
    company = _company(conv.company_id)
    if company is None or not company.whatsapp_csat_enabled:
        return None
    try:
        return send_csat(conv, actor_id=actor_id, opener=opener)
    except Exception:
        db.session.rollback()
        log.exception("whatsapp csat on close failed")
        return None


def handle_csat_reply(conv, message):
    """Button reply csat:<score> → record on the open survey."""
    from app.models import WhatsAppCsatSurvey
    button_id = (message.button_id or "").strip()
    if not button_id.startswith("csat:"):
        return None
    try:
        score = int(button_id.split(":", 1)[1])
    except ValueError:
        return None
    if score not in (1, 3, 5):
        return None
    survey = (WhatsAppCsatSurvey.query.filter_by(
        company_id=conv.company_id, conversation_id=conv.id,
        status="sent")
        .order_by(WhatsAppCsatSurvey.id.desc()).first())
    if survey is None:
        return None
    survey.score = score
    survey.status = "answered"
    survey.answered_at = datetime.utcnow()
    audit(conv.company_id, "csat_answered",
          detail=f"conv#{conv.id} score={score}")
    db.session.commit()
    return survey


def csat_report(company_id, since=None):
    from app.models import User, WhatsAppCsatSurvey
    query = WhatsAppCsatSurvey.query.filter_by(company_id=company_id)
    if since:
        query = query.filter(WhatsAppCsatSurvey.created_at >= since)
    rows = query.all()
    answered = [r for r in rows if r.status == "answered"
                and r.score]
    user_names = {u.id: u.full_name for u in User.query.all()}

    def _group(key_fn):
        out = {}
        for row in answered:
            key = key_fn(row)
            entry = out.setdefault(key, {"count": 0, "sum": 0})
            entry["count"] += 1
            entry["sum"] += row.score
        for entry in out.values():
            entry["avg"] = round(entry.pop("sum") / entry["count"], 2)
        return out

    return {
        "sent": len(rows), "answered": len(answered),
        "avg_score": (round(statistics.mean(
            [r.score for r in answered]), 2) if answered else None),
        "satisfied_pct": (round(100.0 * sum(
            1 for r in answered if r.score >= 3) / len(answered))
            if answered else None),
        "by_employee": _group(
            lambda r: user_names.get(r.assigned_to_id)
            or "بدون مسؤول"),
        "by_department": _group(
            lambda r: r.department or "بدون قسم"),
        "recent": sorted(rows, key=lambda r: r.id,
                         reverse=True)[:20],
    }


# ─── Safe segmented broadcast ───────────────────────────────────
def broadcast_block_reason(company):
    if company is None:
        return "الشركة غير موجودة."
    if company.whatsapp_superadmin_disabled:
        return "واتساب موقوف لشركتك من إدارة المنصة."
    if company.whatsapp_broadcast_superadmin_disabled:
        return "البث موقوف لشركتك من إدارة المنصة — الصندوق " \
               "اليدوي يعمل كالمعتاد."
    if not company.whatsapp_broadcast_enabled:
        return "البث موقوف من إعدادات شركتك — فعّله من شاشة " \
               "التقارير أولًا."
    return None


def _opted_in_wa_ids(company_id):
    """Latest opt action per number is opt_in (consent evidence)."""
    from app.models import WhatsAppOptLog
    latest = {}
    for row in (WhatsAppOptLog.query.filter_by(company_id=company_id)
                .order_by(WhatsAppOptLog.id).all()):
        latest[row.wa_id] = row.action
    return {wa for wa, action in latest.items()
            if action == "opt_in"}


def create_broadcast(company_id, name, template_a, template_b=None,
                     params=None, segment_tag=None,
                     segment_department=None, segment_source=None,
                     batch_size=20, daily_cap=100, stop_rate_pct=5,
                     actor_id=None):
    """Build the recipient list from OPTED-IN conversations only
    (segment filters narrow it further). Draft until the confirm
    guard starts it. A/B variants alternate deterministically."""
    from app.models import (WhatsAppBroadcast,
                            WhatsAppBroadcastRecipient,
                            WhatsAppConversation)
    company = _company(company_id)
    reason = broadcast_block_reason(company)
    if reason:
        raise WhatsAppError(reason)
    name = (name or "").strip()
    if not name:
        raise WhatsAppError("سمّي الحملة اسمًا واضحًا أولًا.")
    for template in (template_a, template_b):
        if template is None:
            continue
        if template.company_id != company_id:
            raise WhatsAppError("القالب لا يخص شركتك.")
        if (template.status or "").upper() != "APPROVED":
            raise WhatsAppError(
                f"القالب «{template.name}» لسه مش معتمد من Meta "
                f"({template.status_label_ar}) — البث يحتاج قالبًا "
                "معتمدًا.")
    opted_in = _opted_in_wa_ids(company_id)
    if not opted_in:
        raise WhatsAppError(
            "لا عملاء وافقوا على الرسائل التسويقية بعد (opt-in). "
            "البث الآمن يُرسل للموافقين فقط — اجمع موافقتهم أولًا "
            "من المحادثات أو الأزرار.")
    query = WhatsAppConversation.query.filter_by(
        company_id=company_id)
    if segment_department:
        query = query.filter_by(department=segment_department)
    if segment_source:
        query = query.filter_by(source_label=segment_source)
    convs = [c for c in query.order_by(
        WhatsAppConversation.id).all()
        if c.wa_id in opted_in and not c.is_blocked
        and not c.opt_out_at
        and (not segment_tag or segment_tag in c.tags)]
    # One recipient per number even across company numbers.
    seen, unique = set(), []
    for conv in convs:
        if conv.wa_id not in seen:
            seen.add(conv.wa_id)
            unique.append(conv)
    if not unique:
        raise WhatsAppError(
            "لا عملاء موافقين مطابقين لهذا التقسيم — خفّف الفلاتر "
            "أو راجع قائمة الموافقة.")
    broadcast = WhatsAppBroadcast(
        company_id=company_id,
        integration_id=template_a.integration_id,
        name=name[:150], template_a_id=template_a.id,
        template_b_id=template_b.id if template_b else None,
        params_json=json.dumps(params or [], ensure_ascii=False),
        segment_tag=segment_tag or None,
        segment_department=segment_department or None,
        segment_source=segment_source or None,
        status="draft",
        batch_size=max(1, min(500, int(batch_size or 20))),
        daily_cap=max(1, min(100000, int(daily_cap or 100))),
        stop_rate_pct=max(1, min(100, int(stop_rate_pct or 5))),
        created_by_id=actor_id)
    db.session.add(broadcast)
    db.session.flush()
    for idx, conv in enumerate(unique):
        db.session.add(WhatsAppBroadcastRecipient(
            company_id=company_id, broadcast_id=broadcast.id,
            conversation_id=conv.id, wa_id=conv.wa_id,
            variant=("B" if template_b and idx % 2 == 1 else "A"),
            status="pending"))
    audit(company_id, "broadcast_created", actor_id=actor_id,
          detail=f"broadcast#{broadcast.id} recipients="
                 f"{len(unique)} ab={bool(template_b)}")
    db.session.commit()
    return broadcast


def start_broadcast(broadcast, confirm=False, reason=None,
                    actor_id=None, opener=None):
    """Confirm guard + documented reason, then first gradual batch."""
    if broadcast.status not in ("draft", "paused"):
        raise WhatsAppError(
            f"الحملة حالتها «{broadcast.status_label_ar}» — "
            "لا يمكن بدؤها دلوقتي.")
    if not confirm:
        raise WhatsAppError(
            "أكّد البدء صراحة: البث هيُرسل لقائمة الموافقة على "
            "دفعات صغيرة ويتوقف تلقائيًا لو زادت الشكاوى/الإيقاف.")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise WhatsAppError(
            "اكتب سبب الحملة باختصار (يُوثَّق مع الإرسال).")
    block = broadcast_block_reason(_company(broadcast.company_id))
    if block:
        raise WhatsAppError(block)
    broadcast.status = "running"
    broadcast.reason = reason[:500]
    broadcast.confirmed_by_id = actor_id
    broadcast.confirmed_at = datetime.utcnow()
    broadcast.started_at = broadcast.started_at or datetime.utcnow()
    audit(broadcast.company_id, "broadcast_started",
          actor_id=actor_id,
          detail=f"broadcast#{broadcast.id} reason={reason[:200]}")
    db.session.commit()
    return process_broadcast(broadcast, opener=opener)


def stop_broadcast(broadcast, reason, actor_id=None,
                   auto=False):
    broadcast.status = "stopped"
    broadcast.stop_reason = (reason or "")[:300]
    broadcast.finished_at = datetime.utcnow()
    audit(broadcast.company_id,
          "broadcast_auto_stopped" if auto else "broadcast_stopped",
          actor_id=actor_id,
          detail=f"broadcast#{broadcast.id} {broadcast.stop_reason}")
    db.session.commit()
    return broadcast


def broadcast_stats(broadcast):
    from app.models import WhatsAppBroadcastRecipient
    rows = WhatsAppBroadcastRecipient.query.filter_by(
        broadcast_id=broadcast.id).all()
    by_status, by_variant = {}, {}
    for row in rows:
        by_status[row.status] = by_status.get(row.status, 0) + 1
        entry = by_variant.setdefault(
            row.variant, {"total": 0, "sent": 0, "opted_out": 0,
                          "complained": 0, "failed": 0})
        entry["total"] += 1
        if row.status in entry:
            entry[row.status] += 1
    sent_like = sum(by_status.get(s, 0) for s in
                    ("sent", "opted_out", "complained"))
    bad = by_status.get("opted_out", 0) + \
        by_status.get("complained", 0)
    return {
        "total": len(rows), "by_status": by_status,
        "by_variant": by_variant, "sent_like": sent_like,
        "bad": bad,
        "bad_rate_pct": (round(100.0 * bad / sent_like, 1)
                         if sent_like else 0.0),
        "pending": by_status.get("pending", 0),
    }


def _broadcast_guard_check(broadcast):
    """Auto-stop when opt-out/complaint rate crosses the threshold
    (min sample 10 sent, so one early opt-out can't kill a list)."""
    stats = broadcast_stats(broadcast)
    if stats["sent_like"] >= 10 and \
            stats["bad_rate_pct"] > broadcast.stop_rate_pct:
        stop_broadcast(
            broadcast,
            f"إيقاف تلقائي لحماية الرقم: نسبة الإيقاف/الشكاوى "
            f"{stats['bad_rate_pct']}% عدّت حد "
            f"{broadcast.stop_rate_pct}%.",
            auto=True)
        return False
    return True


def process_broadcast(broadcast, opener=None, now=None):
    """Send ONE gradual batch (batch_size, daily_cap aware).
    Consent/block/opt-out re-checked per recipient at send time."""
    from app.models import (WhatsAppBroadcastRecipient,
                            WhatsAppConversation)
    from app.services.whatsapp_foundation import (is_blocked,
                                                  is_opted_out)
    from app.services.whatsapp_inbox import send_template
    now = now or datetime.utcnow()
    if broadcast.status != "running":
        return {"sent": 0, "status": broadcast.status}
    block = broadcast_block_reason(_company(broadcast.company_id))
    if block:
        stop_broadcast(broadcast, block, auto=True)
        return {"sent": 0, "status": "stopped"}
    if not _broadcast_guard_check(broadcast):
        return {"sent": 0, "status": "stopped"}
    today_start = now.replace(hour=0, minute=0, second=0,
                              microsecond=0)
    sent_today = WhatsAppBroadcastRecipient.query.filter(
        WhatsAppBroadcastRecipient.broadcast_id == broadcast.id,
        WhatsAppBroadcastRecipient.sent_at >= today_start).count()
    allowance = min(broadcast.batch_size,
                    broadcast.daily_cap - sent_today)
    if allowance <= 0:
        return {"sent": 0, "status": "running",
                "note": "daily_cap"}
    pending = (WhatsAppBroadcastRecipient.query.filter_by(
        broadcast_id=broadcast.id, status="pending")
        .order_by(WhatsAppBroadcastRecipient.id)
        .limit(allowance).all())
    sent = 0
    for recipient in pending:
        conv = db.session.get(WhatsAppConversation,
                              recipient.conversation_id)
        if conv is None or conv.company_id != broadcast.company_id \
                or is_opted_out(broadcast.company_id,
                                recipient.wa_id) \
                or is_blocked(broadcast.company_id,
                              recipient.wa_id) is not None \
                or recipient.wa_id not in _opted_in_wa_ids(
                    broadcast.company_id):
            recipient.status = "skipped"
            recipient.error_message = \
                "لا موافقة سارية/محظور وقت الإرسال"
            db.session.commit()
            continue
        template = broadcast.template_b if \
            recipient.variant == "B" and broadcast.template_b \
            else broadcast.template_a
        integration = _integration_for(conv)
        try:
            message = send_template(
                conv, integration, template,
                params=broadcast.params(),
                actor_id=broadcast.confirmed_by_id,
                opener=opener or GRAPH_OPENER, source="broadcast",
                force=True)
            recipient.message_id = message.id
            recipient.sent_at = now
            recipient.status = ("failed"
                                if message.status == "failed"
                                else "sent")
            if message.status == "failed":
                recipient.error_message = message.error_message
            else:
                sent += 1
        except WhatsAppError as exc:
            recipient.status = "failed"
            recipient.error_message = str(exc)[:300]
        db.session.commit()
        if not _broadcast_guard_check(broadcast):
            break
    stats = broadcast_stats(broadcast)
    if broadcast.status == "running" and stats["pending"] == 0:
        broadcast.status = "completed"
        broadcast.finished_at = now
        audit(broadcast.company_id, "broadcast_completed",
              detail=f"broadcast#{broadcast.id} {stats['by_status']}")
        db.session.commit()
    return {"sent": sent, "status": broadcast.status,
            "pending": stats["pending"]}


def process_running_broadcasts(opener=None, now=None):
    """Cron: one gradual batch per running broadcast."""
    from app.models import WhatsAppBroadcast
    out = {}
    for broadcast in WhatsAppBroadcast.query.filter_by(
            status="running").all():
        out[broadcast.id] = process_broadcast(
            broadcast, opener=opener, now=now)
    return out


def note_broadcast_reaction(company_id, wa_id, kind):
    """Customer opted out / complained after a broadcast → mark the
    recipient + run the auto-stop guard. kind: opted_out/complained."""
    from app.models import WhatsAppBroadcastRecipient
    rows = (WhatsAppBroadcastRecipient.query.filter_by(
        company_id=company_id, wa_id=wa_id, status="sent")
        .order_by(WhatsAppBroadcastRecipient.id.desc()).all())
    touched = []
    for recipient in rows:
        recipient.status = kind
        recipient.reacted_at = datetime.utcnow()
        touched.append(recipient.broadcast_id)
    if touched:
        db.session.commit()
        from app.models import WhatsAppBroadcast
        for broadcast_id in set(touched):
            broadcast = db.session.get(WhatsAppBroadcast,
                                       broadcast_id)
            if broadcast and broadcast.status == "running":
                _broadcast_guard_check(broadcast)
    return touched


# ─── Catalog + draft orders ─────────────────────────────────────
def catalog_products(company_id, limit=30):
    """Active Marsoud inventory products with stock + price."""
    from app.models import Product
    from app.models.inventory import ProductVariant, StockBalance
    products = (Product.query.filter_by(company_id=company_id,
                                        is_active=True)
                .order_by(Product.name).limit(limit).all())
    out = []
    for product in products:
        stock = None
        if product.is_tracked:
            variant_ids = [v.id for v in ProductVariant.query
                           .filter_by(product_id=product.id,
                                      company_id=company_id,
                                      is_active=True).all()]
            stock = 0.0
            if variant_ids:
                for balance in StockBalance.query.filter(
                        StockBalance.variant_id.in_(variant_ids),
                        StockBalance.company_id == company_id).all():
                    stock += float(balance.qty or 0)
        out.append({"product": product, "stock": stock,
                    "price": float(product.default_price or 0)})
    return out


def send_catalog(conv, product_ids=None, actor_id=None,
                 opener=None):
    """Send products as an interactive LIST inside the 24h window
    (Marsoud inventory — not a Meta Commerce catalog sync; see
    system map). Customer picks → list reply product:<id>."""
    from app.models import Product
    from app.services.whatsapp_inbox import enqueue_send, window_state
    state = window_state(conv)
    if not state["open"]:
        raise WhatsAppError(state["label_ar"] + " الكتالوج يُرسل "
                            "داخل مهلة الرد الحر فقط.")
    query = Product.query.filter_by(company_id=conv.company_id,
                                    is_active=True)
    if product_ids:
        query = query.filter(Product.id.in_(product_ids))
    products = query.order_by(Product.name).limit(10).all()
    if not products:
        raise WhatsAppError(
            "لا منتجات نشطة في مخزونك بعد — أضف منتجًا من المخزون "
            "أولًا وبعدها ابعته من هنا.")
    company = _company(conv.company_id)
    currency = company.base_currency if company else "SAR"
    rows = [{
        "id": f"product:{p.id}",
        "title": (p.name or "")[:24],
        "description": (f"{float(p.default_price or 0):.2f} "
                        f"{currency}"
                        + (f" · {p.description[:40]}"
                           if p.description else ""))[:72],
    } for p in products]
    payload = {
        "messaging_product": "whatsapp", "to": conv.wa_id,
        "type": "interactive",
        "interactive": {
            "type": "list",
            "body": {"text": "دي منتجاتنا — اختر منتجًا وهيوصلك "
                             "تفاصيله، وتقدر تطلب من هنا:"},
            "action": {"button": "عرض المنتجات",
                       "sections": [{"title": "المنتجات",
                                     "rows": rows}]},
        },
    }
    integration = _integration_for(conv)
    message = enqueue_send(
        conv, integration, payload, msg_type="interactive",
        body="كتالوج منتجات: " + "، ".join(p.name for p in products),
        actor_id=actor_id, source="manual",
        opener=opener or GRAPH_OPENER)
    audit(conv.company_id, "catalog_sent",
          integration_id=integration.id if integration else None,
          actor_id=actor_id,
          detail=f"conv#{conv.id} products="
                 f"{[p.id for p in products]}")
    db.session.commit()
    return message


def create_draft_order(conv, items, actor_id=None, source="staff",
                       note=None):
    """items: [(product_id, qty)] → draft order priced from
    inventory. Company-scoped; unknown/other-company product
    refuses the whole order."""
    from app.models import Product, WhatsAppCatalogOrder
    clean = []
    total = 0.0
    for product_id, qty in items or []:
        product = Product.query.filter_by(
            id=product_id, company_id=conv.company_id).first()
        if product is None:
            raise WhatsAppError(
                "منتج غير موجود في مخزون شركتك — راجع الاختيار.")
        try:
            qty = float(qty)
        except (TypeError, ValueError):
            qty = 0
        if qty <= 0:
            raise WhatsAppError(
                f"كمية «{product.name}» لازم تكون أكبر من صفر.")
        price = float(product.default_price or 0)
        clean.append({"product_id": product.id, "name": product.name,
                      "qty": qty, "unit_price": price,
                      "line_total": round(qty * price, 2)})
        total += qty * price
    if not clean:
        raise WhatsAppError("اختر منتجًا واحدًا على الأقل للطلب.")
    company = _company(conv.company_id)
    order = WhatsAppCatalogOrder(
        company_id=conv.company_id, conversation_id=conv.id,
        lead_id=conv.lead_id, customer_id=conv.customer_id,
        status="draft", items_json=json.dumps(clean,
                                              ensure_ascii=False),
        total=round(total, 2),
        currency=company.base_currency if company else "SAR",
        source=source, note=(note or "")[:500] or None,
        created_by_id=actor_id)
    db.session.add(order)
    db.session.flush()
    audit(conv.company_id, "catalog_order_draft", actor_id=actor_id,
          detail=f"conv#{conv.id} order#{order.id} total={total:.2f}")
    db.session.commit()
    return order


def handle_catalog_reply(conv, message):
    """Customer picked product:<id> from the catalog list → draft
    order (qty 1) + staff notification. Never a posted sale."""
    button_id = (message.button_id or "").strip()
    if not button_id.startswith("product:"):
        return None
    try:
        product_id = int(button_id.split(":", 1)[1])
    except ValueError:
        return None
    order = create_draft_order(conv, [(product_id, 1)],
                               source="customer_list",
                               note="اختاره العميل من قائمة الكتالوج")
    try:
        from app.services.opsflow_extras import notify
        if conv.assigned_to_id:
            notify(conv.assigned_to_id, company_id=conv.company_id,
                   kind="WHATSAPP_MESSAGE",
                   title=f"طلب واتساب جديد: {conv.display_name}",
                   body=f"طلب مسودة #{order.id} بإجمالي "
                        f"{order.total} {order.currency} — راجعه "
                        "وحوّله لفاتورة مسودة من المحادثة.",
                   link_url=f"/whatsapp/{conv.id}")
    except Exception:
        log.exception("whatsapp catalog order notify failed")
    return order


def convert_order_to_invoice(order, confirm=False, actor_id=None):
    """Draft order → DRAFT invoice (sales order draft) behind an
    explicit confirm guard. Needs a linked customer."""
    from datetime import date as _date
    from app.models import Invoice, InvoiceItem, InvoiceStatus
    from app.services.numbering import next_number
    if order.status != "draft":
        raise WhatsAppError(
            f"الطلب حالته «{order.status_label_ar}» — لا يمكن "
            "تحويله دلوقتي.")
    if not confirm:
        raise WhatsAppError(
            "أكّد التحويل صراحة: هيتجهّز فاتورة مسودة ببنود الطلب "
            "لمراجعتها قبل أي إرسال أو ترحيل.")
    customer_id = order.customer_id
    conv = order.conversation
    if not customer_id and conv is not None and conv.lead is not None:
        customer_id = conv.lead.converted_customer_id
    if not customer_id:
        raise WhatsAppError(
            "اربط المحادثة بعميل أولًا (من تنظيم المحادثة)، لأن "
            "الفاتورة تُصدر باسم العميل.")
    invoice = Invoice(
        company_id=order.company_id,
        number=next_number(order.company_id, "INVOICE"),
        customer_id=customer_id, issue_date=_date.today(),
        due_date=_date.today() + timedelta(days=14),
        currency=order.currency, status=InvoiceStatus.DRAFT,
        source="WHATSAPP", created_by_id=actor_id,
        notes=f"طلب واتساب مسودة #{order.id} — راجع البنود "
              "والأسعار والمخزون قبل الإرسال.",
        internal_notes=f"من محادثة واتساب #{order.conversation_id}")
    db.session.add(invoice)
    db.session.flush()
    for item in order.items():
        db.session.add(InvoiceItem(
            invoice_id=invoice.id, company_id=order.company_id,
            product_id=item.get("product_id"),
            description=(item.get("name") or "منتج")[:255],
            quantity=item.get("qty") or 1,
            unit_price=item.get("unit_price") or 0,
            line_total=item.get("line_total") or 0))
    order.status = "converted"
    order.invoice_id = invoice.id
    order.converted_by_id = actor_id
    order.converted_at = datetime.utcnow()
    audit(order.company_id, "catalog_order_converted",
          actor_id=actor_id,
          detail=f"order#{order.id} invoice#{invoice.id} draft")
    db.session.commit()
    return invoice


# ─── WhatsApp Flows ─────────────────────────────────────────────
def create_flow(company_id, name, kind="booking", definition=None,
                meta_flow_id=None, actor_id=None):
    """Keep a Flow definition in Marsoud. It stays DRAFT until the
    company publishes it in Meta and pastes the flow id — Marsoud
    never publishes to Meta silently (docs/whatsapp-flows.md)."""
    from app.models import WhatsAppFlow
    name = (name or "").strip()
    if not name:
        raise WhatsAppError("سمّي النموذج اسمًا واضحًا أولًا.")
    if kind not in ("booking", "order", "survey"):
        raise WhatsAppError("نوع نموذج غير معروف.")
    definition = definition or {}
    screens = definition.get("screens") or []
    if not screens:
        raise WhatsAppError(
            "النموذج يحتاج شاشة واحدة على الأقل بحقولها "
            "(مثال: الاسم، الموعد المطلوب).")
    flow = WhatsAppFlow(
        company_id=company_id, name=name[:150], kind=kind,
        meta_flow_id=(meta_flow_id or "").strip()[:80] or None,
        status="published" if meta_flow_id else "draft",
        definition_json=json.dumps(definition, ensure_ascii=False),
        created_by_id=actor_id)
    db.session.add(flow)
    db.session.flush()
    audit(company_id, "flow_created", actor_id=actor_id,
          detail=f"flow#{flow.id} kind={kind} "
                 f"status={flow.status}")
    db.session.commit()
    return flow


def send_flow(conv, flow, actor_id=None, opener=None):
    """Send a PUBLISHED flow inside the 24h window. A draft flow
    refuses with the explicit next step (publish in Meta)."""
    from app.services.whatsapp_inbox import enqueue_send, window_state
    if flow.company_id != conv.company_id:
        raise WhatsAppError("النموذج لا يخص شركتك.")
    if flow.status != "published" or not flow.meta_flow_id:
        raise WhatsAppError(
            "النموذج لسه مسودة عندنا — انشره في Meta الأول وحط "
            "رقم النموذج (Flow ID) هنا، وبعدها يتبعت من المحادثة. "
            "الخطوات في docs/whatsapp-flows.md.")
    state = window_state(conv)
    if not state["open"]:
        raise WhatsAppError(state["label_ar"] + " النموذج يُرسل "
                            "داخل مهلة الرد الحر فقط.")
    definition = flow.definition()
    screens = definition.get("screens") or [{}]
    payload = {
        "messaging_product": "whatsapp", "to": conv.wa_id,
        "type": "interactive",
        "interactive": {
            "type": "flow",
            "body": {"text": definition.get("body_text")
                    or f"املأ نموذج «{flow.name}» من هنا:"},
            "action": {
                "name": "flow",
                "parameters": {
                    "flow_message_version": "3",
                    "flow_token": f"marsoud:{conv.company_id}:"
                                  f"{flow.id}:{conv.id}",
                    "flow_id": flow.meta_flow_id,
                    "flow_cta": definition.get("cta_text")
                    or "ابدأ",
                    "flow_action": "navigate",
                    "flow_action_payload": {
                        "screen": screens[0].get("id") or "START"},
                },
            },
        },
    }
    integration = _integration_for(conv)
    message = enqueue_send(
        conv, integration, payload, msg_type="interactive",
        body=f"نموذج واتساب: {flow.name}", actor_id=actor_id,
        source="manual", opener=opener or GRAPH_OPENER)
    audit(conv.company_id, "flow_sent",
          integration_id=integration.id if integration else None,
          actor_id=actor_id,
          detail=f"conv#{conv.id} flow#{flow.id}")
    db.session.commit()
    return message


def handle_flow_response(conv, message, raw=None):
    """nfm_reply completion → record + act: order kind becomes a
    draft catalog order when it carries product_id; booking/survey
    become a lead activity + staff notification. Idempotent."""
    from app.models import WhatsAppFlow, WhatsAppFlowResponse
    data = {}
    inter = ((raw or {}).get("interactive") or {})
    nfm = inter.get("nfm_reply") or {}
    response_json = nfm.get("response_json")
    if response_json:
        try:
            data = json.loads(response_json) or {}
        except (ValueError, TypeError):
            data = {}
    if not data and (message.button_id or "").startswith("flow:"):
        try:
            data = json.loads(message.body or "{}") or {}
        except (ValueError, TypeError):
            data = {}
    if not data:
        return None
    existing = WhatsAppFlowResponse.query.filter_by(
        company_id=conv.company_id, message_id=message.id).first()
    if existing is not None:
        return existing
    flow = None
    token = str(data.get("flow_token") or "")
    parts = token.split(":")
    if len(parts) == 4 and parts[0] == "marsoud" and \
            parts[2].isdigit():
        flow = WhatsAppFlow.query.filter_by(
            id=int(parts[2]), company_id=conv.company_id).first()
    response = WhatsAppFlowResponse(
        company_id=conv.company_id,
        flow_id=flow.id if flow else None,
        conversation_id=conv.id, message_id=message.id,
        data_json=json.dumps(data, ensure_ascii=False))
    db.session.add(response)
    db.session.flush()
    if flow is not None and flow.kind == "order" and \
            str(data.get("product_id") or "").isdigit():
        try:
            order = create_draft_order(
                conv,
                [(int(data["product_id"]),
                  data.get("qty") or 1)],
                source="flow",
                note=f"من نموذج واتساب «{flow.name}»")
            response.order_id = order.id
        except WhatsAppError:
            log.exception("whatsapp flow order failed")
    if conv.lead_id:
        try:
            from app.models import LeadActivity, LeadActivityType
            actor = conv.assigned_to_id
            if actor:
                db.session.add(LeadActivity(
                    company_id=conv.company_id, lead_id=conv.lead_id,
                    type=LeadActivityType.WHATSAPP,
                    subject="نموذج واتساب مكتمل"
                            + (f" ({flow.name})" if flow else ""),
                    body=json.dumps(data, ensure_ascii=False)[:1000],
                    created_by_id=actor))
        except Exception:
            log.exception("whatsapp flow lead activity failed")
    audit(conv.company_id, "flow_response",
          detail=f"conv#{conv.id} flow#"
                 f"{flow.id if flow else '-'}")
    db.session.commit()
    return response


# ─── Unified identity ───────────────────────────────────────────
def _norm_username(raw):
    value = (raw or "").strip().lstrip("@").lower()
    return value or None


def _profile_for_link(company_id, kind, value):
    from app.models import WhatsAppIdentityLink
    if not value:
        return None
    link = WhatsAppIdentityLink.query.filter_by(
        company_id=company_id, kind=kind, value=value).first()
    if link is None:
        return None
    profile = link.profile
    seen = 0
    while profile is not None and profile.merged_into_id and \
            seen < 10:
        from app.models import WhatsAppIdentityProfile
        profile = db.session.get(WhatsAppIdentityProfile,
                                 profile.merged_into_id)
        seen += 1
    return profile


def _ensure_link(profile, kind, value):
    from app.models import WhatsAppIdentityLink
    if not value:
        return None
    link = WhatsAppIdentityLink.query.filter_by(
        company_id=profile.company_id, kind=kind,
        value=value).first()
    if link is None:
        link = WhatsAppIdentityLink(
            company_id=profile.company_id, profile_id=profile.id,
            kind=kind, value=value)
        db.session.add(link)
        db.session.flush()
    return link


def resolve_identity(company_id, wa_id=None, username=None,
                     external_system_id=None,
                     external_customer_id=None, lead_id=None,
                     customer_id=None, display_name=None,
                     create=True):
    """Resolve phone/username/external identifiers to ONE profile,
    merging profiles when two identifiers turn out to be the same
    person. This is the duplicate-lead prevention seam."""
    from app.models import WhatsAppIdentityProfile
    candidates = []
    for kind, value in (
            ("phone", (wa_id or "").strip() or None),
            ("username", _norm_username(username)),
            ("external",
             f"{external_system_id}:{external_customer_id}"
             if external_system_id and external_customer_id
             else None)):
        profile = _profile_for_link(company_id, kind, value)
        if profile is not None and profile not in candidates:
            candidates.append(profile)
    if not candidates:
        if not create:
            return None
        profile = WhatsAppIdentityProfile(
            company_id=company_id, display_name=display_name,
            lead_id=lead_id, customer_id=customer_id)
        db.session.add(profile)
        db.session.flush()
        candidates = [profile]
    profile = candidates[0]
    for other in candidates[1:]:
        _merge_profiles(profile, other)
    if display_name and not profile.display_name:
        profile.display_name = display_name
    if lead_id and not profile.lead_id:
        profile.lead_id = lead_id
    if customer_id and not profile.customer_id:
        profile.customer_id = customer_id
    _ensure_link(profile, "phone", (wa_id or "").strip() or None)
    _ensure_link(profile, "username", _norm_username(username))
    if external_system_id and external_customer_id:
        _ensure_link(profile, "external",
                     f"{external_system_id}:{external_customer_id}")
    db.session.commit()
    return profile


def _merge_profiles(target, source):
    from app.models import (WhatsAppConversation,
                            WhatsAppIdentityLink)
    if target.id == source.id:
        return target
    for link in WhatsAppIdentityLink.query.filter_by(
            profile_id=source.id).all():
        clash = WhatsAppIdentityLink.query.filter_by(
            company_id=target.company_id, kind=link.kind,
            value=link.value).first()
        if clash is not None and clash.id != link.id:
            db.session.delete(link)
        else:
            link.profile_id = target.id
    for conv in WhatsAppConversation.query.filter_by(
            identity_profile_id=source.id).all():
        conv.identity_profile_id = target.id
        if not conv.lead_id and target.lead_id:
            conv.lead_id = target.lead_id
        if not conv.customer_id and target.customer_id:
            conv.customer_id = target.customer_id
    if not target.lead_id and source.lead_id:
        target.lead_id = source.lead_id
    if not target.customer_id and source.customer_id:
        target.customer_id = source.customer_id
    if not target.display_name and source.display_name:
        target.display_name = source.display_name
    source.merged_into_id = target.id
    audit(target.company_id, "identity_merged",
          detail=f"profile#{source.id} into #{target.id}")
    db.session.flush()
    return target


def unify_conversation_identity(conv):
    """Attach a conversation to its unified profile using every
    identifier we know (phone, lead/customer username, external
    system id). Returns the profile; never breaks receiving."""
    username = None
    if conv.lead is not None:
        username = conv.lead.whatsapp_username
    if not username and conv.customer is not None:
        username = conv.customer.whatsapp_username
    profile = resolve_identity(
        conv.company_id, wa_id=conv.wa_id, username=username,
        external_system_id=conv.external_system_id,
        external_customer_id=conv.external_customer_id,
        lead_id=conv.lead_id, customer_id=conv.customer_id,
        display_name=conv.profile_name)
    conv.identity_profile_id = profile.id
    if not conv.lead_id and profile.lead_id:
        conv.lead_id = profile.lead_id
    if not conv.customer_id and profile.customer_id:
        conv.customer_id = profile.customer_id
    db.session.commit()
    return profile


def find_duplicate_lead(company_id, wa_id=None, username=None):
    """Existing lead for this person (by identity profile, phone
    suffix, or username) — check BEFORE creating a new lead."""
    from app.models import Lead
    profile = resolve_identity(company_id, wa_id=wa_id,
                               username=username, create=False)
    if profile is not None and profile.lead_id:
        lead = Lead.query.filter_by(
            id=profile.lead_id, company_id=company_id).first()
        if lead is not None:
            return lead
    username = _norm_username(username)
    if username:
        lead = (Lead.query.filter_by(company_id=company_id)
                .filter(db.func.lower(Lead.whatsapp_username)
                        == username).first())
        if lead is not None:
            return lead
    digits = "".join(ch for ch in (wa_id or "") if ch.isdigit())
    if len(digits) >= 9:
        for lead in Lead.query.filter_by(
                company_id=company_id).all():
            lead_digits = "".join(
                ch for ch in (lead.phone or "") if ch.isdigit())
            if lead_digits.endswith(digits[-9:]):
                return lead
    return None


def identity_profiles(company_id, limit=50):
    from app.models import (WhatsAppConversation,
                            WhatsAppIdentityLink,
                            WhatsAppIdentityProfile)
    rows = []
    for profile in (WhatsAppIdentityProfile.query.filter_by(
            company_id=company_id, merged_into_id=None)
            .order_by(WhatsAppIdentityProfile.id.desc())
            .limit(limit).all()):
        rows.append({
            "profile": profile,
            "links": WhatsAppIdentityLink.query.filter_by(
                profile_id=profile.id).all(),
            "conversations": WhatsAppConversation.query.filter_by(
                identity_profile_id=profile.id).count(),
        })
    return rows


# ─── Customer data export / deletion ────────────────────────────
def export_customer_data(conv, reason, actor_id=None):
    """Export everything WhatsApp holds about this customer as a
    dict (route turns it into a JSON download). Reason documented."""
    from app.models import (WhatsAppCsatSurvey, WhatsAppDataRequest,
                            WhatsAppIdentityLink, WhatsAppMessage,
                            WhatsAppOptLog)
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise WhatsAppError(
            "اكتب سبب التصدير باختصار (طلب العميل/مراجعة داخلية…).")
    messages = (WhatsAppMessage.query.filter_by(
        company_id=conv.company_id, conversation_id=conv.id)
        .order_by(WhatsAppMessage.id).all())
    links = []
    if conv.identity_profile_id:
        links = [{"kind": link.kind, "value": link.value}
                 for link in WhatsAppIdentityLink.query.filter_by(
                     profile_id=conv.identity_profile_id).all()]
    data = {
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "reason": reason,
        "conversation": {
            "id": conv.id, "wa_id": conv.wa_id,
            "profile_name": conv.profile_name,
            "display_name": conv.display_name,
            "status": conv.status, "department": conv.department,
            "tags": conv.tags, "source_label": conv.source_label,
            "lead_id": conv.lead_id,
            "customer_id": conv.customer_id,
            "external_customer_id": conv.external_customer_id,
            "opt_out_at": (conv.opt_out_at.isoformat()
                           if conv.opt_out_at else None),
            "created_at": conv.created_at.isoformat(),
        },
        "identity_links": links,
        "messages": [{
            "id": m.id, "direction": m.direction,
            "type": m.msg_type, "body": m.body,
            "template_name": m.template_name,
            "status": m.status, "source": m.source,
            "created_at": m.created_at.isoformat(),
        } for m in messages],
        "opt_log": [{
            "action": row.action, "source": row.source,
            "created_at": row.created_at.isoformat(),
        } for row in WhatsAppOptLog.query.filter_by(
            company_id=conv.company_id, wa_id=conv.wa_id).all()],
        "csat": [{
            "score": row.score, "status": row.status,
            "created_at": row.created_at.isoformat(),
        } for row in WhatsAppCsatSurvey.query.filter_by(
            company_id=conv.company_id,
            conversation_id=conv.id).all()],
    }
    request_row = WhatsAppDataRequest(
        company_id=conv.company_id, conversation_id=conv.id,
        wa_id_snapshot=conv.wa_id, kind="export", reason=reason[:500],
        status="done",
        summary_json=json.dumps(
            {"messages": len(messages)}, ensure_ascii=False),
        requested_by_id=actor_id, completed_at=datetime.utcnow())
    db.session.add(request_row)
    audit(conv.company_id, "customer_data_exported",
          actor_id=actor_id,
          detail=f"conv#{conv.id} messages={len(messages)} "
                 f"reason={reason[:150]}")
    db.session.commit()
    return data


def delete_customer_data(conv, confirm=False, reason=None,
                         actor_id=None):
    """Delete WhatsApp data for this customer behind a confirm
    guard + documented reason: messages/notes/CSAT/flow responses
    removed, conversation anonymised (wa_id hashed), identity
    links removed. The audit + data-request rows (no bodies) and
    the opt-out evidence stay, so we never message them again by
    accident and can prove the deletion happened."""
    from app.models import (WhatsAppCsatSurvey, WhatsAppDataRequest,
                            WhatsAppFlowResponse,
                            WhatsAppIdentityLink,
                            WhatsAppInternalNote, WhatsAppMessage)
    reason = (reason or "").strip()
    if not confirm:
        raise WhatsAppError(
            "أكّد الحذف صراحة: رسائل العميل في واتساب هتتمسح "
            "والمحادثة هتتجهّل، ولا يمكن التراجع.")
    if len(reason) < 5:
        raise WhatsAppError(
            "اكتب سبب الحذف باختصار (طلب العميل بتاريخ كذا…).")
    wa_snapshot = conv.wa_id
    counts = {}
    for model, label in (
            (WhatsAppMessage, "messages"),
            (WhatsAppInternalNote, "notes"),
            (WhatsAppCsatSurvey, "csat"),
            (WhatsAppFlowResponse, "flow_responses")):
        counts[label] = model.query.filter_by(
            company_id=conv.company_id,
            conversation_id=conv.id).delete(
                synchronize_session=False)
    if conv.identity_profile_id:
        counts["identity_links"] = WhatsAppIdentityLink.query \
            .filter_by(profile_id=conv.identity_profile_id).delete(
                synchronize_session=False)
    digest = hashlib.sha256(
        f"{conv.company_id}:{wa_snapshot}".encode()).hexdigest()
    conv.wa_id = f"deleted:{digest[:20]}"
    conv.profile_name = None
    conv.external_customer_id = None
    conv.referral_headline = None
    conv.referral_body = None
    conv.referral_url = None
    conv.unread_count = 0
    conv.status = "resolved"
    conv.closed_at = datetime.utcnow()
    request_row = WhatsAppDataRequest(
        company_id=conv.company_id, conversation_id=conv.id,
        wa_id_snapshot=None, kind="delete", reason=reason[:500],
        status="done",
        summary_json=json.dumps(counts, ensure_ascii=False),
        requested_by_id=actor_id, completed_at=datetime.utcnow())
    db.session.add(request_row)
    audit(conv.company_id, "customer_data_deleted",
          actor_id=actor_id,
          detail=f"conv#{conv.id} {counts} reason={reason[:150]}")
    db.session.commit()
    return counts


# ─── Superadmin completion ──────────────────────────────────────
def superadmin_reports_stats(days=30, now=None):
    """Cross-company completion view: volumes, failures, quality,
    limits, estimated cost, CSAT, broadcasts, kill switches.
    No message bodies, no secrets."""
    from app.models import (Company, WhatsAppBroadcast,
                            WhatsAppCsatSurvey,
                            WhatsAppIntegration, WhatsAppMessage)
    now = now or datetime.utcnow()
    since = now - timedelta(days=max(1, int(days or 30)))
    rows = []
    totals = {"inbound": 0, "outbound": 0, "failed": 0,
              "cost": 0.0, "csat_answered": 0, "broadcasts": 0}
    quality = {}
    for company in Company.query.order_by(Company.id).all():
        integrations = WhatsAppIntegration.query.filter_by(
            company_id=company.id).all()
        if not integrations and not WhatsAppMessage.query.filter_by(
                company_id=company.id).first():
            continue
        for integration in integrations:
            rating = (integration.quality_rating
                      or "UNKNOWN").upper()
            quality[rating] = quality.get(rating, 0) + 1
        report = company_report(company.id, days=days, now=now)
        csat_answered = WhatsAppCsatSurvey.query.filter(
            WhatsAppCsatSurvey.company_id == company.id,
            WhatsAppCsatSurvey.status == "answered",
            WhatsAppCsatSurvey.created_at >= since).count()
        broadcasts = WhatsAppBroadcast.query.filter_by(
            company_id=company.id).count()
        rows.append({
            "company": company, "integrations": integrations,
            "inbound": report["inbound"],
            "outbound": report["outbound"],
            "failed": report["failed"],
            "cost": report["cost"]["total"],
            "currency": report["currency"],
            "csat_answered": csat_answered,
            "csat_avg": report["csat"]["avg_score"],
            "broadcasts": broadcasts,
            "sla_breached": report["sla"]["breached"],
            "at_risk": len(report["sla"]["at_risk"]),
        })
        totals["inbound"] += report["inbound"]
        totals["outbound"] += report["outbound"]
        totals["failed"] += report["failed"]
        totals["cost"] = round(totals["cost"]
                               + report["cost"]["total"], 2)
        totals["csat_answered"] += csat_answered
        totals["broadcasts"] += broadcasts
    return {
        "days": days, "rows": rows, "totals": totals,
        "quality": quality,
        "broadcast_platform_disabled_companies":
            Company.query.filter_by(
                whatsapp_broadcast_superadmin_disabled=True).count(),
        "csat_enabled_companies": Company.query.filter_by(
            whatsapp_csat_enabled=True).count(),
    }


def export_superadmin_excel(stats):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "واتساب — كل الشركات"
    ws.sheet_view.rightToLeft = True
    ws["A1"] = (f"واتساب الأعمال — كل الشركات (آخر "
                f"{stats['days']} يوم، التكلفة تقديرية)")
    ws["A1"].font = Font(size=14, bold=True, color="0A2540")
    headers = ("الشركة", "أرقام", "جودة الأرقام", "وارد", "صادر",
               "فاشل", "تكلفة تقديرية", "تقييمات رضا",
               "متوسط الرضا", "حملات بث", "SLA فاتت", "في خطر")
    fill = PatternFill("solid", fgColor="0A2540")
    for col, title in enumerate(headers, 1):
        cell = ws.cell(row=3, column=col, value=title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        ws.column_dimensions[cell.column_letter].width = 16
    row = 3
    for entry in stats["rows"]:
        row += 1
        values = (
            f"{entry['company'].name} (#{entry['company'].id})",
            len(entry["integrations"]),
            "، ".join(i.quality_label_ar
                      for i in entry["integrations"]) or "—",
            entry["inbound"], entry["outbound"], entry["failed"],
            f"{entry['cost']} {entry['currency']}",
            entry["csat_answered"], entry["csat_avg"] or "—",
            entry["broadcasts"], entry["sla_breached"],
            entry["at_risk"])
        for col, value in enumerate(values, 1):
            ws.cell(row=row, column=col, value=value)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def process_reports_cron(opener=None, now=None):
    """Cron: SLA breach-risk warnings + gradual broadcast batches
    + CSAT expiry (7 days unanswered)."""
    from app.models import WhatsAppCsatSurvey
    now = now or datetime.utcnow()
    expired = WhatsAppCsatSurvey.query.filter(
        WhatsAppCsatSurvey.status == "sent",
        WhatsAppCsatSurvey.sent_at < now - timedelta(days=7)).update(
            {"status": "expired"}, synchronize_session=False)
    if expired:
        db.session.commit()
    return {"sla_risk": check_sla_risk(now=now),
            "broadcasts": process_running_broadcasts(
                opener=opener or GRAPH_OPENER, now=now),
            "csat_expired": expired}
