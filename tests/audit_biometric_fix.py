"""MARSOUD-MOBILE-BIOMETRIC-FIX-01 — fingerprint toggle guards.

Root cause 2026-12-19: MainActivity was plain FlutterActivity;
local_auth on Android needs FlutterFragmentActivity, so
authenticate() threw no_fragment_activity and was swallowed.
"""
import pathlib
root = pathlib.Path(__file__).resolve().parent.parent
main = next((root/"mobile/android/app/src/main").rglob("MainActivity.kt")).read_text()
manifest = (root/"mobile/android/app/src/main/AndroidManifest.xml").read_text()
svc = (root/"mobile/lib/data/biometric_service.dart").read_text()
plist = (root/"mobile/ios/Runner/Info.plist").read_text()
checks = [
    ("fragment activity host", "FlutterFragmentActivity" in main),
    ("use biometric permission", "USE_BIOMETRIC" in manifest),
    ("ios face id usage", "NSFaceIDUsageDescription" in plist),
    ("pin fallback", "biometricOnly: false" in svc),
    ("errors not swallowed", "biometricErrorMessage(e.code)" in svc),
    ("not enrolled guidance", "سجّل بصمتك" in svc),
    ("pin-only device supported", "return await _auth.isDeviceSupported()" in svc),
]
failed = [n for n, ok in checks if not ok]
for n, ok in checks:
    print(("PASS" if ok else "FAIL"), n)
raise SystemExit(1 if failed else 0)
