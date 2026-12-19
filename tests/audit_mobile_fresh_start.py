"""MARSOUD-MOBILE-FRESH-START-01 audit: new store identifier everywhere live."""
import pathlib, re, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
NEW, OLD = "ai.manasety.marsoud", "com.manasety.marsoud"
checks = []
def check(name, ok): checks.append((name, ok))
gradle = (ROOT/"mobile/android/app/build.gradle.kts").read_text()
check("applicationId new", f'applicationId = "{NEW}"' in gradle)
check("namespace new", f'namespace = "{NEW}"' in gradle)
main = ROOT/"mobile/android/app/src/main/kotlin/ai/manasety/marsoud/MainActivity.kt"
check("MainActivity moved+package", main.exists() and f"package {NEW}" in main.read_text())
check("old MainActivity gone", not (ROOT/"mobile/android/app/src/main/kotlin/com/manasety/marsoud/MainActivity.kt").exists())
pbx = (ROOT/"mobile/ios/Runner.xcodeproj/project.pbxproj").read_text()
check("iOS bundle new", f"PRODUCT_BUNDLE_IDENTIFIER = {NEW};" in pbx and OLD not in pbx)
pub = (ROOT/"mobile/pubspec.yaml").read_text()
check("version 1.0.0+1", re.search(r"^version: 1\.0\.0\+1$", pub, re.M) is not None)
# old id only as historical comment in pubspec
hits = []
for p in ROOT.rglob("*"):
    if p.is_file() and ".git" not in p.parts and p.suffix in {".kt",".kts",".yaml",".md",".txt",".html",".example",".entitlements",".pbxproj"}:
        try: t = p.read_text(errors="ignore")
        except Exception: continue
        if OLD in t: hits.append(str(p.relative_to(ROOT)))
check("old id historical only", hits == ["mobile/pubspec.yaml"])
for f in ["mobile/store/listing-ar.txt","mobile/store/listing-en.txt","mobile/store/release-notes.txt","mobile/store/SCREENSHOTS-PLAN.md"]:
    check(f"exists {f}", (ROOT/f).exists())
ar = (ROOT/"mobile/store/listing-ar.txt").read_text()
check("listing full company app", all(k in ar for k in ["واتساب","العقود","الفواتير","الموافقات"]))
failed = [n for n, ok in checks if not ok]
print(f"{len(checks)-len(failed)}/{len(checks)} passed" + (f" FAILED: {failed}" if failed else ""))
sys.exit(1 if failed else 0)
