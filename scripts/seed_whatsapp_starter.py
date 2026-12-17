#!/usr/bin/env python3
"""MARSOUD-WHATSAPP-STARTER-01 (Abdelhamid 2026-12-17) — seed the
WhatsApp starter pack («الأساسيات الجاهزة») for ONE company.

Idempotent: re-running creates nothing twice and never overwrites
existing templates/replies/rules/knowledge. Sends NOTHING to any
customer and submits NOTHING to Meta — templates stay local drafts,
example automation rules stay disabled, knowledge stays disabled
until edited. Same code path as the «إضافة الأساسيات الجاهزة»
button in WhatsApp settings/templates.

Usage (on the server, from the repo root, after deploy + migration):
    .venv/bin/python scripts/seed_whatsapp_starter.py \
        --company-id 8 --dry-run
    .venv/bin/python scripts/seed_whatsapp_starter.py --company-id 8
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")


def main():
    parser = argparse.ArgumentParser(
        description="Seed WhatsApp starter pack for one company "
                    "(idempotent, no sending, no Meta submission).")
    parser.add_argument("--company-id", type=int, required=True,
                        help="company id to seed, e.g. 8")
    parser.add_argument("--dry-run", action="store_true",
                        help="print what would be created, "
                             "write nothing")
    args = parser.parse_args()

    from app import create_app, db
    app = create_app()
    with app.app_context():
        from app.models import Company, WhatsAppIntegration
        from app.services.whatsapp_foundation import WhatsAppError
        from app.services.whatsapp_starter import \
            install_starter_pack
        company = db.session.get(Company, args.company_id)
        if company is None:
            print(f"الشركة #{args.company_id} غير موجودة.")
            return 1
        integration = WhatsAppIntegration.default_for_company(
            company.id)
        print(f"الشركة: {company.name} (#{company.id})")
        print("الرقم الافتراضي: " + (
            integration.display_label if integration
            else "لا يوجد رقم مربوط بعد — القوالب ستُزرع كمسودات "
                 "محلية بلا رقم"))
        try:
            summary = install_starter_pack(
                company.id, integration=integration,
                dry_run=args.dry_run)
        except WhatsAppError as exc:
            print(f"توقف: {exc}")
            return 1
        verb = "سيُضاف" if args.dry_run else "أُضيف"
        print(f"{verb}: قوالب {len(summary['templates_created'])} "
              f"{summary['templates_created']}")
        print(f"موجود أصلًا وتُخطّي: قوالب "
              f"{len(summary['templates_skipped'])} "
              f"{summary['templates_skipped']}")
        print(f"{verb}: ردود جاهزة "
              f"{summary['quick_replies_created']} "
              f"(موجود {summary['quick_replies_skipped']})، "
              f"قواعد أمثلة معطلة {summary['rules_created']} "
              f"(موجود {summary['rules_skipped']})، "
              f"معرفة {summary['knowledge_created']} "
              f"(موجود {summary['knowledge_skipped']})، "
              f"وسوم {summary['tags_added']}")
        print("ترحيب/أقسام/خارج ساعات: "
              f"welcome={summary['welcome_filled']} "
              f"departments={summary['departments_filled']} "
              f"ooo={summary['ooo_filled']} "
              "(تُملأ فقط إن كانت فارغة، ولا تُفعَّل تلقائيًا)")
        print("لم يُرسل أي شيء لأي عميل، ولم يُقدَّم أي قالب "
              "لاعتماد Meta." if not args.dry_run else
              "Dry-run: لم يُكتب أي شيء.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
