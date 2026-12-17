#!/usr/bin/env python3
"""MARSOUD-CONTRACTS-UX-01 (Abdelhamid 2026-12-17) — enrich the
existing WhiteMoon contract tasks in production: full description
from the internal developer manual (goal/scope/rules/acceptance,
embedded in whitemoon_ticket_details.py) + planned start/deadline
from each sprint window, and multi-sprint payment links.

Idempotent: tasks matched by "[TICKET-ID]" title prefix inside the
contract project; re-running changes nothing twice. DONE tasks keep
their status/completion untouched (description/dates only). No
emails, no contract activation.

Usage (server, repo root):
    .venv/bin/python scripts/enrich_whitemoon_tasks.py --dry-run
    .venv/bin/python scripts/enrich_whitemoon_tasks.py
    .venv/bin/python scripts/enrich_whitemoon_tasks.py --contract-id 1
"""
import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")

from whitemoon_ticket_details import ticket_description, TICKET_DETAILS  # noqa: E402
from seed_whitemoon_contract import SPRINTS, PAYMENTS  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--company-id", type=int, default=8)
    ap.add_argument("--contract-id", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    tag = "[dry-run] " if args.dry_run else ""

    from app import create_app, db
    from app.models import Company, Contract, Task, TaskStatus
    from app.services import contracts as svc

    app = create_app()
    with app.app_context():
        company = db.session.get(Company, args.company_id)
        if company is None:
            print(f"❌ لا توجد شركة برقم {args.company_id}")
            return 1
        q = Contract.query.filter_by(company_id=args.company_id).filter(
            Contract.deleted_at.is_(None))
        if args.contract_id:
            q = q.filter_by(id=args.contract_id)
        hits = [c for c in q.all()
                if "وايت مون" in (c.title or "")
                or "بلاك" in (c.title or "")
                or (c.customer and "بلاك صن" in (c.customer.name or ""))]
        if len(hits) != 1:
            print(f"❌ وجدت {len(hits)} عقدًا مطابقًا؛ توقفت دون تعديل. "
                  "استخدم --contract-id.")
            for c in hits:
                print(f"   - عقد #{c.id}: «{c.title}» حالة {c.status.value}")
            return 1
        contract = hits[0]
        print(f"الشركة #{company.id} {company.name} — العقد #{contract.id} "
              f"«{contract.title}» حالة {contract.status.value} "
              f"بدء {contract.start_date}")

        spec_by_seq = {s["seq"]: s for s in SPRINTS}
        rest = company.rest_weekdays or {4, 5}
        cursor = svc.next_business_day(contract.start_date, rest)
        planned = {}
        for spec in SPRINTS:
            end = svc.sprint_end(cursor, spec["weeks"] * 5, rest)
            planned[spec["seq"]] = (cursor, end)
            cursor = svc.add_business_days(end, 1, rest)

        updated = unchanged = missing = 0
        for sprint in sorted(contract.sprints, key=lambda s: s.seq):
            spec = spec_by_seq.get(sprint.seq)
            if spec is None or not sprint.milestone_id:
                continue
            p_start, p_end = planned[sprint.seq]
            start = sprint.forecast_start or sprint.baseline_start or p_start
            end = sprint.forecast_end or sprint.baseline_end or p_end
            tasks = Task.query.filter_by(
                company_id=contract.company_id,
                milestone_id=sprint.milestone_id).filter(
                Task.archived_at.is_(None)).all()
            for task in tasks:
                m = re.match(r"\[([A-Z][A-Z0-9]*-\d+)\]", task.title or "")
                if not m or m.group(1) not in TICKET_DETAILS:
                    continue
                desc = ticket_description(
                    m.group(1), sprint_title=spec["title"],
                    sprint_goal=spec["goal"],
                    acceptance_items=spec["acceptance"])
                changed = False
                if task.description != desc:
                    task.description = desc
                    changed = True
                if task.status != TaskStatus.DONE:
                    if task.start_date != start:
                        task.start_date = start
                        changed = True
                    if task.deadline != end:
                        task.deadline = end
                        changed = True
                if changed:
                    updated += 1
                else:
                    unchanged += 1
            have = {re.match(r"\[([A-Z][A-Z0-9]*-\d+)\]", t.title or "")
                    .group(1) for t in tasks
                    if re.match(r"\[([A-Z][A-Z0-9]*-\d+)\]", t.title or "")}
            missing += len([t for t in spec["tasks"] if t[0] not in have])
            print(f"{tag}سبرنت {sprint.seq}: {len(tasks)} مهمة، "
                  f"نافذة {start} ← {end}")

        # Multi-sprint payment links (2+3, 6+7, 9+10+11).
        sprint_by_seq = {s.seq: s for s in contract.sprints}
        linked = 0
        for title, _amount, _trigger, seqs, _pct in PAYMENTS:
            if not seqs:
                continue
            payment = next((p for p in contract.payments
                            if p.title == title), None)
            if payment is None:
                print(f"⚠️ دفعة غير موجودة: {title}")
                continue
            before = [s.seq for s in svc.payment_sprints(payment)]
            if before != list(seqs):
                svc.link_payment_sprints(
                    contract, payment,
                    [sprint_by_seq[q].id for q in seqs
                     if q in sprint_by_seq])
                linked += 1
                print(f"{tag}ربط دفعة «{title}» بالسبرنتات {seqs}")

        print(f"\nالملخص: حُدّثت {updated} مهمة · بلا تغيير {unchanged} · "
              f"مفقودة {missing} · دفعات أُعيد ربطها {linked}")
        if args.dry_run:
            db.session.rollback()
            print("[dry-run] لم يُكتب شيء.")
        else:
            db.session.commit()
            print("✅ تم الإغناء.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
