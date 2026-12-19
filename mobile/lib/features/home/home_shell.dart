// MARSOUD-MOBILE-FLUTTER — persona-aware shell that matches the web.
//
// Web sidebar collapses to a hamburger drawer on narrow viewports; the
// mobile app just uses the drawer form by default. Top bar mirrors the
// web: brand mark + active-company label + a bell icon (notifications)
// + hamburger. No bottom nav — the web doesn't have one, so we don't
// either; every deep screen is reached from the drawer.
import 'dart:async'; // MARSOUD-MOBILE-LOGOUT-HANG-01 — unawaited + timeout

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/auth_state.dart';
import '../../data/my_account_repository.dart';
import '../../data/capabilities.dart';
import '../../data/offline.dart';
import '../../data/push_service.dart';
import '../../data/realtime.dart';
import '../../utils/format.dart';
import '../../widgets/module_card.dart';
import '../../widgets/offline_banner.dart';

class _DrawerLink {
  final String label;
  final IconData icon;
  final String route;
  // MARSOUD-MOBILE-UX18-01 (item 14, 2026-12-18) — server
  // access-map key; null = always-safe personal destination.
  // Links without permission/plan are hidden, not error traps.
  final String? capKey;
  const _DrawerLink(this.label, this.icon, this.route, [this.capKey]);
}

// Mirrors app/templates/base.html:566-575 — the employee sidebar.
// الحضور and سجل نشاطي used to live here but are both reachable from
// the tab strip inside حسابي (My Account). Keeping duplicate entry
// points was noise — matches the web sidebar convention (base.html:566-575).
//
// MARSOUD-MOBILE-SHELL-POLISH-01 (2026-09-17) — sidebar reorganized
// into three top-level buckets to reduce scroll + let the user find
// things by category, not by scanning a 14-item flat list:
//
//   حسابي bucket:      طلباتي, تقاريري اليومية, عهدتي, عهدي, ملفاتي
//   المهام bucket:     أرشيفي (subtasks under Tasks)
//   Everything else:  top-level (Leads, Projects, Meetings, …)
//
// Rendered as ExpansionTile in the drawer so buckets can collapse.
// The `children` field is empty for a plain link.
// MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 2) — drawer
// redesigned simpler and tidier: five clear groups with small
// headers instead of one long crowded list with expanders. Every
// destination from before is still here, grouped the way the user
// thinks: my work / my customers / my company / my account.
class _DrawerGroup {
  final String? label; // null = no header (home)
  final List<_DrawerLink> links;
  const _DrawerGroup(this.label, this.links);
}

const _drawerGroups = <_DrawerGroup>[
  _DrawerGroup(null, [
    _DrawerLink('الرئيسية', Icons.home_outlined, '/dashboard'),
  ]),
  _DrawerGroup('شغلي', [
    _DrawerLink('مهامي', Icons.check_circle_outline, '/tasks'),
    _DrawerLink('المشاريع', Icons.folder_outlined, '/projects', 'projects'),
    _DrawerLink('اجتماعاتي', Icons.calendar_month_outlined, '/meetings'),
    _DrawerLink('جدولي', Icons.schedule_outlined, '/schedule'),
  ]),
  _DrawerGroup('عملائي', [
    _DrawerLink('علاقات العملاء CRM', Icons.people_outline, '/crm', 'crm'),
    _DrawerLink(
        'عملائي المحتملين', Icons.track_changes_outlined, '/leads', 'leads'),
    _DrawerLink('العملاء', Icons.person_outline, '/customers', 'customers'),
    _DrawerLink(
        'واتساب الأعمال', Icons.chat_bubble_outline, '/whatsapp', 'whatsapp'),
  ]),
  _DrawerGroup('شركتي', [
    _DrawerLink(
        'العقود', Icons.description_outlined, '/contracts', 'contracts'),
    _DrawerLink(
        'الفواتير', Icons.receipt_long_outlined, '/invoices', 'invoices'),
    _DrawerLink(
        'الموافقات', Icons.fact_check_outlined, '/approvals', 'approvals'),
    _DrawerLink('التقارير', Icons.bar_chart_outlined, '/reports', 'reports'),
    _DrawerLink('وكلاء مرصود', Icons.smart_toy_outlined, '/agents', 'agents'),
  ]),
  _DrawerGroup('حسابي', [
    _DrawerLink('نظرة عامة', Icons.dashboard_outlined, '/home'),
    _DrawerLink('طلباتي', Icons.assignment_outlined, '/requests'),
    _DrawerLink('تقاريري اليومية', Icons.today_outlined, '/daily-reports'),
    _DrawerLink('عهدتي النقدية', Icons.payments_outlined, '/custody'),
    _DrawerLink('عهدي العينية', Icons.inventory_2_outlined, '/items'),
    _DrawerLink('ملفاتي', Icons.folder_outlined, '/files'),
    _DrawerLink('أرشيفي', Icons.archive_outlined, '/archive'),
  ]),
  _DrawerGroup('مساعدة', [
    _DrawerLink('الإشعارات', Icons.notifications_none, '/notifications'),
    _DrawerLink('الدعم الفني', Icons.support_agent_outlined, '/support'),
    _DrawerLink('كل وحدات مرصود', Icons.grid_view_outlined, '/more'),
  ]),
];

class HomeShell extends ConsumerStatefulWidget {
  final Widget child;
  // ب1: set only for the StatefulShellRoute tab shell.
  final StatefulNavigationShell? navigationShell;
  const HomeShell({super.key, required this.child, this.navigationShell});

  @override
  ConsumerState<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends ConsumerState<HomeShell>
    with WidgetsBindingObserver {
  // MARSOUD-MOBILE-REALTIME-01 (ج1/ج2/ب2) — one foreground
  // changes poller + resume refresh + offline-queue flush.
  // Only the tab shell owns it (non-tab shells are transient).
  ChangesPoller? _poller;
  DateTime _lastInteraction = DateTime.now();

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    if (widget.navigationShell != null) {
      _poller = ChangesPoller(
        ref.read(apiClientProvider),
        onSurfaces: (surfaces) {
          // Busy = recently scrolled OR keyboard open (typing):
          // never yank the screen from under either.
          final keyboardOpen = mounted &&
              MediaQuery.viewInsetsOf(context).bottom > 0;
          final idle = !keyboardOpen &&
              DateTime.now().difference(_lastInteraction) >
                  const Duration(seconds: 15);
          final notifier = ref.read(surfaceProvider.notifier);
          if (idle) {
            // Silent invalidation for the idle user.
            notifier.bump(surfaces);
          } else {
            // Busy scrolling/typing: «جديد» chip, never yank;
            // badges/bell still move immediately.
            notifier.markNew(surfaces);
            notifier.bump([Surface.badges, Surface.notifications]);
          }
          ref.read(apiClientProvider).invalidateCache(surfaces);
        },
        onBadges: (badges) =>
            ref.read(surfaceProvider.notifier).setBadges(badges),
      )..start();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _poller?.stop();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (widget.navigationShell == null) return;
    if (state == AppLifecycleState.resumed) {
      // ج1/ب2: foreground return refreshes badges/يومي/bell,
      // flushes the offline queue and pokes the poller.
      ref
          .read(surfaceProvider.notifier)
          .bump([Surface.badges, Surface.notifications, Surface.myDay]);
      final session = ref.read(authProvider).valueOrNull;
      if (session?.activeCompanyId != null) {
        unawaited(OfflineQueue.flush(ref.read(apiClientProvider),
            session!.user.id, session.activeCompanyId!));
      }
      _poller?.start();
      _poller?.poke();
    } else if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _poller?.stop();
    }
  }

  // MARSOUD-MOBILE-SHIP-READY-01 (M7) — was a module-level `final`
  // GlobalKey shared across every HomeShell instance. If ShellRoute
  // ever kept two shells alive during a transition, both would
  // fight for the same key → "duplicate GlobalKey" crash. Instance
  // scope kills that class of bug at the root.
  final _scaffoldKey = GlobalKey<ScaffoldState>();

  // MARSOUD-MOBILE-BOTTOM-BAR-01 (Abdelhamid 2026-12-18) — the
  // bottom bar is integrated full-width (Facebook-style), not a
  // floating capsule, and it follows the scroll: slides away
  // while scrolling down through content, slides back when
  // scrolling up. It overlays the body with reserved bottom
  // padding, so hiding/showing never resizes content (no jumps)
  // and nothing is ever covered by it.
  bool _navVisible = true;
  double _scrollAccum = 0;
  String? _lastPath;

  bool _onScroll(ScrollNotification n) {
    _lastInteraction = DateTime.now();
    if (n.metrics.axis != Axis.vertical) return false;
    // MARSOUD-MOBILE-TRIAL-20261219 — one source of truth for
    // direction: the signed scrollDelta of the OUTERMOST vertical
    // scrollable only (depth 0). The old code mixed
    // UserScrollNotification direction with a drag accumulator
    // that never reset on direction change, and listened to
    // nested scrollables too — on device (More screen) the bar
    // hid while scrolling up and did not come back. Positive
    // delta = moving down through content (hide); negative =
    // moving back up (show). Always show at the very top and at
    // the very bottom of the page.
    if (n.depth != 0) return false;
    final m = n.metrics;
    if (m.pixels <= 0 || m.pixels >= m.maxScrollExtent - 1) {
      _scrollAccum = 0;
      if (!_navVisible) setState(() => _navVisible = true);
      return false;
    }
    if (n is ScrollUpdateNotification) {
      final delta = n.scrollDelta ?? 0;
      if (delta == 0) return false;
      // Direction change starts a fresh accumulation.
      if ((_scrollAccum > 0 && delta < 0) ||
          (_scrollAccum < 0 && delta > 0)) {
        _scrollAccum = 0;
      }
      _scrollAccum += delta;
      if (_scrollAccum > 48 && m.pixels > 24) {
        if (_navVisible) setState(() => _navVisible = false);
        _scrollAccum = 0;
      } else if (_scrollAccum < -24) {
        if (!_navVisible) setState(() => _navVisible = true);
        _scrollAccum = 0;
      }
    }
    return false;
  }

  @override
  Widget build(BuildContext context) {
    // MERGE INTEGRATION: keep the SurfaceBus<->central bridge
    // alive for the whole logged-in session.
    ref.watch(surfaceBusBridgeProvider);
    final session = ref.watch(authProvider).valueOrNull;
    if (session == null) {
      return const Scaffold(
        body: Center(child: CircularProgressIndicator()),
      );
    }
    // MARSOUD-MOBILE-TKT-05 (2026-08-18) — consume pending
    // deep-link from a push tap. Notifier gets set by
    // PushService when the user opens the app from a push;
    // navigate then clear.
    // MARSOUD-PUSH-COMPLETE-01 — fireImmediately so a link set
    // before the shell existed (terminated tap, biometric lock)
    // is still consumed; switch to the owning company first so
    // EVERY detail screen opens in the right tenant.
    void consumeDeepLink(String? next) {
      if (next == null || next.isEmpty) return;
      WidgetsBinding.instance.addPostFrameCallback((_) async {
        if (!context.mounted) return;
        if (ref.read(pendingDeepLinkProvider) != next) return;
        ref.read(pendingDeepLinkProvider.notifier).state = null;
        final cid = int.tryParse(
            Uri.tryParse(next)?.queryParameters['company_id'] ?? '');
        final session = ref.read(authProvider).valueOrNull;
        if (cid != null &&
            session != null &&
            session.activeCompanyId != cid &&
            session.companies.any((c) => c.id == cid)) {
          await ref.read(authProvider.notifier).switchCompany(cid);
        }
        if (context.mounted) context.go(next);
      });
    }

    ref.listen<String?>(
        pendingDeepLinkProvider, (previous, next) => consumeDeepLink(next));
    // A link set before the shell existed (terminated tap /
    // biometric lock) never fires listen — consume it now.
    consumeDeepLink(ref.read(pendingDeepLinkProvider));
    final currentPath = GoRouterState.of(context).matchedLocation;
    if (_lastPath != currentPath) {
      _lastPath = currentPath;
      _scrollAccum = 0;
      if (!_navVisible) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && !_navVisible) {
            setState(() => _navVisible = true);
          }
        });
      }
    }
    final bottomInset = MediaQuery.paddingOf(context).bottom;
    return Scaffold(
      key: _scaffoldKey,
      backgroundColor: Colors.transparent,
      drawer: _SideDrawer(
        session: session,
        currentPath: currentPath,
      ),
      body: Stack(
        children: [
          ScaffoldGradient(
            child: SafeArea(
              bottom: false,
              child: Column(
                children: [
                  _TopBar(
                    session: session,
                    currentPath: currentPath,
                    onMenu: () => _scaffoldKey.currentState?.openDrawer(),
                  ),
                  // MARSOUD-MOBILE-OFFLINE-01 — offline badge +
                  // «آخر تحديث» stamp + queued actions, on every
                  // screen, so cached data is never shown as live.
                  const OfflineBanner(),
                  Expanded(
                    child: NotificationListener<ScrollNotification>(
                      onNotification: _onScroll,
                      child: Padding(
                        // Reserved space for the integrated bar so
                        // it never covers content and its hide/show
                        // animation causes no layout jump.
                        padding: EdgeInsets.only(bottom: 70 + bottomInset),
                        child: widget.child,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
          // MARSOUD-MOBILE-BOTTOM-BAR-01 — integrated full-width
          // bar pinned to the bottom edge; slides down out of
          // view while scrolling down, back up on scroll up.
          Positioned(
            left: 0,
            right: 0,
            bottom: 0,
            child: AnimatedSlide(
              offset: _navVisible ? Offset.zero : const Offset(0, 1),
              duration: const Duration(milliseconds: 280),
              curve: Curves.easeOutCubic,
              child: _BottomNav(
                currentPath: currentPath,
                navigationShell: widget.navigationShell,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// MARSOUD-MOBILE-DASHBOARD-01 (2026-09-17) — persistent bottom nav
/// pinned to four destinations that users hit the most.  The fourth
/// tab is a "menu" opener rather than a page — it slides the drawer
/// out so the long-tail nav stays a single tap away without
/// duplicating a dozen icons in the bar.
class _BottomNav extends ConsumerWidget {
  final String currentPath;
  final StatefulNavigationShell? navigationShell;
  const _BottomNav({required this.currentPath, this.navigationShell});

  static const _branchRoutes = [
    '/dashboard',
    '/whatsapp',
    '/contracts',
    '/invoices',
    '/more',
  ];

  void _go(BuildContext context, String route) {
    final shell = navigationShell;
    final idx = _branchRoutes.indexOf(route);
    if (shell != null && idx >= 0) {
      // ب1: switch branch, keeping its state; tapping the
      // current tab returns to its root.
      shell.goBranch(idx, initialLocation: shell.currentIndex == idx);
    } else {
      context.go(route);
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // MARSOUD-MOBILE-FOUNDATION-CRM-01 — approved prototype nav:
    // الرئيسية / واتساب / العقود / الفواتير / المزيد. Module tabs
    // appear only when the server access map (permission + plan)
    // allows them; while it loads, home + more stay reachable.
    final caps = ref.watch(capabilitiesProvider).valueOrNull;
    // ب5 — while capabilities are still unknown, reserve the
    // module slots (disabled placeholders) so the bar keeps its
    // final shape instead of jumping from 2 tabs to 5.
    final reserving = caps == null;
    final items = <(String, IconData, IconData, String)>[
      ('الرئيسية', Icons.home_outlined, Icons.home, '/dashboard'),
      if (caps?.can('whatsapp') ?? true)
        ('واتساب', Icons.chat_bubble_outline, Icons.chat_bubble, '/whatsapp'),
      if (caps?.can('contracts') ?? true)
        ('العقود', Icons.description_outlined, Icons.description, '/contracts'),
      // ب5: reserved (disabled) while caps load, hidden only
      // when the server access map actually denies it.
      if (caps?.can('invoices') ?? true)
        (
          'الفواتير',
          Icons.receipt_long_outlined,
          Icons.receipt_long,
          '/invoices'
        ),
      ('المزيد', Icons.grid_view_outlined, Icons.grid_view, '/more'),
    ];
    var idx = items.indexWhere(
        (e) => currentPath == e.$4 || currentPath.startsWith('${e.$4}/'));
    if (idx < 0 &&
        (currentPath.startsWith('/customers') ||
            currentPath.startsWith('/leads') ||
            currentPath == '/crm')) {
      idx = items.length - 1; // CRM lives under المزيد
    }
    // MARSOUD-MOBILE-BOTTOM-BAR-01 (Abdelhamid 2026-12-18) —
    // integrated full-width bar flush with the bottom edge, one
    // screen with the content (Facebook-style): no floating
    // capsule, no margins or dark frame around it. Premium
    // identity kept: white surface, hairline top border, soft
    // upward shadow, emerald gradient pill on the active item.
    // The white surface paints through the bottom safe area.
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        border: Border(
          top: BorderSide(color: BrandColors.slate200.withValues(alpha: 0.8)),
        ),
        boxShadow: [
          BoxShadow(
            color: BrandColors.navy900.withValues(alpha: 0.06),
            blurRadius: 16,
            offset: const Offset(0, -4),
          ),
        ],
      ),
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
          child: Row(
            children: [
              for (var i = 0; i < items.length; i++)
                Expanded(
                  child: _BottomNavItem(
                    label: items[i].$1,
                    icon: i == idx ? items[i].$3 : items[i].$2,
                    selected: i == idx,
                    // ب1+ب5: branch switch keeps tab state;
                    // reserved placeholders stay inert until
                    // capabilities land.
                    onTap: reserving &&
                            items[i].$4 != '/dashboard' &&
                            items[i].$4 != '/more'
                        ? () {}
                        : () => _go(context, items[i].$4),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _BottomNavItem extends StatelessWidget {
  final String label;
  final IconData icon;
  final bool selected;
  final VoidCallback onTap;
  const _BottomNavItem({
    required this.label,
    required this.icon,
    required this.selected,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(18),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 220),
        curve: Curves.easeOut,
        padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
        decoration: BoxDecoration(
          gradient: selected
              ? const LinearGradient(
                  colors: [BrandColors.emerald600, BrandColors.emerald500],
                )
              : null,
          borderRadius: BorderRadius.circular(18),
          boxShadow: selected
              ? [
                  BoxShadow(
                    color: BrandColors.emerald500.withValues(alpha: 0.35),
                    blurRadius: 12,
                    offset: const Offset(0, 4),
                  ),
                ]
              : null,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon,
                size: 22,
                color: selected ? Colors.white : BrandColors.slate500),
            const SizedBox(height: 3),
            Text(label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11,
                  fontWeight: selected ? FontWeight.w800 : FontWeight.w600,
                  color: selected ? Colors.white : BrandColors.slate500,
                )),
          ],
        ),
      ),
    );
  }
}

/// MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 6) — where the
/// back button goes when there is no navigation stack to pop (the
/// user arrived via context.go from the drawer/bottom bar/cards).
/// Root tabs return null: they show the menu button instead.
String? _parentRoute(String path) {
  const roots = {'/dashboard', '/whatsapp', '/contracts', '/invoices', '/more'};
  if (roots.contains(path)) return null;
  const parents = {
    '/tasks/new': '/tasks',
    '/crm': '/more',
    '/customers': '/crm',
    '/leads': '/crm',
    '/agents': '/more',
    '/approvals': '/more',
    '/reports': '/more',
    '/support': '/more',
    '/notifications': '/dashboard',
    '/search': '/dashboard',
    '/home': '/more',
    '/attendance': '/home',
    '/requests': '/home',
    '/daily-reports': '/home',
    '/custody': '/home',
    '/items': '/home',
    '/files': '/home',
    '/archive': '/tasks',
    '/tasks': '/dashboard',
    '/projects': '/dashboard',
    '/meetings': '/dashboard',
    '/schedule': '/dashboard',
    '/activity': '/home',
  };
  if (parents.containsKey(path)) return parents[path];
  // Detail screens: /tasks/12 → /tasks, /agents/fahim → /agents, …
  final seg = path.split('/').where((e) => e.isNotEmpty).toList();
  if (seg.length >= 2) return '/${seg.first}';
  return '/dashboard';
}

class _TopBar extends ConsumerWidget {
  final AuthSession session;
  final String currentPath;
  final VoidCallback onMenu;
  const _TopBar({
    required this.session,
    required this.currentPath,
    required this.onMenu,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
      decoration: BoxDecoration(
        color: Colors.white,
        border: Border(
          bottom:
              BorderSide(color: BrandColors.slate200.withValues(alpha: 0.7)),
        ),
      ),
      child: Row(
        children: [
          // MARSOUD-MOBILE-SHIP-READY-01 (H1) — was menu-only. On
          // detail screens (context.canPop) show a back arrow so
          // iOS users have a visible affordance to return.
          //
          // MARSOUD-MOBILE-SHELL-POLISH-01 (2026-09-17) — the old
          // check used `Navigator.of(context).canPop()`, which
          // returns FALSE inside a ShellRoute even when go_router
          // has a real stack (leads → lead detail, tasks → task
          // detail, projects → project detail).  That's why users
          // saw the hamburger on every screen and no way back.
          //
          // Switched to `GoRouter.of(context).canPop()` which
          // consults the actual go_router stack, so every
          // `context.push('/leads/123')` now gets a working back
          // arrow.  Icon is Icons.arrow_back (Flutter mirrors
          // it to arrow_forward automatically in RTL layouts, so
          // the RTL user sees an arrow that points right → the
          // direction their eye reads).
          Builder(builder: (ctx) {
            // Item 6: back must exist and work on every non-root
            // screen — pop the real stack when there is one, else
            // go to the logical parent. Root tabs show the menu.
            final canPop = GoRouter.of(ctx).canPop();
            final parent = _parentRoute(currentPath);
            final showBack = canPop || parent != null;
            return IconButton(
              icon: Icon(
                showBack ? Icons.arrow_back : Icons.menu,
                color: BrandColors.navy900,
              ),
              tooltip: showBack ? 'رجوع' : 'القائمة',
              onPressed: showBack
                  ? () {
                      if (GoRouter.of(ctx).canPop()) {
                        GoRouter.of(ctx).pop();
                      } else if (parent != null) {
                        ctx.go(parent);
                      }
                    }
                  : onMenu,
            );
          }),
          // MARSOUD-MOBILE-COMPANY-LOGO-01 (2026-09-17) — top-bar
          // prefers the tenant's own logo when set (from
          // company.logo_url or company.logo_path via SITE_URL).
          // Falls back to the Marsoud brand mark if the tenant
          // hasn't uploaded one, and to the "م" glyph if that
          // asset itself ever fails to load.
          Container(
            width: 36,
            height: 36,
            decoration: BoxDecoration(
              color: BrandColors.emerald50,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: BrandColors.emerald100),
            ),
            alignment: Alignment.center,
            child: ClipRRect(
              borderRadius: BorderRadius.circular(7),
              child: _CompanyLogo(logoUrl: session.activeCompany?.logoUrl),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            // Item 14 — tapping the company name in the top bar
            // opens the company switcher (was buried in drawer).
            child: InkWell(
              onTap: session.companies.length > 1
                  ? () => _pickCompany(context, ref, session)
                  : null,
              borderRadius: BorderRadius.circular(8),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Flexible(
                          child: Text(
                            session.activeCompany?.name ?? 'مرصود',
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              color: BrandColors.navy900,
                              fontSize: 14,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                        if (session.companies.length > 1) ...[
                          const SizedBox(width: 4),
                          const Icon(Icons.swap_horiz,
                              size: 15, color: BrandColors.slate500),
                        ],
                      ],
                    ),
                    Text(
                      session.user.name,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        color: BrandColors.slate500,
                        fontSize: 11,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
          // MARSOUD-MOBILE-UX18-01 (item 2) — global search
          // from the top bar on every screen.
          IconButton(
            icon: const Icon(Icons.search, color: BrandColors.navy900),
            tooltip: 'بحث',
            onPressed: () => context.push('/search'),
          ),
          _NotificationBell(),
        ],
      ),
    );
  }
}

/// MARSOUD-MOBILE-COMPANY-LOGO-01 (2026-09-17) — 28x28 tenant logo
/// with a two-level fallback. If [logoUrl] is set, tries to load it
/// over the network; on failure OR when null, shows the Marsoud
/// asset; if THAT fails, shows the "م" glyph.  Kept as its own
/// widget so the fallback chain reads top-to-bottom.
class _CompanyLogo extends StatelessWidget {
  final String? logoUrl;
  const _CompanyLogo({required this.logoUrl});

  Widget _marsoudFallback() => Image.asset(
        'assets/images/logo.png',
        width: 28,
        height: 28,
        fit: BoxFit.contain,
        errorBuilder: (_, __, ___) => const Text(
          'م',
          style: TextStyle(
            color: BrandColors.emerald700,
            fontWeight: FontWeight.w800,
            fontSize: 17,
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final url = logoUrl;
    if (url == null || url.isEmpty) return _marsoudFallback();
    return Image.network(
      url,
      width: 28,
      height: 28,
      fit: BoxFit.contain,
      errorBuilder: (_, __, ___) => _marsoudFallback(),
      loadingBuilder: (context, child, progress) {
        if (progress == null) return child;
        return _marsoudFallback();
      },
    );
  }
}

class _NotificationBell extends ConsumerWidget {
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(unreadCountProvider);
    final count = async.value ?? 0;
    return Stack(
      clipBehavior: Clip.none,
      children: [
        IconButton(
          onPressed: () => context.go('/notifications'),
          icon:
              const Icon(Icons.notifications_none, color: BrandColors.navy900),
          tooltip: 'الإشعارات',
        ),
        if (count > 0)
          Positioned(
            top: 6,
            left: 6,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
              decoration: BoxDecoration(
                color: BrandColors.red500,
                borderRadius: BorderRadius.circular(999),
                border: Border.all(color: Colors.white, width: 1.5),
              ),
              constraints: const BoxConstraints(minWidth: 18, minHeight: 18),
              alignment: Alignment.center,
              child: Text(
                count > 9 ? '9+' : '$count',
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 10,
                  fontWeight: FontWeight.w800,
                ),
              ),
            ),
          ),
      ],
    );
  }
}

// MARSOUD-MOBILE-SHIP-READY-01 (M4) — bell polling is `autoDispose`
// but the async* loop kept running as long as ANY widget listened.
// Add an onDispose latch so a cancellation actually breaks the loop
// on the next iteration (Riverpod alone won't propagate a Future
// cancellation into a `Future.delayed`). Result: when the user
// leaves HomeShell (backgrounded / signed out), polling stops on
// the next tick instead of continuing indefinitely.
// MARSOUD-MOBILE-COMPANY-SWITCHER-01 (2026-09-03) — bottom sheet
// listing every company on the session; tap → switchCompany +
// close the drawer + navigate to /home so the user lands somewhere
// safe after the tenant flips.
Future<void> _pickCompany(
    BuildContext context, WidgetRef ref, AuthSession session) async {
  await showModalBottomSheet<void>(
    context: context,
    backgroundColor: Colors.white,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    // MARSOUD-DEFAULT-LAST-COMPANY-01 (2026-12-19) — Consumer so
    // the star state repaints in place after setting the default.
    builder: (ctx) => Consumer(
      builder: (ctx, ref, _) {
        final live = ref.watch(authProvider).valueOrNull ?? session;
        return SafeArea(
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Padding(
                  padding: EdgeInsets.fromLTRB(20, 12, 20, 4),
                  child: Row(
                    children: [
                      Icon(Icons.business, color: BrandColors.navy900),
                      SizedBox(width: 10),
                      Text('اختر الشركة',
                          style: TextStyle(
                            color: BrandColors.navy900,
                            fontWeight: FontWeight.w800,
                            fontSize: 16,
                          )),
                    ],
                  ),
                ),
                const Padding(
                  padding: EdgeInsets.fromLTRB(20, 0, 20, 8),
                  child: Text(
                    'النجمة تعني شركتك الافتراضية: تفتح عليها عند '
                    'الدخول، ولو بدّلت لشركة تانية وقفلت هترجع '
                    'لآخر شركة كنت فيها.',
                    style: TextStyle(
                      color: BrandColors.slate500,
                      fontSize: 12,
                      height: 1.5,
                    ),
                  ),
                ),
                const Divider(height: 1),
                for (final c in live.companies)
                  ListTile(
                    leading: Icon(
                      c.id == live.activeCompanyId
                          ? Icons.check_circle
                          : Icons.circle_outlined,
                      color: c.id == live.activeCompanyId
                          ? BrandColors.emerald600
                          : BrandColors.slate400,
                    ),
                    title: Text(c.name,
                        style: const TextStyle(
                          color: BrandColors.navy900,
                          fontWeight: FontWeight.w700,
                        )),
                    subtitle: Text(
                        c.id == live.defaultCompanyId
                            ? '${c.roleLabelAr ?? roleLabelAr(c.role)} • شركتك الافتراضية'
                            : (c.roleLabelAr ?? roleLabelAr(c.role)),
                        style: const TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 11,
                        )),
                    trailing: IconButton(
                      icon: Icon(
                        c.id == live.defaultCompanyId
                            ? Icons.star
                            : Icons.star_border,
                        color: c.id == live.defaultCompanyId
                            ? const Color(0xFFF59E0B)
                            : BrandColors.slate400,
                      ),
                      tooltip: c.id == live.defaultCompanyId
                          ? 'هي شركتك الافتراضية — اضغط للإلغاء'
                          : 'اجعلها شركتي الافتراضية',
                      onPressed: () async {
                        final isDefault = c.id == live.defaultCompanyId;
                        final ok = await ref
                            .read(authProvider.notifier)
                            .setDefaultCompany(isDefault ? null : c.id);
                        if (!ctx.mounted) return;
                        ScaffoldMessenger.of(ctx).showSnackBar(
                          SnackBar(
                            content: Text(ok
                                ? (isDefault
                                    ? 'تم إلغاء الشركة الافتراضية'
                                    : '«${c.name}» بقت شركتك الافتراضية، تفتح عليها عند الدخول')
                                : 'تعذّر الحفظ الآن، جرّب تاني'),
                          ),
                        );
                      },
                    ),
                    onTap: () async {
                      Navigator.of(ctx).pop();
                      if (c.id == live.activeCompanyId) return;
                      await ref
                          .read(authProvider.notifier)
                          .switchCompany(c.id);
                      // Close the parent drawer + reset to home so
                      // any company-scoped list refetches cleanly.
                      if (context.mounted) {
                        Navigator.of(context).maybePop();
                        context.go('/home');
                      }
                    },
                  ),
              ],
            ),
          ),
        );
      },
    ),
  );
}

final unreadCountProvider = StreamProvider.autoDispose<int>((ref) async* {
  // أ1/ج2: bell moves on notifications-surface bumps (write /
  // push / changes poll / resume); 60s loop is only a fallback
  // while the changes endpoint rolls out.
  watchSurface(ref, Surface.notifications);
  final repo = ref.watch(myAccountRepoProvider);
  var cancelled = false;
  ref.onDispose(() {
    cancelled = true;
  });
  while (!cancelled) {
    try {
      yield await repo.unreadCount();
    } catch (_) {
      yield 0;
    }
    // Chunked sleep so cancellation is picked up within 5s instead
    // of the full 30s poll interval.
    for (var i = 0; i < 12 && !cancelled; i++) {
      await Future.delayed(const Duration(seconds: 5));
    }
  }
});

class _SideDrawer extends ConsumerWidget {
  final AuthSession session;
  final String currentPath;
  const _SideDrawer({
    required this.session,
    required this.currentPath,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // Item 14 — honest drawer: hide destinations the server
    // access map (role + plan) does not allow. While caps load,
    // personal destinations stay; gated ones appear when known.
    final caps = ref.watch(capabilitiesProvider).valueOrNull;
    bool visible(_DrawerLink l) {
      if (l.capKey == null) return true;
      if (caps == null) return false;
      if (l.capKey == 'crm') {
        return caps.can('leads') ||
            caps.can('customers') ||
            caps.can('whatsapp');
      }
      return caps.can(l.capKey!);
    }

    return Drawer(
      backgroundColor: Colors.white,
      child: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            // MARSOUD-MOBILE-SHELL-POLISH-01 (2026-09-17) — was a
            // dark navy gradient (navy900 → navy700). Feedback:
            // "خلي الباك جراوند اللي تحتها فاتحة". Switched to a
            // soft emerald-tinted white so the Marsoud logo reads
            // and the section separator with the list below feels
            // like one canvas, not a hard cut. Text colours
            // adjusted to navy900 for contrast on the light bg.
            Container(
              padding: const EdgeInsets.all(20),
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topRight,
                  end: Alignment.bottomLeft,
                  colors: [
                    BrandColors.emerald50,
                    Colors.white,
                  ],
                ),
                border: Border(
                  bottom: BorderSide(
                    color: BrandColors.slate200.withValues(alpha: 0.6),
                  ),
                ),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Container(
                        width: 44,
                        height: 44,
                        decoration: BoxDecoration(
                          color: Colors.white,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: BrandColors.emerald100),
                          boxShadow: [
                            BoxShadow(
                              color: BrandColors.emerald500
                                  .withValues(alpha: 0.15),
                              blurRadius: 8,
                              offset: const Offset(0, 2),
                            ),
                          ],
                        ),
                        alignment: Alignment.center,
                        child: ClipRRect(
                          borderRadius: BorderRadius.circular(8),
                          child: Image.asset(
                            'assets/images/logo.png',
                            width: 34,
                            height: 34,
                            fit: BoxFit.contain,
                            errorBuilder: (_, __, ___) => const Text(
                              'م',
                              style: TextStyle(
                                color: BrandColors.emerald700,
                                fontWeight: FontWeight.w800,
                                fontSize: 22,
                              ),
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(width: 12),
                      const Text(
                        'مرصود',
                        style: TextStyle(
                          color: BrandColors.navy900,
                          fontSize: 20,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 14),
                  Text(
                    session.user.name,
                    style: const TextStyle(
                      color: BrandColors.navy900,
                      fontSize: 13,
                      fontWeight: FontWeight.w700,
                    ),
                    overflow: TextOverflow.ellipsis,
                  ),
                  const SizedBox(height: 2),
                  // MARSOUD-MOBILE-COMPANY-SWITCHER-01 (2026-09-03)
                  // — was a static Text. If the user is on more
                  // than one company, tap opens a picker sheet.
                  Builder(builder: (ctx) {
                    final label = session.activeCompany?.name ?? '';
                    if (session.companies.length <= 1) {
                      return Text(label,
                          style: const TextStyle(
                            color: BrandColors.slate500,
                            fontSize: 11,
                          ));
                    }
                    return InkWell(
                      onTap: () => _pickCompany(ctx, ref, session),
                      borderRadius: BorderRadius.circular(6),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 6, vertical: 4),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Flexible(
                              child: Text(
                                label,
                                style: const TextStyle(
                                  color: BrandColors.slate700,
                                  fontSize: 11,
                                  fontWeight: FontWeight.w600,
                                ),
                                overflow: TextOverflow.ellipsis,
                              ),
                            ),
                            const SizedBox(width: 4),
                            const Icon(Icons.swap_horiz,
                                size: 14, color: BrandColors.slate500),
                          ],
                        ),
                      ),
                    );
                  }),
                ],
              ),
            ),
            const SizedBox(height: 8),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(10, 4, 10, 8),
                children: [
                  for (final group in _drawerGroups)
                    if (group.links.any(visible)) ...[
                      if (group.label != null)
                        Padding(
                          padding: const EdgeInsets.fromLTRB(8, 16, 8, 6),
                          child: Text(
                            group.label!,
                            style: const TextStyle(
                              color: BrandColors.slate400,
                              fontSize: 11.5,
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                        ),
                      for (final link in group.links.where(visible))
                        _DrawerItem(
                          link: link,
                          active: currentPath == link.route,
                          onTap: () {
                            Navigator.of(context).pop();
                            context.go(link.route);
                          },
                        ),
                    ],
                  // MARSOUD-MOBILE-REALTIME-01 (ب9, Abdelhamid
                  // 2026-12-18) — logout is a normal scrollable
                  // item at the end of the list (not pinned),
                  // and the Manasety footer is the very last
                  // item under it, reached by scrolling.
                  const Divider(height: 1),
                  ListTile(
                    leading:
                        const Icon(Icons.logout, color: BrandColors.slate500),
                    title: const Text('تسجيل الخروج',
                        style: TextStyle(
                          color: BrandColors.slate700,
                          fontWeight: FontWeight.w600,
                        )),
                    onTap: () async {
                      Navigator.of(context).pop();
                      // MARSOUD-MOBILE-LOGOUT-HANG-01 (2026-09-02) — was
                      // `await pushService.onLogout()` before `authProvider
                      // .clear()`. That call chains through
                      // FirebaseMessaging.instance.getToken(), which on
                      // some devices (no Google Play Services, offline,
                      // FCM registration hiccup) hangs for 30-60s or
                      // longer — from the user's POV "signout doesn't
                      // work". Fix: give FCM cleanup 3 seconds max, then
                      // clear the local session regardless. The server-
                      // side FCM token stays orphaned for at most a day
                      // (its next scheduled cleanup) — a tolerable trade
                      // for a signout that always feels instant.
                      unawaited(
                        ref
                            .read(pushServiceProvider)
                            .onLogout()
                            .timeout(const Duration(seconds: 3),
                                onTimeout: () {})
                            .catchError((_) {}),
                      );
                      await ref.read(authProvider.notifier).clear();
                    },
                  ),

                  const DeveloperFooter(),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _DrawerItem extends StatelessWidget {
  final _DrawerLink link;
  final bool active;
  final VoidCallback onTap;
  // MARSOUD-MOBILE-SHELL-POLISH-01 (2026-09-17) — the same widget
  // renders both top-level shell links and the nested children
  // inside an expander section (طلباتي under حسابي, أرشيفي under
  // المهام).  `dense: true` shrinks the vertical padding so nested
  // children look like siblings, not a duplicate top-level list.
  const _DrawerItem({
    required this.link,
    required this.active,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    // Matches base.html `.nav-link.active` — mint tint + right emerald
    // border + emerald text.
    return Container(
      margin: EdgeInsets.symmetric(horizontal: 2, vertical: 2),
      decoration: BoxDecoration(
        color: active ? BrandColors.emerald50 : Colors.transparent,
        borderRadius: BorderRadius.circular(10),
        border: active
            ? const Border(
                right: BorderSide(color: BrandColors.emerald500, width: 3),
              )
            : null,
      ),
      child: Material(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: onTap,
          child: Padding(
            padding: EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            child: Row(
              children: [
                Container(
                  width: 34,
                  height: 34,
                  decoration: BoxDecoration(
                    color:
                        active ? BrandColors.emerald100 : BrandColors.slate50,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Icon(link.icon,
                      size: 19,
                      color: active
                          ? BrandColors.emerald700
                          : BrandColors.slate500),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Text(
                    link.label,
                    style: TextStyle(
                      color: active
                          ? BrandColors.emerald700
                          : BrandColors.slate700,
                      fontWeight: active ? FontWeight.w800 : FontWeight.w600,
                      fontSize: 14,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
