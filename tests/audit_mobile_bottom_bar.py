#!/usr/bin/env python3
"""MARSOUD-MOBILE-BOTTOM-BAR-01 (Abdelhamid 2026-12-18) audit.

Static checks for the integrated bottom bar: full-width flush with
the bottom edge (no floating capsule, no margins/dark frame),
emerald active pill + Rubik kept, hides on scroll down and shows
on scroll up via AnimatedSlide driven by scroll notifications,
reserved bottom padding so content is never covered and hide/show
causes no layout jump, bottom safe area respected.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
shell = (ROOT / "mobile/lib/features/home/home_shell.dart").read_text(
    encoding="utf-8")
theme = (ROOT / "mobile/lib/app/theme.dart").read_text(encoding="utf-8")

FAILURES = []
N = [0]


def check(name, ok):
    N[0] += 1
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        FAILURES.append(name)


nav = shell[shell.index("class _BottomNav "):shell.index("class _BottomNavItem")]

check("marker present", "MARSOUD-MOBILE-BOTTOM-BAR-01" in shell)
check("no floating capsule margin/radius in bottom bar",
      "EdgeInsets.fromLTRB(14" not in nav
      and "BorderRadius.circular(26)" not in nav
      and "margin:" not in nav)
check("full-width flush: Positioned left/right/bottom 0",
      "left: 0" in shell and "right: 0" in shell and "bottom: 0" in shell)
check("not Scaffold bottomNavigationBar slot (overlay, no resize)",
      "bottomNavigationBar:" not in shell)
check("hide/show animation via AnimatedSlide offset (0,1)",
      "AnimatedSlide" in shell and "Offset(0, 1)" in shell
      and "_navVisible" in shell)
check("scroll-driven: signed delta hides down / shows up, vertical only",
      "NotificationListener<ScrollNotification>" in shell
      and "scrollDelta" in shell
      and "_scrollAccum > 48" in shell
      and "_scrollAccum < -24" in shell
      and "Axis.vertical" in shell)
check("outermost scrollable only (nested cannot flip the bar)",
      "n.depth != 0" in shell)
check("shows again at top, at bottom, and on route change",
      "pixels <= 0" in shell and "maxScrollExtent" in shell
      and "_lastPath" in shell)
check("reserved bottom padding incl. safe-area inset",
      "70 + bottomInset" in shell
      and "MediaQuery.paddingOf(context).bottom" in shell)
check("white surface paints through bottom safe area",
      "SafeArea(" in nav and "top: false" in nav
      and "color: Colors.white" in nav)
check("emerald gradient active pill kept",
      "BrandColors.emerald600" in shell
      and "BrandColors.emerald500" in shell)
check("Rubik kept app-wide", "Rubik" in theme)
check("destinations unchanged",
      all(x in shell for x in ("الرئيسية", "واتساب", "العقود",
                               "الفواتير", "المزيد")))

print(f"\n{N[0] - len(FAILURES)}/{N[0]} ✓")
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
