#!/usr/bin/env python3
"""MARSOUD-NAV-REDISTRIBUTION-01 (Abdelhamid 2026-12-17).

Static audit: agent keys live under settings, no sidebar section is
overcrowded (limit: 6 links), contracts links sit in their own small
section, and permissions/gating are unchanged.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MAX_SECTION_LINKS = 6
CHECKS = []


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


BASE = (ROOT / "app/templates/base.html").read_text(encoding="utf-8")
# sectioned sidebar only (after the sections list starts)
SECTIONS_SRC = BASE[BASE.index("{% set sections = ["):]


def _sections():
    """Parse (title, [endpoints]) from the sections literal."""
    out = []
    for m in re.finditer(r"\('([^']+)', '[^']*', \[(.*?)\]\),", SECTIONS_SRC, re.S):
        eps = re.findall(r"\('([a-z_]+\.[a-z_]+)',", m.group(2))
        out.append((m.group(1), eps))
    return out


@check("1. no sidebar section exceeds 6 links")
def _():
    secs = _sections()
    assert secs, "no sections parsed"
    over = [(t, len(e)) for t, e in secs if len(e) > MAX_SECTION_LINKS]
    assert not over, f"overcrowded sections: {over}"
    return "; ".join(f"{t}={len(e)}" for t, e in secs)


@check("2. agent keys under settings, not work management or flat role lists")
def _():
    secs = dict(_sections())
    assert "agent_keys.keys_page" in secs.get("الإعدادات والنظام", []), secs.keys()
    assert "agent_keys.keys_page" not in secs.get("إدارة العمل", [])
    flat = BASE[:BASE.index("{% set sections = [")]
    assert "agent_keys.keys_page" not in flat
    hub = (ROOT / "app/templates/companies/settings_hub.html").read_text(encoding="utf-8")
    assert "agent_keys.keys_page" in hub and "settings_api_tokens.index" in hub
    idx = (ROOT / "app/templates/contracts/index.html").read_text(encoding="utf-8")
    assert "agent_keys.keys_page" not in idx
    return "settings section + settings hub card; gone from contracts/work"


@check("3. contracts links in their own small section")
def _():
    secs = dict(_sections())
    assert secs.get("العقود وتشغيل المشاريع") == [
        "contracts.index", "contracts.templates", "contracts.delay_analysis"]
    assert not any(e.startswith("contracts.") for e in secs.get("إدارة العمل", []))
    return "contracts section = dashboard/templates/delay (3)"


@check("4. permissions and feature gating unchanged")
def _():
    perms = (ROOT / "app/services/permissions.py").read_text(encoding="utf-8")
    assert '"agent_api.manage": {"owner", "admin"}' in perms
    reg = (ROOT / "app/services/feature_registry.py").read_text(encoding="utf-8")
    assert 'Feature("agent_api_keys"' in reg
    assert 'permissions=("agent_api.manage",)' in reg
    assert 'permissions=("contracts.view",)' in reg
    route = (ROOT / "app/routes/agent_api.py").read_text(encoding="utf-8")
    assert route.count('@require_permission("agent_api.manage")') >= 4
    return "agent_api.manage owner/admin; registry + route guards intact"


@check("5. docs point at the new location")
def _():
    doc = (ROOT / "docs/agent-api.md").read_text(encoding="utf-8")
    assert "الإعدادات والنظام ← ربط الوكلاء" in doc
    assert "العقود ← ربط الوكلاء" not in doc
    return "docs/agent-api.md updated"


if __name__ == "__main__":
    fails = 0
    for label, fn in CHECKS:
        try:
            print(f"PASS {label}: {fn()}")
        except Exception as e:  # noqa: BLE001
            fails += 1
            print(f"FAIL {label}: {e}")
    print(f"{len(CHECKS)} checks, {fails} failures")
    sys.exit(1 if fails else 0)
