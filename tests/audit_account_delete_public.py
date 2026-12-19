#!/usr/bin/env python3
"""MARSOUD-ACCOUNT-DELETE-PUBLIC-01 (2026-12-19) — public deletion page.

Google Play rejected https://marsoud.com/account/delete because it
redirected anonymous visitors to /login. Guards:
  1. Anonymous GET is 200 (no login redirect), bilingual, explains
     steps / what is deleted / what is kept and why / timing, and
     carries the request form + abdelhamid@manasety.ai, no password.
  2. Anonymous POST with a bad email is refused (400), sends nothing.
  3. Anonymous POST valid sends exactly one request email to
     Marsoud administration and confirms receipt on the page.
  4. Privacy/legal template links to /account/delete.
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")
_fd, _db = tempfile.mkstemp(suffix=".db")
os.close(_fd)
os.environ["DATABASE_URL"] = f"sqlite:///{_db}"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []


def check(label):
    def deco(fn):
        CHECKS.append((label, fn))
        return fn
    return deco


def _client():
    from app import create_app
    app = create_app()
    return app, app.test_client()


@check("1. anonymous GET /account/delete is 200, bilingual, complete")
def _():
    _app, client = _client()
    r = client.get("/account/delete")
    assert r.status_code == 200, r.status_code
    body = r.data.decode("utf-8")
    for needle in ("حذف حساب مرصود", "Delete your Marsoud account",
                   "إيه اللي بيتحذف", "إيه اللي ممكن يفضل",
                   "30 يوم", "within 30 days",
                   "abdelhamid@manasety.ai", 'name="email"',
                   "ما تبعتش كلمة السر"):
        assert needle in body, needle
    assert 'type="password"' not in body
    return "200 + ar/en + form + no password field"


@check("2. anonymous POST bad email refused, nothing sent")
def _():
    import app.services.email as email_svc
    sent = []
    orig = email_svc.send_email
    email_svc.send_email = lambda *a, **k: sent.append(a) or True
    try:
        _app, client = _client()
        r = client.post("/account/delete",
                        data={"email": "not-an-email", "confirm": "1"})
    finally:
        email_svc.send_email = orig
    assert r.status_code == 400, r.status_code
    assert not sent
    return "400 + no email"


@check("3. anonymous POST valid emails administration + confirms")
def _():
    import app.services.email as email_svc
    sent = []
    orig = email_svc.send_email
    email_svc.send_email = lambda *a, **k: sent.append((a, k)) or True
    try:
        _app, client = _client()
        r = client.post("/account/delete", data={
            "email": "person@example.com", "company": "شركة تجريبية",
            "confirm": "1"})
    finally:
        email_svc.send_email = orig
    assert r.status_code == 200, r.status_code
    assert "وصل طلبك" in r.data.decode("utf-8")
    assert len(sent) == 1 and sent[0][0][0] == "abdelhamid@manasety.ai", sent
    assert "person@example.com" in sent[0][0][2]
    return "one request email to administration"


@check("4. legal/privacy template links to /account/delete")
def _():
    txt = (ROOT / "app/templates/public/legal.html").read_text(
        encoding="utf-8")
    assert 'href="/account/delete"' in txt
    return "privacy page links deletion page"


if __name__ == "__main__":
    failed = 0
    for label, fn in CHECKS:
        try:
            print(f"PASS {label} — {fn()}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {label}: {e!r}")
    print(f"{len(CHECKS) - failed}/{len(CHECKS)}")
    sys.exit(1 if failed else 0)
