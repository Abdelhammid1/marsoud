"""MARSOUD-MOBILE-LOGIN-STORAGE-01 audit: a successful login must
never fail on local session storage (2026-12-19 device incident:
server returned 200 + minted token, app showed «تعذّر الاتصال»)."""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
checks = []
def check(name, ok): checks.append((name, ok))
auth = (ROOT/"mobile/lib/data/auth_state.dart").read_text()
check("session store fallback exists", "_SessionStore" in auth and "marsoud.fallback." in auth)
check("secure failure falls back to prefs", "prefs.setString(_fb(key), value)" in auth)
check("reads check fallback", "prefs.getString(_fb(key))" in auth)
check("writes sequential not parallel", "await _SessionStore.write(_kTokenKey" in auth
      and "_storage.write" not in auth.split("Future<void> setSession")[1].split("switchCompany")[0])
check("restore failure = logged out, not error state",
      "state = const AsyncValue.data(null);" in auth.split("Future<void> _restore")[1].split("setSession")[0])
repo = (ROOT/"mobile/lib/data/auth_repository.dart").read_text()
check("login body defensive decode", "whereType<Map>" in repo and "as List)" not in repo)
login = (ROOT/"mobile/lib/features/auth/login_screen.dart").read_text()
check("non-API error does not blame internet",
      "حدث خطأ غير متوقع أثناء تسجيل الدخول" in login)
failed = [n for n, ok in checks if not ok]
print(f"{len(checks)-len(failed)}/{len(checks)} passed" + (f" FAILED: {failed}" if failed else ""))
sys.exit(1 if failed else 0)
