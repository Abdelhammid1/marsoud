"""MARSOUD-PROFILE-UX-01 — approved profile layout guards."""
import pathlib
root = pathlib.Path(__file__).resolve().parent.parent
screen = (root/"mobile/lib/features/my_account/my_account_screen.dart").read_text()
api = (root/"app/routes/api_v1_me.py").read_text()
checks = [
    ("title+switcher", "_AccountTitleRow" in screen and "swap_horiz" in screen),
    ("header contract/tenure", "منذ $tenure" in screen),
    ("quick actions", all(x in screen for x in ["'حضور'","'إجازة'","'سلفة'","'قسيمة راتب'"])),
    ("four tabs", "['بياناتي', 'الحضور', 'طلباتي', 'راتبي']" in screen),
    ("no horizontal tab scroll", "SingleChildScrollView(\n        scrollDirection: Axis.horizontal,\n        // Even RTL" not in screen),
    ("grouped data", "'التواصل'" in screen and "'الشغل والراتب'" in screen),
    ("codes behind details", "'تفاصيل إضافية'" in screen and "ExpansionTile" in screen),
    ("salary readable", "moneyAr(emp['basic_salary'], cur)" in screen),
    ("no raw salary format", "_money(emp['basic_salary'])" not in screen),
    ("api currency", 'employee_dto["currency"]' in api),
]
failed = [n for n, ok in checks if not ok]
for n, ok in checks:
    print(("PASS" if ok else "FAIL"), n)
raise SystemExit(1 if failed else 0)
