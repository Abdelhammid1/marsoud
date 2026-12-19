// MARSOUD-MOBILE-FLUTTER — routing with an auth guard.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../data/auth_state.dart';
import '../data/biometric_service.dart';
import '../features/activity/activity_screen.dart';
import '../features/archive/archive_screen.dart';
import '../features/attendance/attendance_screen.dart';
import '../features/auth/lock_screen.dart';
import '../features/auth/login_screen.dart';
import '../features/custody/custody_screen.dart';
import '../features/daily_reports/daily_report_detail_screen.dart';
import '../features/daily_reports/daily_reports_screen.dart';
import '../features/company/company_screens.dart';
import '../features/agents/agents_screen.dart';
import '../features/approvals/approvals_screen.dart';
import '../features/contracts/contracts_screen.dart';
import '../features/dashboard/dashboard_screen.dart';
import '../features/files/files_screen.dart';
import '../features/home/home_shell.dart';
import '../features/invoices/invoices_screen.dart';
import '../features/invoices/invoice_new_screen.dart';
import '../features/items/items_screen.dart';
// MARSOUD-MOBILE-TKT-01 (2026-08-18) — three new modules.
import '../features/leads/lead_detail_screen.dart';
import '../features/leads/leads_screen.dart';
import '../features/meetings/meetings_screen.dart';
import '../features/my_account/my_account_screen.dart';
import '../features/notifications/notifications_screen.dart';
import '../features/notifications/push_preferences_screen.dart';
import '../features/projects/project_detail_screen.dart';
import '../features/projects/projects_screen.dart';
import '../features/reports/reports_screen.dart';
import '../features/search/search_screen.dart';
import '../features/requests/requests_screen.dart';
import '../features/schedule/schedule_screen.dart';
import '../features/splash/splash_screen.dart';
import '../features/support/support_screen.dart';
import '../features/whatsapp/whatsapp_screen.dart';
import '../features/tasks/task_detail_screen.dart';
import '../features/tasks/task_new_screen.dart';
import '../features/tasks/tasks_screen.dart';
// MARSOUD-MOBILE-FOUNDATION-CRM-01 — design preview removed from
// the user-facing app; features_new/ is not routed anymore.

// MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 1) — a route id
// must never crash the app: notification/push links may carry a
// web hid (e.g. /tasks/3XvoHd9k). Non-numeric ids resolve to -1 and
// the detail screen shows its Arabic "not found" state instead of
// a FormatException red screen. (Backend now also emits numeric
// mobile links; this is the belt-and-braces guard.)
int _routeId(GoRouterState state) =>
    int.tryParse(state.pathParameters['id'] ?? '') ?? -1;

final routerProvider = Provider<GoRouter>((ref) {
  final auth = ref.watch(authProvider);
  return GoRouter(
    initialLocation: '/splash',
    debugLogDiagnostics: false,
    refreshListenable: _AuthChangeNotifier(ref),
    redirect: (context, state) {
      final loc = state.matchedLocation;
      final session = auth.valueOrNull;
      final loading = auth.isLoading;
      if (loading) return loc == '/splash' ? null : '/splash';
      final loggedIn = session != null;
      final onAuthPage = loc == '/login';
      if (!loggedIn) return onAuthPage ? null : '/login';
      if (loggedIn && (loc == '/login' || loc == '/splash')) {
        // MARSOUD-MOBILE-DASHBOARD-01 (2026-09-17) — the landing
        // screen after login is now /dashboard (KPI tiles +
        // quick actions), not the old /home (which was My Account
        // and is still reachable from the drawer + dashboard).
        return '/dashboard';
      }
      // MARSOUD-MOBILE-BIOMETRIC-01 (2026-09-17) — if biometric is
      // on for this session AND the user hasn't unlocked it yet
      // this app run → send them to the lock screen. The
      // biometricLockedProvider is set by SplashScreen on boot
      // (from shared_preferences) and cleared by LockScreen on a
      // successful OS-auth prompt.  /lock never redirects to itself,
      // and /login stays reachable so "logout and log in with
      // password" is always an option.
      final locked = ref.read(biometricLockedProvider);
      if (locked && loc != '/lock' && loc != '/login') {
        return '/lock';
      }
      if (!locked && loc == '/lock') {
        return '/dashboard';
      }
      return null;
    },
    routes: [
      GoRoute(path: '/splash', builder: (_, __) => const SplashScreen()),
      GoRoute(path: '/login', builder: (_, __) => const LoginScreen()),
      // MARSOUD-MOBILE-BIOMETRIC-01 (2026-09-17) — biometric gate.
      // Sits OUTSIDE the ShellRoute so it doesn't get the drawer /
      // top-bar chrome — the user is locked out until they auth.
      GoRoute(path: '/lock', builder: (_, __) => const LockScreen()),
      // MARSOUD-MOBILE-REALTIME-01 (ب1) — StatefulShellRoute:
      // the five bottom-bar tabs keep their screen, search,
      // filter and scroll state alive across switches (indexed
      // stack), with short-grace live providers + background
      // refresh on surface bumps. Non-tab screens keep the same
      // shell chrome via HomeShell below and stay push/pop.
      StatefulShellRoute.indexedStack(
        builder: (context, state, navigationShell) => HomeShell(
          navigationShell: navigationShell,
          child: navigationShell,
        ),
        branches: [
          StatefulShellBranch(routes: [
            GoRoute(
                path: '/dashboard',
                builder: (_, __) => const DashboardScreen()),
          ]),
          StatefulShellBranch(routes: [
            GoRoute(
                path: '/whatsapp', builder: (_, __) => const WhatsAppScreen()),
            GoRoute(
              path: '/whatsapp/:id',
              builder: (context, state) => WhatsAppConversationScreen(
                conversationId: _routeId(state),
              ),
            ),
          ]),
          StatefulShellBranch(routes: [
            GoRoute(
                path: '/contracts',
                builder: (_, __) => const ContractsScreen()),
            GoRoute(
              path: '/contracts/:id',
              builder: (context, state) => ContractDetailScreen(
                contractId: _routeId(state),
              ),
            ),
          ]),
          StatefulShellBranch(routes: [
            GoRoute(
              path: '/invoices',
              builder: (context, state) => InvoicesScreen(
                customerId: int.tryParse(
                    state.uri.queryParameters['customer_id'] ?? ''),
              ),
            ),
            GoRoute(
              path: '/invoices/new',
              builder: (context, state) => InvoiceNewScreen(
                initialCustomerId: int.tryParse(
                    state.uri.queryParameters['customer_id'] ?? ''),
              ),
            ),
            GoRoute(
              path: '/invoices/:id/edit',
              builder: (context, state) => InvoiceNewScreen(
                editInvoiceId: _routeId(state),
              ),
            ),
            GoRoute(
              path: '/invoices/:id',
              builder: (context, state) => InvoiceDetailScreen(
                invoiceId: _routeId(state),
              ),
            ),
          ]),
          StatefulShellBranch(routes: [
            GoRoute(path: '/more', builder: (_, __) => const MoreScreen()),
          ]),
        ],
      ),
      GoRoute(
          path: '/crm',
          builder: (_, __) => HomeShell(child: const CrmScreen())),
      GoRoute(
          path: '/customers',
          builder: (_, __) => HomeShell(child: const CustomersScreen())),
      GoRoute(
          path: '/customers/:id',
          builder: (context, state) => HomeShell(
                child: CustomerDetailScreen(
                  customerId: _routeId(state),
                ),
              )),
      GoRoute(
          path: '/approvals',
          builder: (_, __) => HomeShell(child: const ApprovalsScreen())),
      GoRoute(
          path: '/approvals/:type/:id',
          builder: (context, state) => HomeShell(
                child: ApprovalDetailScreen(
                  type: state.pathParameters['type']!,
                  approvalId: _routeId(state),
                ),
              )),
      GoRoute(
          path: '/reports',
          builder: (_, __) => HomeShell(child: const ReportsScreen())),
      GoRoute(
          path: '/reports/:section/items',
          builder: (context, state) => HomeShell(
                child: ReportItemsScreen(
                  section: state.pathParameters['section']!,
                  title: state.uri.queryParameters['title'] ?? 'التقارير',
                  period: state.uri.queryParameters['period'] ?? 'month',
                  kind: state.uri.queryParameters['kind'],
                  from: state.uri.queryParameters['from'],
                  to: state.uri.queryParameters['to'],
                ),
              )),
      GoRoute(
          path: '/agents',
          builder: (_, __) => HomeShell(child: const AgentsScreen())),
      GoRoute(
          path: '/agents/:key',
          builder: (context, state) => HomeShell(
                child: AgentChatScreen(
                  agentKey: state.pathParameters['key']!,
                ),
              )),
      GoRoute(
          path: '/search',
          builder: (_, __) => HomeShell(child: const SearchScreen())),
      GoRoute(
          path: '/module/:key',
          builder: (context, state) => HomeShell(
                child: ModuleScreen(
                  moduleKey: state.pathParameters['key']!,
                ),
              )),
      GoRoute(
          path: '/home',
          builder: (_, __) => HomeShell(child: const MyAccountScreen())),
      GoRoute(
          path: '/attendance',
          builder: (_, __) => HomeShell(child: const AttendanceScreen())),
      GoRoute(
          path: '/notifications',
          builder: (_, __) => HomeShell(child: const NotificationsScreen())),
      GoRoute(
          path: '/push-preferences',
          builder: (_, __) =>
              HomeShell(child: const PushPreferencesScreen())),
      GoRoute(
          path: '/daily-reports',
          builder: (_, __) => HomeShell(child: const DailyReportsScreen())),
      GoRoute(
          path: '/daily-reports/:id',
          builder: (context, state) => HomeShell(
                child: DailyReportDetailScreen(
                  reportId: _routeId(state),
                ),
              )),
      GoRoute(
          path: '/archive',
          builder: (_, __) => HomeShell(child: const ArchiveScreen())),
      GoRoute(
          path: '/custody',
          builder: (_, __) => HomeShell(child: const CustodyScreen())),
      GoRoute(
          path: '/items',
          builder: (_, __) => HomeShell(child: const ItemsScreen())),
      GoRoute(
          path: '/files',
          builder: (_, __) => HomeShell(child: const FilesScreen())),
      GoRoute(
          path: '/support',
          builder: (_, __) => HomeShell(child: const SupportScreen())),
      GoRoute(
          path: '/activity',
          builder: (_, __) => HomeShell(child: const ActivityScreen())),
      GoRoute(
          path: '/tasks',
          builder: (_, __) => HomeShell(child: const TasksScreen())),
      GoRoute(
          path: '/tasks/new',
          builder: (context, state) => HomeShell(
                child: TaskNewScreen(
                  copyFromId: int.tryParse(
                      state.uri.queryParameters['copy_from'] ?? ''),
                ),
              )),
      GoRoute(
          path: '/tasks/:id',
          builder: (context, state) => HomeShell(
                child: TaskDetailScreen(
                  taskId: _routeId(state),
                  companyId: int.tryParse(
                      state.uri.queryParameters['company_id'] ?? ''),
                ),
              )),
      GoRoute(
          path: '/projects',
          builder: (_, __) => HomeShell(child: const ProjectsScreen())),
      GoRoute(
          path: '/projects/:id',
          builder: (context, state) => HomeShell(
                child: ProjectDetailScreen(
                  projectId: _routeId(state),
                ),
              )),
      GoRoute(
          path: '/leads',
          builder: (context, state) => HomeShell(
                child: LeadsScreen(
                  openCreate: state.uri.queryParameters['new'] == '1',
                ),
              )),
      GoRoute(
          path: '/leads/:id',
          builder: (context, state) => HomeShell(
                child: LeadDetailScreen(
                  leadId: _routeId(state),
                ),
              )),
      GoRoute(
          path: '/meetings',
          builder: (_, __) => HomeShell(child: const MeetingsScreen())),
      GoRoute(
          path: '/schedule',
          builder: (_, __) => HomeShell(child: const ScheduleScreen())),
      GoRoute(
          path: '/requests',
          builder: (_, __) => HomeShell(child: const RequestsScreen())),
    ],
  );
});

class _AuthChangeNotifier extends ChangeNotifier {
  _AuthChangeNotifier(Ref ref) {
    ref.listen(authProvider, (_, __) => notifyListeners());
  }
}
