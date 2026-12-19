#!/usr/bin/env python3
"""MARSOUD-MOBILE-TRIAL-20261219 audit — Abdelhamid's on-device
trial notes 2026-12-19 (static checks, same style as the other
mobile audits):

1. Invoice cards: no 20-25px overflow, amount shown once,
   customer name ellipsised, summary currency never wraps alone;
   same scale-down money tile in custody/my-account.
2. Bottom bar direction (covered in audit_mobile_bottom_bar).
3. Light splash (Flutter + native launch, incl. dark mode).
4. Login: logo centred, welcome line removed.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
M = ROOT / "mobile"

FAILURES = []
N = [0]


def check(name, ok):
    N[0] += 1
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        FAILURES.append(name)


inv = (M / "lib/features/invoices/invoices_screen.dart").read_text(
    encoding="utf-8")
check("invoice amount not duplicated in card",
      "'الإجمالي ${_money(inv['total'], currency)}'" not in inv
      and "تم دفع ${_money(paid, currency)}'" in inv)
check("invoice card bottom row flexible + scale-down amount",
      "Flexible(" in inv and "BoxFit.scaleDown" in inv)
check("customer name ellipsised",
      inv.count("TextOverflow.ellipsis") >= 3)
check("summary money one unbreakable line",
      "softWrap: false" in inv and "FittedBox(" in inv)

for rel in ("lib/features/custody/custody_screen.dart",
            "lib/features/my_account/my_account_screen.dart"):
    text = (M / rel).read_text(encoding="utf-8")
    check(f"{rel} money tile scale-down",
          "MARSOUD-MOBILE-TRIAL-20261219" in text
          and "BoxFit.scaleDown" in text)

splash = (M / "lib/features/splash/splash_screen.dart").read_text(
    encoding="utf-8")
check("splash light background, navy wordmark",
      "backgroundColor: const Color(0xFFF6FAF8)" in splash
      and "backgroundColor: const Color(0xFF0A2540)" not in splash)
night = (M / "android/app/src/main/res/values-night/styles.xml"
         ).read_text(encoding="utf-8")
check("native launch light even in dark mode",
      "Theme.Light" in night and "Theme.Black" not in night)
launch21 = (M / "android/app/src/main/res/drawable-v21"
            / "launch_background.xml").read_text(encoding="utf-8")
# MARSOUD-MOBILE-TRIAL2-20261219 — blank white launch replaced
# by the light splash ground with the green mark centred.
check("launch background light ground + centred mark",
      "@color/launch_background" in launch21
      and "@mipmap/ic_launcher_foreground" in launch21)

login = (M / "lib/features/auth/login_screen.dart").read_text(
    encoding="utf-8")
check("login logo centred",
      "alignment: Alignment.center," in login
      and "Alignment.centerRight" not in login)
check("login welcome line removed",
      "مرحباً بك مجدداً" not in login)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} ✓")
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
