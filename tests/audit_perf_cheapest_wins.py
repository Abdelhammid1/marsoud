"""MARSOUD-PERF-CHEAPEST-01 (Abdelhamid 2026-12-19) — static audit.

Cheapest performance wins: versioned static URLs + immutable cache,
lazy images, trimmed Google Fonts, prepared nginx static snippet.
No DB needed; reads repo files only.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


init = (ROOT / "app/__init__.py").read_text()
check("static_v context processor exists", "def inject_static_v" in init)
check("static_v versions by mtime", "?v={mtime}" in init)
check("immutable cache only for versioned", "max-age=31536000, immutable" in init
      and 'request.args.get("v")' in init)
check("unversioned static keeps short cache", "max-age=3600" in init)

templates = list((ROOT / "app/templates").rglob("*.html"))
blob = {t: t.read_text(errors="ignore") for t in templates}
check("no url_for static refs left",
      not any("url_for('static'" in v for v in blob.values()))
check("static_v used in templates",
      sum(v.count("static_v(") for v in blob.values()) >= 20)
check("Cairo 300 dropped", not any("Cairo:wght@300" in v for v in blob.values()))
check("Inter dropped", not any("family=Inter" in v for v in blob.values()))
check("fonts preconnect present",
      all("preconnect" in v for v in blob.values()
          if "fonts.googleapis.com/css" in v))
lazy = sum(v.count('loading="lazy"') for v in blob.values())
check("lazy images present (>=7)", lazy >= 7)
check("emails/pdfs untouched by lazy",
      not any('loading="lazy"' in v for k, v in blob.items()
              if "/emails/" in str(k) or "/pdfs/" in str(k)))

snippet = (ROOT / "docs/nginx/marsoud-static.conf").read_text()
for sub in ("css", "js", "fonts", "img"):
    check(f"nginx snippet serves {sub}", f"location /static/{sub}/" in snippet)
check("nginx snippet excludes uploads/backups",
      "/static/uploads" not in snippet and "/static/backups" not in snippet)
check("brotli absence documented", "Brotli" in snippet)

ops = (ROOT / "docs/realtime-speed-ops.md").read_text()
check("server baseline documented", "gunicorn -w 4" in ops and "1.29.8" in ops)
smap = (ROOT / "docs/system-map.md").read_text()
check("system map updated", "MARSOUD-PERF-CHEAPEST-01" in smap
      and "2026-12-19" in smap)

print(f"\n{len(fails)} failures")
sys.exit(1 if fails else 0)
