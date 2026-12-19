#!/usr/bin/env python3
"""MARSOUD-PERF-WEBP-01 (Abdelhamid 2026-12-19) audit — batch 3 of
the 31-point performance checklist (point 2).

Real WebP variants via Pillow (already a dependency): sibling
``.webp`` kept only when smaller, original URL/file untouched
(old links, email, PDF), lazy generation for pre-existing logos,
company switch respected, gif/svg left alone, static logo variant
committed and smaller, <picture> with original fallback in
templates. Measured 2026-12-19 on repo assets: logo.png
86,825 -> 36,926 bytes (-57.5%), logo-192 23,806 -> 11,580
(-51.4%), og-image 180,528 -> 24,252 (-86.6%, variant not shipped:
og/apple-touch stay PNG for scraper compatibility).
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="marsoud-perf-webp-audit-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/audit.db"
os.environ["MARSOUD_ORPHAN_SWEEP_ON_BOOT"] = "0"
os.environ["MARSOUD_JOB_WORKER"] = "0"
os.environ.pop("SMTP_HOST", None)

FAILURES = []
N = [0]


def check(label, cond):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


from PIL import Image, features  # noqa: E402
check("Pillow has WebP support", features.check("webp"))

from app.services.images_webp import (  # noqa: E402
    ensure_webp_variant, remove_webp_variant, variant_path,
    webp_url_for,
)

# A photo-like PNG (gradient + noise-ish blocks) compresses well.
img = Image.new("RGB", (400, 300))
px = img.load()
for x in range(400):
    for y in range(300):
        px[x, y] = (x * 255 // 400, y * 255 // 300,
                    (x + y) * 255 // 700)
src = os.path.join(_tmp, "logo.png")
img.save(src)
variant = ensure_webp_variant(src)
check("variant generated", variant is not None
      and os.path.isfile(variant))
check("variant smaller than original",
      os.path.getsize(variant) < os.path.getsize(src))
check("original untouched", os.path.isfile(src))
check("second call reuses fresh variant",
      ensure_webp_variant(src) == variant)

# Stale variant regenerates when the source changes.
import time as _t
os.utime(variant, (_t.time() - 100,) * 2)
os.utime(src, (_t.time() - 50,) * 2)
check("stale variant regenerated",
      ensure_webp_variant(src) == variant
      and os.path.getmtime(variant) >= os.path.getmtime(src))

# Tiny/flat image where WebP is not smaller: no variant kept.
tiny = os.path.join(_tmp, "tiny.png")
Image.new("RGB", (4, 4), (255, 255, 255)).save(tiny, optimize=True)
out = ensure_webp_variant(tiny)
check("non-smaller variant not kept",
      out is None or os.path.getsize(out) < os.path.getsize(tiny))

# gif/svg/webp/missing are left alone.
for name in ("a.gif", "a.svg", "a.webp", "missing.png"):
    p = os.path.join(_tmp, name)
    if not name.startswith("missing"):
        open(p, "wb").write(b"x")
    check(f"{name} not converted", ensure_webp_variant(p) is None)

remove_webp_variant(src)
check("remove_webp_variant deletes sibling",
      not os.path.exists(variant_path(src)))

# Company switch + lazy generation through the template helper.
class FakeCompany:
    webp_enabled = True


root = os.path.join(_tmp, "approot")
os.makedirs(os.path.join(root, "static", "logos"))
logo_disk = os.path.join(root, "static", "logos", "7.png")
img.save(logo_disk)
url = webp_url_for(FakeCompany(), "/static/logos/7.png", root)
check("lazy variant URL for pre-existing logo",
      url == "/static/logos/7.webp" and os.path.isfile(
          os.path.join(root, "static", "logos", "7.webp")))

class OffCompany:
    webp_enabled = False


check("company switch off -> no variant URL",
      webp_url_for(OffCompany(), "/static/logos/7.png", root) is None)
check("no logo -> None",
      webp_url_for(FakeCompany(), None, root) is None)

# Committed static variant exists and is smaller; templates use
# <picture> with the original as fallback.
logo_png = ROOT / "app/static/img/logo.png"
logo_webp = ROOT / "app/static/img/logo.webp"
check("static logo.webp committed and smaller",
      logo_webp.is_file()
      and logo_webp.stat().st_size < logo_png.stat().st_size)
for tpl in ("base.html", "landing.html", "companies/form.html",
            "invoices/view.html", "portal/_head.html"):
    text = (ROOT / "app/templates" / tpl).read_text(encoding="utf-8")
    check(f"{tpl} offers webp via picture",
          "<picture>" in text and "image/webp" in text)

print(f"\n{N[0] - len(FAILURES)}/{N[0]} checks passed")
if FAILURES:
    print("FAILURES:", FAILURES)
    sys.exit(1)
