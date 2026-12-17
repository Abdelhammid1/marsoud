"""MARSOUD-WHATSAPP-STARTER-01 (Abdelhamid 2026-12-17) — WhatsApp
starter pack («الأساسيات الجاهزة») for any company.

One button seeds, idempotently and WITHOUT sending anything or
submitting anything to Meta:
- 8 Arabic draft templates (local DRAFT only; the company reviews
  each one and submits it for Meta approval when ready),
- canned quick replies, example automation rules (DISABLED),
- welcome menu text + department routing + out-of-hours text
  (filled only when empty, never switched on automatically),
- starter knowledge-base Q&A (disabled until the company edits
  and enables each entry), and suggested conversation tags.

Re-running creates nothing twice and never overwrites a template
the company already has (approved/pending/edited), a quick reply,
a rule or a knowledge entry with the same name/title. A platform
kill switch (companies.whatsapp_starter_superadmin_disabled) can
stop seeding per company; already-seeded content stays.
"""
import json
from datetime import datetime

from app import db
from app.services.whatsapp_foundation import WhatsAppError, audit
from app.services.whatsapp_inbox import build_components, \
    extract_variables

SOURCE = "starter"

# Each template: human title + «متى تستخدمه» + variables with a
# label and an example value the employee sees before sending.
STARTER_TEMPLATES = [
    {"name": "marsoud_welcome", "title_ar": "ترحيب بعميل جديد",
     "category": "UTILITY",
     "usage_ar": "أول رسالة لعميل جديد أو لبدء محادثة بعد انتهاء "
                 "مهلة الـ24 ساعة.",
     "body": "أهلًا {{1}} 👋 شكرًا لتواصلك مع {{2}}. "
             "إزاي نقدر نساعدك النهارده؟",
     "variables": [("اسم العميل", "أحمد"),
                   ("اسم شركتك", "شركة النور")],
     "buttons": ["عندي استفسار", "متابعة طلب", "التحدث لموظف"]},
    {"name": "marsoud_lead_followup", "title_ar": "متابعة عميل محتمل",
     "category": "MARKETING",
     "usage_ar": "متابعة عميل محتمل سأل عن خدمة ولم يكمل — رسالة "
                 "تسويقية، لا ترسلها إلا لمن وافق على استقبال "
                 "رسائلك.",
     "body": "أهلًا {{1}}، بنتابع معاك بخصوص {{2}}. "
             "هل تحب نكمل من حيث توقفنا؟",
     "variables": [("اسم العميل", "سارة"),
                   ("الخدمة التي سأل عنها", "باقة الاشتراك الشهري")],
     "buttons": ["نعم، أكمل", "عندي سؤال", "لا، شكرًا"]},
    {"name": "marsoud_invoice_reminder",
     "title_ar": "تذكير بفاتورة",
     "category": "UTILITY",
     "usage_ar": "تذكير ودي بفاتورة قرب استحقاقها أو تأخر سدادها.",
     "body": "أهلًا {{1}}، تذكير ودي: فاتورتك رقم {{2}} بمبلغ "
             "{{3}} تستحق بتاريخ {{4}}. شكرًا لتعاملك معنا.",
     "variables": [("اسم العميل", "محمد"),
                   ("رقم الفاتورة", "INV-1024"),
                   ("المبلغ", "1,150 ريال"),
                   ("تاريخ الاستحقاق", "25 ديسمبر")],
     "buttons": ["أرسل نسخة PDF", "دفعت بالفعل", "عندي سؤال"]},
    {"name": "marsoud_payment_confirmed",
     "title_ar": "تأكيد استلام دفع",
     "category": "UTILITY",
     "usage_ar": "بعد تسجيل دفعة من العميل، لتأكيد أن المبلغ وصل.",
     "body": "أهلًا {{1}} ✅ استلمنا دفعتك بمبلغ {{2}} عن فاتورة "
             "رقم {{3}}. شكرًا لك، ولو احتجت أي شيء إحنا موجودين.",
     "variables": [("اسم العميل", "محمد"),
                   ("المبلغ المستلم", "1,150 ريال"),
                   ("رقم الفاتورة", "INV-1024")],
     "buttons": ["تمام، شكرًا", "عندي سؤال"]},
    {"name": "marsoud_renewal_reminder",
     "title_ar": "تذكير بتجديد اشتراك",
     "category": "UTILITY",
     "usage_ar": "قبل انتهاء اشتراك العميل بأيام، حتى يجدد دون "
                 "انقطاع في الخدمة.",
     "body": "أهلًا {{1}}، اشتراكك في {{2}} ينتهي بتاريخ {{3}}. "
             "جدّد الآن حتى تستمر خدمتك دون انقطاع.",
     "variables": [("اسم العميل", "نورة"),
                   ("اسم الاشتراك أو الباقة", "الباقة الأساسية"),
                   ("تاريخ الانتهاء", "31 ديسمبر")],
     "buttons": ["أريد التجديد", "عندي سؤال", "لا أريد التجديد"]},
    {"name": "marsoud_appointment", "title_ar": "تذكير بموعد",
     "category": "UTILITY",
     "usage_ar": "تذكير العميل بموعد أو اجتماع قادم، مع زر لتأكيد "
                 "الحضور أو طلب التأجيل.",
     "body": "أهلًا {{1}}، تذكير بموعدك {{2}}. "
             "نتطلع لرؤيتك في الموعد.",
     "variables": [("اسم العميل", "خالد"),
                   ("تاريخ ووقت الموعد", "الأحد 10 صباحًا")],
     "buttons": ["تأكيد الحضور", "طلب تأجيل"]},
    {"name": "marsoud_satisfaction", "title_ar": "سؤال عن رضا العميل",
     "category": "UTILITY",
     "usage_ar": "بعد إتمام خدمة أو إغلاق طلب، لمعرفة رأي العميل "
                 "في التجربة.",
     "body": "شكرًا {{1}} لتعاملك معنا 🌟 كيف كانت تجربتك معنا "
             "النهارده؟ رأيك يساعدنا نتحسن.",
     "variables": [("اسم العميل", "ريم")],
     "buttons": ["تجربة ممتازة", "تجربة جيدة", "عندي ملاحظة"]},
    {"name": "marsoud_out_of_hours",
     "title_ar": "خارج ساعات العمل",
     "category": "UTILITY",
     "usage_ar": "لإخبار العميل أنكم خارج ساعات العمل ومتى "
                 "ستردون عليه.",
     "body": "أهلًا {{1}} 🌙 شكرًا لرسالتك. إحنا خارج ساعات "
             "العمل حاليًا، وسنرد عليك {{2}} بإذن الله.",
     "variables": [("اسم العميل", "عمر"),
                   ("متى ستردون", "صباح الأحد من 9")],
     "buttons": ["تمام، في الانتظار", "أمر عاجل"]},
]

STARTER_QUICK_REPLIES = [
    ("ترحيب سريع",
     "أهلًا بيك 👋 شكرًا لتواصلك معنا، إزاي أقدر أساعدك النهارده؟"),
    ("طلب تفاصيل أكثر",
     "حتى أخدمك صح، ممكن تبعتلي تفاصيل أكثر عن طلبك؟"),
    ("سأتحقق وأرد عليك",
     "تمام، هتحقق من الموضوع وأرجعلك بالرد في أقرب وقت 🙏"),
    ("الأسعار والباقات",
     "دي أسعارنا وباقاتنا الحالية: [عدّل هنا وحط أسعارك] — "
     "تحب أشرحلك أي باقة بالتفصيل؟"),
    ("ساعات العمل",
     "ساعات عملنا: [عدّل هنا وحط أيام وساعات عملك]. "
     "في غيرها سيب رسالتك وهنرد أول ما نبدأ."),
    ("طلب رقم الطلب أو الفاتورة",
     "ممكن تبعتلي رقم الطلب أو الفاتورة حتى أتابعها لك فورًا؟"),
    ("اعتذار عن التأخير",
     "آسفين على التأخير في الرد 🙏 رسالتك مهمة عندنا، "
     "وهنكمل معاك دلوقتي."),
    ("شكرًا وإنهاء المحادثة",
     "شكرًا لتواصلك معنا 🌟 لو احتجت أي شيء تاني إحنا موجودين "
     "في أي وقت."),
]

# Example rules, always seeded DISABLED: the company reviews the
# template, gets it approved by Meta, then switches the rule on.
STARTER_RULES = [
    {"name": "مثال: ترحيب بعميل محتمل جديد",
     "event_type": "lead_created", "template": "marsoud_welcome",
     "delay_minutes": 0, "condition": {}},
    {"name": "مثال: تذكير قبل استحقاق الفاتورة بـ3 أيام",
     "event_type": "invoice_due",
     "template": "marsoud_invoice_reminder",
     "delay_minutes": 0, "condition": {"days_before": 3}},
    {"name": "مثال: تذكير بفاتورة تأخر سدادها",
     "event_type": "invoice_overdue",
     "template": "marsoud_invoice_reminder",
     "delay_minutes": 0, "condition": {}},
    {"name": "مثال: تأكيد استلام الدفع",
     "event_type": "payment_received",
     "template": "marsoud_payment_confirmed",
     "delay_minutes": 0, "condition": {}},
    {"name": "مثال: تذكير بتجديد الاشتراك قبل 7 أيام",
     "event_type": "subscription_renewal",
     "template": "marsoud_renewal_reminder",
     "delay_minutes": 0, "condition": {"days_before": 7}},
    {"name": "مثال: تذكير بالموعد قبل يوم",
     "event_type": "appointment_reminder",
     "template": "marsoud_appointment",
     "delay_minutes": 0, "condition": {"hours_before": 24}},
]

# Starter knowledge Q&A, seeded disabled: placeholder answers must
# be replaced with the company's real answers before enabling, so
# the smart reply never quotes a placeholder to a customer.
STARTER_KNOWLEDGE = [
    ("ما خدماتنا؟",
     "سؤال العميل: إيه الخدمات اللي بتقدموها؟\n"
     "الرد: [عدّل هنا واكتب خدمات شركتك باختصار]"),
    ("ما الأسعار؟",
     "سؤال العميل: بكام الخدمة؟\n"
     "الرد: [عدّل هنا وحط أسعارك المعلنة، أو اكتب أن السعر "
     "يُحدد بعد معرفة التفاصيل وحوّل لموظف]"),
    ("ساعات العمل",
     "سؤال العميل: شغالين إمتى؟\n"
     "الرد: [عدّل هنا وحط أيام وساعات عملك]"),
    ("كيف أطلب أو أشترك؟",
     "سؤال العميل: إزاي أطلب أو أشترك؟\n"
     "الرد: [عدّل هنا واشرح خطوات الطلب عندك ببساطة]"),
    ("طرق الدفع",
     "سؤال العميل: أدفع إزاي؟\n"
     "الرد: [عدّل هنا وحط طرق الدفع التي تقبلها شركتك]"),
    ("التحدث لموظف",
     "سؤال العميل: عايز أكلم موظف.\n"
     "الرد: أكيد، هحوّلك لزميل من الفريق يرد عليك هنا مباشرة."),
]

STARTER_TAGS = ["عميل جديد", "مهتم بالسعر", "متابعة", "شكوى",
                "فاتورة", "موعد", "VIP", "بانتظار الرد"]

STARTER_WELCOME_TEXT = ("أهلًا بيك 👋 شكرًا لتواصلك معنا. "
                        "اختر القسم اللي يقدر يساعدك:")
STARTER_DEPARTMENTS = ["المبيعات", "الدعم الفني", "الحسابات"]
STARTER_OOO_TEXT = ("شكرًا لرسالتك 🌙 إحنا خارج ساعات العمل "
                    "دلوقتي، وهنرد عليك أول ما نبدأ بإذن الله.")

PACK_SUMMARY_AR = (
    "8 قوالب عربية كمسودات محلية (ترحيب، متابعة عميل محتمل، "
    "تذكير فاتورة، تأكيد دفع، تجديد اشتراك، موعد، رضا عميل، "
    "خارج ساعات العمل)، ردود جاهزة، قواعد أتمتة أمثلة معطلة، "
    "قائمة ترحيب وتوجيه أقسام، أسئلة قاعدة معرفة قابلة للتعديل، "
    "ووسوم أساسية. لن يُرسل أي شيء لأي عميل، ولن يُقدَّم أي "
    "قالب لاعتماد Meta — كل قالب يبقى مسودة عندك حتى تراجعه "
    "وتقدّمه بنفسك.")


def _empty_summary(dry_run):
    return {"dry_run": bool(dry_run),
            "templates_created": [], "templates_skipped": [],
            "quick_replies_created": 0, "quick_replies_skipped": 0,
            "rules_created": 0, "rules_skipped": 0,
            "knowledge_created": 0, "knowledge_skipped": 0,
            "tags_added": [], "welcome_filled": False,
            "departments_filled": False, "ooo_filled": False}


def install_starter_pack(company_id, integration=None, actor_id=None,
                         dry_run=False):
    """Seed the starter pack for ONE company. Idempotent, sends
    nothing, submits nothing to Meta. dry_run only reports."""
    from app.models import (Company, WhatsAppAiKnowledge,
                            WhatsAppAutomationRule,
                            WhatsAppQuickReply, WhatsAppTemplate)
    company = db.session.get(Company, company_id)
    if company is None:
        raise WhatsAppError("الشركة غير موجودة.")
    if getattr(company, "whatsapp_starter_superadmin_disabled",
               False):
        raise WhatsAppError(
            "حزمة الأساسيات موقوفة لشركتك من إدارة المنصة حاليًا.")
    if integration is not None and \
            integration.company_id != company_id:
        raise WhatsAppError("الرقم المختار لا يخص هذه الشركة.")
    summary = _empty_summary(dry_run)
    templates_by_name = {}

    for spec in STARTER_TEMPLATES:
        existing = WhatsAppTemplate.query.filter_by(
            company_id=company_id, name=spec["name"],
            language="ar").first()
        if existing is not None:
            summary["templates_skipped"].append(spec["name"])
            templates_by_name[spec["name"]] = existing
            if not dry_run:
                # Backfill human labels only; never touch body,
                # status or anything the company/Meta already set.
                if not existing.title_ar:
                    existing.title_ar = spec["title_ar"]
                if not existing.usage_ar:
                    existing.usage_ar = spec["usage_ar"]
            continue
        summary["templates_created"].append(spec["name"])
        if dry_run:
            continue
        variables = extract_variables(spec["body"])
        examples = []
        for var, (label, example) in zip(variables,
                                         spec["variables"]):
            var["label_ar"] = label
            var["example_ar"] = example
            examples.append(example)
        buttons = [{"type": "quick_reply", "text": text}
                   for text in spec["buttons"]]
        template = WhatsAppTemplate(
            company_id=company_id,
            integration_id=integration.id if integration else None,
            name=spec["name"], language="ar",
            category=spec["category"], status="DRAFT",
            title_ar=spec["title_ar"], usage_ar=spec["usage_ar"],
            components_json=json.dumps(
                build_components(spec["body"], buttons=buttons,
                                 examples=examples),
                ensure_ascii=False),
            variables_json=json.dumps(variables,
                                      ensure_ascii=False),
            source=SOURCE, created_by_id=actor_id)
        db.session.add(template)
        db.session.flush()
        templates_by_name[spec["name"]] = template

    for title, body in STARTER_QUICK_REPLIES:
        exists = WhatsAppQuickReply.query.filter_by(
            company_id=company_id, title=title).first()
        if exists is not None:
            summary["quick_replies_skipped"] += 1
            continue
        summary["quick_replies_created"] += 1
        if not dry_run:
            db.session.add(WhatsAppQuickReply(
                company_id=company_id, title=title, body=body,
                source=SOURCE, created_by_id=actor_id))

    for spec in STARTER_RULES:
        exists = WhatsAppAutomationRule.query.filter_by(
            company_id=company_id, name=spec["name"]).first()
        template = templates_by_name.get(spec["template"])
        if exists is not None or (template is None and not dry_run):
            summary["rules_skipped"] += 1
            continue
        summary["rules_created"] += 1
        if not dry_run:
            db.session.add(WhatsAppAutomationRule(
                company_id=company_id, name=spec["name"],
                event_type=spec["event_type"],
                template_id=template.id,
                integration_id=integration.id if integration
                else None,
                delay_minutes=spec["delay_minutes"],
                condition_json=json.dumps(spec["condition"]),
                is_enabled=False, source=SOURCE,
                created_by_id=actor_id))

    for title, body in STARTER_KNOWLEDGE:
        exists = WhatsAppAiKnowledge.query.filter_by(
            company_id=company_id, title=title).first()
        if exists is not None:
            summary["knowledge_skipped"] += 1
            continue
        summary["knowledge_created"] += 1
        if not dry_run:
            db.session.add(WhatsAppAiKnowledge(
                company_id=company_id, title=title, body=body,
                is_enabled=False, source=SOURCE,
                created_by_id=actor_id))

    current_tags = company.whatsapp_suggested_tags()
    summary["tags_added"] = [t for t in STARTER_TAGS
                             if t not in current_tags]
    if not dry_run and summary["tags_added"]:
        company.whatsapp_suggested_tags_json = json.dumps(
            (current_tags + summary["tags_added"])[:30],
            ensure_ascii=False)

    if integration is not None:
        # Fill welcome/routing/OOO only when empty and NEVER switch
        # them on: enabling stays the company's own decision.
        if not (integration.welcome_text or "").strip():
            summary["welcome_filled"] = True
            if not dry_run:
                integration.welcome_text = STARTER_WELCOME_TEXT
        departments = []
        try:
            departments = json.loads(
                integration.departments_json or "[]") or []
        except (ValueError, TypeError):
            departments = []
        if not departments:
            summary["departments_filled"] = True
            if not dry_run:
                integration.departments_json = json.dumps(
                    [{"id": title, "title": title}
                     for title in STARTER_DEPARTMENTS],
                    ensure_ascii=False)
        if not (integration.ooo_text or "").strip():
            summary["ooo_filled"] = True
            if not dry_run:
                integration.ooo_text = STARTER_OOO_TEXT

    if dry_run:
        db.session.rollback()
        return summary
    if company.whatsapp_starter_seeded_at is None:
        company.whatsapp_starter_seeded_at = datetime.utcnow()
    audit(company_id, "starter_pack_install",
          integration_id=integration.id if integration else None,
          actor_id=actor_id,
          detail="templates+%d quick+%d rules+%d knowledge+%d "
                 "tags+%d" % (
                     len(summary["templates_created"]),
                     summary["quick_replies_created"],
                     summary["rules_created"],
                     summary["knowledge_created"],
                     len(summary["tags_added"])))
    db.session.commit()
    return summary


def starter_status(company_id):
    """What of the pack this company already has (for the UI)."""
    from app.models import (Company, WhatsAppAiKnowledge,
                            WhatsAppAutomationRule,
                            WhatsAppQuickReply, WhatsAppTemplate)
    company = db.session.get(Company, company_id)
    templates = WhatsAppTemplate.query.filter_by(
        company_id=company_id, source=SOURCE).count()
    return {
        "seeded": bool(company is not None and
                       company.whatsapp_starter_seeded_at),
        "seeded_at": (company.whatsapp_starter_seeded_at
                      if company else None),
        "disabled": bool(company is not None and getattr(
            company, "whatsapp_starter_superadmin_disabled", False)),
        "templates": templates,
        "templates_total": len(STARTER_TEMPLATES),
        "quick_replies": WhatsAppQuickReply.query.filter_by(
            company_id=company_id, source=SOURCE).count(),
        "rules": WhatsAppAutomationRule.query.filter_by(
            company_id=company_id, source=SOURCE).count(),
        "rules_enabled": WhatsAppAutomationRule.query.filter_by(
            company_id=company_id, source=SOURCE,
            is_enabled=True).count(),
        "knowledge": WhatsAppAiKnowledge.query.filter_by(
            company_id=company_id, source=SOURCE).count(),
        "tags": company.whatsapp_suggested_tags() if company
        else [],
    }


def superadmin_starter_stats():
    """Cross-company starter-pack view (counts only, no bodies)."""
    from app.models import (Company, WhatsAppAiKnowledge,
                            WhatsAppAutomationRule,
                            WhatsAppQuickReply, WhatsAppTemplate)
    rows = []
    for company in Company.query.order_by(Company.id).all():
        seeded = company.whatsapp_starter_seeded_at is not None
        templates = WhatsAppTemplate.query.filter_by(
            company_id=company.id, source=SOURCE).count()
        if not seeded and not templates:
            continue
        rows.append({
            "company_id": company.id,
            "company_name": company.name,
            "seeded_at": company.whatsapp_starter_seeded_at,
            "disabled": bool(getattr(
                company, "whatsapp_starter_superadmin_disabled",
                False)),
            "templates": templates,
            "quick_replies": WhatsAppQuickReply.query.filter_by(
                company_id=company.id, source=SOURCE).count(),
            "rules": WhatsAppAutomationRule.query.filter_by(
                company_id=company.id, source=SOURCE).count(),
            "knowledge": WhatsAppAiKnowledge.query.filter_by(
                company_id=company.id, source=SOURCE).count(),
            "tags": len(company.whatsapp_suggested_tags()),
        })
    return {"companies_seeded": len(rows), "rows": rows}
