"""MARSOUD-PLAY-REVIEW-01 — guard the Google Play review seed.

Static checks only (no DB): the password must come from the
environment, the role must never gain dangerous permissions, and the
demo company must keep external channels off.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
src = (ROOT / "scripts" / "seed_play_review.py").read_text(encoding="utf-8")

failures = []

if "MARSOUD_PLAY_REVIEW_PASSWORD" not in src:
    failures.append("password must come from the environment")
if re.search(r"set_password\(\s*[\"']", src):
    failures.append("hardcoded password literal")

perms_block = re.search(r"PERMISSIONS = \[(.*?)\]", src, re.S).group(1)
granted = set(re.findall(r'"([a-z_]+\.[a-z_]+)"', perms_block))
dangerous = {
    "users.manage", "users.view", "company.edit", "company.create",
    "companies.manage", "invoices.send", "invoices.refund",
    "whatsapp.manage", "whatsapp.reply", "agent.use", "agent.write",
    "agent_api.manage", "api_tokens.manage", "backup.download",
    "reports.export", "leads.delete", "tasks.delete",
    "vendor_bills.delete", "ops.adjustments",
}
leaked = granted & dangerous
if leaked:
    failures.append(f"dangerous permissions granted: {sorted(leaked)}")

for needle in ("agent_api_enabled = False",
               "contract_email_test_mode = True",
               "whatsapp_automation_enabled = False",
               "whatsapp_broadcast_enabled = False",
               "example.invalid",
               "play-review@marsoud.com",
               "play-review-demo"):
    if needle not in src:
        failures.append(f"missing safeguard/marker: {needle}")

if failures:
    print("FAIL audit_play_review_account")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print(f"PASS audit_play_review_account ({len(granted)} permissions, "
      "no dangerous grants, password from env)")
