#!/usr/bin/env python3
"""MARSOUD-MOBILE-REALTIME-01 (Abdelhamid 2026-12-18) audit —
static guards for the realtime/speed app batch (plan أ1-أ4,
أ7-أ8, ب1-ب4, ب8-ب9, ج1-ج2 app side, UTC «منذ 3 ساعات» fix).

Pure static checks over mobile/lib (no server, no sends):
central surface invalidation wired into every write, push
refresh, StatefulShellRoute tabs, SWR + hash signature +
cache invalidation, changes poller contract/cadence, optimistic
tasks/leads/WhatsApp, undo/haptics/swipe, notifications Wrap,
drawer logout scrollable with Manasety footer last, UTC-naive
parsing, confirm guards untouched, Rubik/footer link verbatim.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "mobile" / "lib"
FAILURES = []
N = [0]


def check(label, cond):
    N[0] += 1
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def read(rel):
    return (LIB / rel).read_text(encoding="utf-8")


realtime = read("data/realtime.dart")
api = read("data/api_client.dart")
offline = read("data/offline.dart")
auth = read("data/auth_state.dart")
push = read("data/push_service.dart")
router = read("app/router.dart")
shell = read("features/home/home_shell.dart")
fmt = read("utils/format.dart")
tasks = read("features/tasks/tasks_screen.dart")
task_detail = read("features/tasks/task_detail_screen.dart")
leads = read("features/leads/leads_screen.dart")
panel = read("features/leads/lead_actions_panel.dart")
wa = read("features/whatsapp/whatsapp_screen.dart")
notif = read("features/notifications/notifications_screen.dart")
ux = read("widgets/ux_helpers.dart")
env = read("app/env.dart")

# أ1 central invalidation
check("surface vocabulary", "class Surface" in realtime
      and "myDay" in realtime and "badges" in realtime)
check("write hook in api client", "_onWrite?.call(path)" in api)
check("write hook wired to bump+cache-drop",
      "surfacesForWritePath" in auth and "invalidateCache" in auth)
check("push foreground refreshes surfaces",
      "surfacesForPush" in push and "surfaceProvider" in push)
check("resume refresh + queue flush",
      "didChangeAppLifecycleState" in shell
      and "OfflineQueue.flush" in shell)
check("keepAliveFor short grace", "keepAliveFor" in realtime)

# ب1 tabs
check("StatefulShellRoute indexed stack",
      "StatefulShellRoute.indexedStack" in router)
check("five branches", router.count("StatefulShellBranch") == 5)
check("goBranch tab switch", "goBranch" in shell)

# ب2 SWR
check("hash signature", "0xcbf29ce484222325" in offline)
check("cache invalidate surfaces", "invalidateSurfaces" in offline)
check("unawaited cache save", "unawaited(OfflineCache.save" in api)
check("peek carries stamp", "'saved_at': hit.$2" in api)
check("last-updated stamp widget", "LastUpdatedStamp" in ux)
check("notifications cached surface",
      "getCached('notifications'" in read("data/my_account_repository.dart"))

# ج2 poller
check("changes endpoint consumed", "/api/v1/changes" in api)
check("ETag If-None-Match", "If-None-Match" in api)
check("304/404 graceful", "notModified" in api and "unavailable" in api)
check("poller cadence/backoff/jitter",
      "pollInterval" in realtime and "idlePolls" in realtime)
check("new-data chip, no yank", "NewDataChip" in ux
      and "markNew" in shell)

# أ2/أ7/أ8 tasks
check("task optimistic hide+undo+pending",
      "_hiddenLocally" in tasks and "showUndoSnackBar" in tasks
      and "_pendingOffline" in tasks)
check("task swipe + builder",
      "Dismissible" in tasks and "ListView.builder" in tasks)
check("task detail pull refresh + optimistic comment",
      "RefreshIndicator" in task_detail
      and "_localComments" in task_detail)
check("haptics", "HapticFeedback" in ux)

# أ3 leads + file center fold
check("lead contacted leaves new instantly",
      "_contactedLocally" in leads and "leadWhatsappClick" in leads)
check("lead comment/followup optimistic",
      "_localComments" in panel and "_followupLocal" in panel)
check("file center first two, rest folded",
      "_filesExpanded" in panel and "ki < 2" in panel)

# أ4 whatsapp
check("whatsapp optimistic bubble states",
      "_optimisticSend" in wa and "جارٍ الإرسال" in wa
      and "إعادة المحاولة" in wa)
check("whatsapp confirm guard intact",
      "_confirmSend" in wa
      and "'confirm': true" in read("data/whatsapp_repository.dart"))
check("whatsapp swipe assign", "assign=1" in wa)

# ب8/ب9
check("notifications Wrap filters", "Wrap(" in notif
      and "غير مقروء" in notif)
check("notifications swipe+undo mark-all",
      "Dismissible" in notif and "showUndoSnackBar" in notif)
drawer = shell[shell.index("class _SideDrawer"):]
check("drawer logout inside scroll, footer last",
      drawer.index("تسجيل الخروج") < drawer.index("DeveloperFooter")
      and drawer.count("DeveloperFooter") == 1)
check("manasety footer link verbatim",
      "https://manasety.ai/business?utm_source=Marsoudapp" in env)

# UTC fix
check("naive server time parsed as UTC",
      "parseServerDateTime" in fmt and "'${s}Z'" in fmt)
check("no raw DateTime.tryParse on server stamps in format",
      "DateTime.tryParse('${value" not in fmt)

# ب3
check("search cancel previous",
      "CancelToken" in read("features/search/search_screen.dart"))
check("mention deferred until @",
      "q == null ? null : ref.watch" in read("widgets/mention_field.dart"))

print(f"\n{N[0] - len(FAILURES)}/{N[0]} passed")
sys.exit(1 if FAILURES else 0)
