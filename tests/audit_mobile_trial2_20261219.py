#!/usr/bin/env python3
"""MARSOUD-MOBILE-TRIAL2-20261219 audit — Abdelhamid's second
on-device trial round (static checks, same style as the other
mobile audits; item 2, the company logo, was cancelled by him
and is deliberately untouched):

1. Invoice summary card: amounts no longer stuck together —
   gaps + dividers between the three columns, stacked
   label/amount rows on narrow cards / enlarged text.
3. Short Arabic currency labels on amounts app-wide
   (ج.م / ر.س / د.إ / دولار / يورو); full names kept where
   clarity matters (currency choice, amount-field labels).
4. Splash: green mark clearly visible on the light ground
   (white plate, not emerald-on-emerald), native Android/iOS
   launch screens carry the same identity.
5. Login: centred card, capped width, scrollable, no welcome
   line, fits any phone.
"""
import struct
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


def read(rel):
    return (M / rel).read_text(encoding="utf-8")


# ── 3. Currency abbreviations ──────────────────────────────────
fmt = read("lib/utils/format.dart")
for code, short in (("EGP", "ج.م"), ("SAR", "ر.س"), ("AED", "د.إ"),
                    ("USD", "دولار"), ("EUR", "يورو")):
    check(f"short label {code} = {short}",
          f"'{code}': '{short}'" in fmt)
for code, full in (("EGP", "جنيه مصري"), ("SAR", "ريال سعودي"),
                   ("AED", "درهم إماراتي"), ("USD", "دولار أمريكي"),
                   ("EUR", "يورو")):
    check(f"full name kept {code} = {full}",
          f"'{code}': '{full}'" in fmt)
check("moneyAr uses the short label",
      "final cur = currencyShortLabelAr(currencyCode);" in fmt)
check("moneyAr no longer prints the full name",
      "final cur = currencyNameAr(currencyCode);" not in fmt)

live = {p: p.read_text(encoding="utf-8")
        for p in (M / "lib").rglob("*.dart")
        if "features_new" not in str(p)}
full_name_users = sorted(
    str(p.relative_to(M)) for p, t in live.items()
    if "currencyNameAr(" in t and "utils/format.dart" not in str(p))
check("full name only for choice/field labels (invoice form, "
      "payment + custody amount fields)",
      full_name_users == [
          "lib/features/custody/custody_screen.dart",
          "lib/features/invoices/invoice_new_screen.dart",
          "lib/features/invoices/invoices_screen.dart"],
      )
new_invoice = read("lib/features/invoices/invoice_new_screen.dart")
check("currency selector still shows the full name",
      "currencyNameAr(c['code'])" in new_invoice)
hardcoded = [str(p.relative_to(M)) for p, t in live.items()
             if "utils/format.dart" not in str(p)
             and any(w in t for w in
                     ("جنيه مصري", "ريال سعودي", "درهم إماراتي",
                      "دولار أمريكي"))]
check("no hard-coded full currency names outside format.dart",
      hardcoded == [])

# ── 1. Invoice summary card spacing ────────────────────────────
inv = read("lib/features/invoices/invoices_screen.dart")
check("summary columns separated by gaps + dividers",
      inv.count("const SizedBox(width: 10)") >= 4
      and "VerticalDivider(" in inv)
check("summary stacks on narrow card / enlarged text",
      "constraints.maxWidth < 285" in inv
      and "textScale > 1.35" in inv
      and "stackedRow('مستحق التحصيل'" in inv)
check("summary amount one unbreakable scale-down line",
      "softWrap: false" in inv and "BoxFit.scaleDown" in inv)
check("company header logo untouched (cancelled item 2)",
      "MARSOUD-MOBILE-TRIAL2" not in read(
          "lib/features/home/home_shell.dart"))

# ── 4. Splash + native launch ──────────────────────────────────
splash = read("lib/features/splash/splash_screen.dart")
check("splash light ground kept",
      "backgroundColor: const Color(0xFFF6FAF8)" in splash)
check("splash plate white, not emerald-on-emerald",
      "color: Colors.white," in splash
      and "color: const Color(0xFF059669)" not in splash)
check("splash scrolls instead of overflowing (small/large text)",
      "SingleChildScrollView(" in splash
      and "minHeight: constraints.maxHeight" in splash)
for rel in ("android/app/src/main/res/drawable/launch_background.xml",
            "android/app/src/main/res/drawable-v21/launch_background.xml"):
    launch = read(rel)
    check(f"{rel} light ground + centred mark",
          "@color/launch_background" in launch
          and "@mipmap/ic_launcher_foreground" in launch)
colors = read("android/app/src/main/res/values/colors.xml")
check("launch ground colour matches Flutter splash",
      '<color name="launch_background">#F6FAF8</color>' in colors)
night = read("android/app/src/main/res/values-night/styles.xml")
check("native launch light even in dark mode",
      "Theme.Light" in night and "Theme.Black" not in night)


def png_size(path):
    data = path.read_bytes()[:24]
    return struct.unpack(">II", data[16:24])


launch_dir = M / "ios/Runner/Assets.xcassets/LaunchImage.imageset"
for name, size in (("LaunchImage.png", 168),
                   ("LaunchImage@2x.png", 336),
                   ("LaunchImage@3x.png", 504)):
    check(f"iOS {name} is the real {size}px mark, not 1x1",
          png_size(launch_dir / name) == (size, size))
storyboard = read("ios/Runner/Base.lproj/LaunchScreen.storyboard")
check("iOS launch ground matches Flutter splash",
      'red="0.9647058823529412"' in storyboard)

# ── 5. Login ───────────────────────────────────────────────────
login = read("lib/features/auth/login_screen.dart")
check("login welcome line absent",
      "مرحبًا بك مجددًا" not in login and "مرحباً بك مجدداً" not in login)
check("login card centred + width-capped + scrollable",
      "child: Center(" in login
      and "maxWidth: 430" in login
      and "SingleChildScrollView(" in login
      and "minHeight: constraints.maxHeight" in login)
check("login logo centred on a light plate",
      "alignment: Alignment.center," in login
      and "BrandColors.emerald50" in login)
check("login behaviour kept (autofill, submit, forgot sheet)",
      "AutofillGroup" in login
      and "AutofillHints.email" in login
      and "AutofillHints.password" in login
      and "_openForgotPasswordSheet" in login
      and "terms_acceptance_required" in login)

# ── Flutter tests cover the same ground ────────────────────────
fmt_test = read("test/format_test.dart")
check("flutter test: short labels for all currencies",
      all(x in fmt_test for x in
          ("200,000 ج.م", "1,500.50 ر.س", "100 د.إ",
           "100 دولار", "100 يورو")))
widget_test = read("test/widget_test.dart")
check("flutter test: login+splash at 320px, text x2",
      "Size(320, 568)" in widget_test
      and "TextScaler.linear(2)" in widget_test
      and "LoginScreen" in widget_test
      and "SplashScreen" in widget_test)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} ✓")
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
