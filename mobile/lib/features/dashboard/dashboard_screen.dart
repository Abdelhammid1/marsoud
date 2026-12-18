// MARSOUD-MOBILE-DASHBOARD-01 (2026-09-17) — Batch 3 tail: landing
// screen with KPI tiles + quick actions.  Users kept saying the
// old landing (My Account) buried the two questions they actually
// open the app to answer: "what do I owe today?" and "what came
// in overnight?".  This screen leads with the answers.
//
// Data sources are all existing endpoints — the dashboard is a
// read-only composite view, so nothing new lands on the wire.
// The BottomNavigationBar (see home_shell.dart) uses / as its
// canonical route; /dashboard is the alias so the intent is
// obvious from the URL.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/capabilities.dart';
import '../../data/mobile_extras_repository.dart';
import '../../data/my_account_repository.dart';
import '../../data/realtime.dart';
import '../../data/realtime_surfaces.dart';
import '../../utils/format.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';
import '../home/home_shell.dart' show unreadCountProvider;

// MERGE INTEGRATION (2026-12-18, plan د2/ب3) — the dashboard
// now loads from the aggregated GET /api/v1/home (capabilities/
// badges + «يومي» with real SQL counts + meetings_week + change
// cursor) in ONE round trip, cached for instant SWR paint.
// Fallback for an older server without /home: the previous two
// requests in parallel, synthesised into the same shape — the
// screen below never knows which path served it. Live badges
// from the payload override «المزيد» counts immediately.
final _homeProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
  ref.keepAliveFor();
  watchSurface(ref, Surface.myDay);
  watchSurface(ref, Surface.meetings);
  final repo = ref.watch(myAccountRepoProvider);
  final extras = ref.watch(mobileExtrasRepoProvider);
  try {
    final home = await repo.home();
    final badges = home['badges'];
    if (badges is Map) {
      ref.read(surfaceProvider.notifier).setBadges({
        for (final e in badges.entries)
          e.key.toString(): (e.value as num?)?.toInt() ?? 0,
      });
    }
    return home;
  } on ApiException catch (e) {
    if (e.status != 404 && e.status != 501) rethrow;
    final results = await Future.wait([
      repo.myDay(),
      extras.meetings(days: 7),
    ]);
    return {
      'my_day': results[0],
      'meetings_week': results[1]['meetings'] ?? const [],
      if (results[0]['_offline'] != null)
        '_offline': results[0]['_offline'],
    };
  }
});

class DashboardScreen extends ConsumerStatefulWidget {
  const DashboardScreen({super.key});
  @override
  ConsumerState<DashboardScreen> createState() =>
      _DashboardState();
}

class _DashboardState extends ConsumerState<DashboardScreen> {
  void Function()? _unlisten;

  @override
  void initState() {
    super.initState();
    // أ5/ب3 — writes elsewhere bump myDay/badges; home refreshes
    // then instead of polling. The bus and the central layer
    // are bridged, so this and watchSurface agree on one bump.
    _unlisten = SurfaceBus.instance.listen(Surfaces.myDay, () {
      if (!mounted) return;
      ref.invalidate(_homeProvider);
    });
  }

  @override
  void dispose() {
    _unlisten?.call();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // ب4 — select() so the 30s unread poll / session stream do
    // not rebuild the whole home when nothing visible changed.
    final firstName = ref.watch(authProvider.select(
        (a) => a.valueOrNull?.user.name.split(' ').first ?? ''));
    // Item 14 — home hides modules/actions the role+plan
    // cannot open (server access map), same as drawer/More.
    final caps = ref.watch(capabilitiesProvider).valueOrNull;
    bool can(String k) => caps?.can(k) ?? false;
    final homeAsync = ref.watch(_homeProvider);
    final myDayAsync = homeAsync.whenData((h) =>
        (h['my_day'] as Map?)?.cast<String, dynamic>() ??
        const <String, dynamic>{});
    final meetingsAsync = homeAsync.whenData((h) =>
        <String, dynamic>{'meetings': h['meetings_week'] ?? const []});
    final unread = ref.watch(unreadCountProvider
        .select((a) => a.valueOrNull ?? 0));
    final sections = (myDayAsync.valueOrNull?['sections'] as List?)
            ?.cast<Map<String, dynamic>>() ??
        const <Map<String, dynamic>>[];
    int countOf(String key) {
      for (final sec in sections) {
        if (sec['key'] == key) {
          return (sec['count'] as num?)?.toInt() ?? 0;
        }
      }
      return 0;
    }

    return RefreshIndicator(
      color: BrandColors.emerald600,
      onRefresh: () async {
        ref.invalidate(_homeProvider);
        ref.invalidate(unreadCountProvider);
      },
      child: ListView(
        key: const PageStorageKey('dashboard-list'),
        padding: const EdgeInsets.fromLTRB(12, 12, 12, 24),
        children: [
          // Greeting
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Text(
              'أهلاً، $firstName ',
              style: const TextStyle(
                fontSize: 18,
                fontWeight: FontWeight.w800,
                color: BrandColors.navy900,
              ),
            ),
          ),
          const SizedBox(height: 8),
          RefreshingBar(visible: myDayAsync.isLoading),
          Builder(builder: (context) {
            final stamp = cacheStampOf(homeAsync.valueOrNull);
            return LastUpdatedStamp(
                savedAt: stamp.$1, cached: stamp.$2);
          }),
          if (ref.watch(
              surfaceProvider.select((s) => s.hasNew(Surface.myDay))))
            NewDataChip(
                onTap: () => ref
                    .read(surfaceProvider.notifier)
                    .bump([Surface.myDay])),
          if ((myDayAsync.hasError && sections.isEmpty) ||
              meetingsAsync.hasError) ...[
            ErrorCard(
              error: myDayAsync.error ?? meetingsAsync.error,
              onRetry: () {
                ref.invalidate(_homeProvider);
                ref.invalidate(unreadCountProvider);
              },
            ),
            const SizedBox(height: 12),
          ],
          // ── يومي ── most urgent first, every row opens
          // its real place.
          const _SectionHeader(text: 'يومي'),
          const SizedBox(height: 8),
          if (myDayAsync.isLoading && sections.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 12),
              child: SkeletonList(rows: 2),
            )
          else if (sections.every(
              (sec) => ((sec['count'] as num?)?.toInt() ?? 0) == 0))
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: Colors.white,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: BrandColors.slate200),
              ),
              child: const Text(
                'يومك فاضي — ما فيش متأخر ولا متابعات ولا موافقات تنتظرك.',
                style: TextStyle(
                    color: BrandColors.slate500, fontSize: 12.5),
              ),
            )
          else
            for (final sec in sections)
              if (((sec['count'] as num?)?.toInt() ?? 0) > 0)
                _MyDaySection(section: sec),
          const SizedBox(height: 16),

          // KPI grid — 2×2
          GridView.count(
            crossAxisCount: 2,
            crossAxisSpacing: 10,
            mainAxisSpacing: 10,
            childAspectRatio: 1.5,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            children: [
              _KpiTile(
                icon: Icons.check_circle_outline,
                label: 'مهام متأخرة',
                value: myDayAsync.isLoading && sections.isEmpty
                    ? '…'
                    : '${countOf('overdue_tasks') + countOf('due_today_tasks')}',
                accent: BrandColors.emerald600,
                onTap: () => context.go('/tasks'),
              ),
              if (can('leads'))
              _KpiTile(
                icon: Icons.track_changes_outlined,
                label: 'متابعات اليوم',
                value: myDayAsync.isLoading && sections.isEmpty
                    ? '…'
                    : '${countOf('followups_missed') + countOf('followups_today')}',
                accent: BrandColors.blue600,
                onTap: () => context.go('/leads'),
              ),
              if (can('approvals'))
              _KpiTile(
                icon: Icons.calendar_month_outlined,
                label: 'موافقات تنتظرك',
                value: myDayAsync.isLoading && sections.isEmpty
                    ? '…'
                    : '${countOf('approvals_waiting')}',
                accent: BrandColors.navy700,
                onTap: () => context.go('/approvals'),
              ),
              _KpiTile(
                icon: Icons.notifications_none,
                label: 'إشعارات لم تُقرأ',
                value: unread.toString(),
                accent: BrandColors.red700,
                onTap: () => context.go('/notifications'),
              ),
            ],
          ),

          const SizedBox(height: 20),
          const _SectionHeader(text: 'شركتك'),
          const SizedBox(height: 8),
          // MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 18) —
          // module cards side by side in a grid, not a long list.
          GridView.count(
            crossAxisCount: 2,
            crossAxisSpacing: 10,
            mainAxisSpacing: 10,
            childAspectRatio: 1.18,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            children: [
              if (can('leads') || can('customers') || can('whatsapp'))
              _ModuleTile(
                icon: Icons.people_outline,
                title: 'علاقات العملاء CRM',
                subtitle: 'محتملون وعملاء ومتابعات',
                accent: BrandColors.blue600,
                onTap: () => context.go('/crm'),
              ),
              if (can('whatsapp'))
              _ModuleTile(
                icon: Icons.chat_bubble_outline,
                title: 'واتساب الأعمال',
                subtitle: 'محادثات عملائك وحالتها',
                accent: BrandColors.emerald600,
                onTap: () => context.go('/whatsapp'),
              ),
              if (can('contracts'))
              _ModuleTile(
                icon: Icons.description_outlined,
                title: 'العقود والمشاريع',
                subtitle: 'سبرنتات وقبول ودفعات',
                accent: BrandColors.navy700,
                onTap: () => context.go('/contracts'),
              ),
              if (can('invoices'))
              _ModuleTile(
                icon: Icons.receipt_long_outlined,
                title: 'الفواتير والتحصيل',
                subtitle: 'فواتير وذمم عملاء',
                accent: BrandColors.emerald700,
                onTap: () => context.go('/invoices'),
              ),
              _ModuleTile(
                icon: Icons.grid_view_outlined,
                title: 'كل وحدات مرصود',
                subtitle: 'تقارير وخزينة ومخزون ووكلاء',
                accent: BrandColors.blue700,
                onTap: () => context.go('/more'),
              ),
            ],
          ),
          const SizedBox(height: 20),
          const _SectionHeader(text: 'إجراءات سريعة'),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              _QuickAction(
                icon: Icons.add,
                label: 'مهمة جديدة',
                onTap: () => context.push('/tasks/new'),
              ),
              if (can('leads'))
              _QuickAction(
                icon: Icons.track_changes_outlined,
                label: 'عميل محتمل جديد',
                onTap: () => context.push('/leads?new=1'),
              ),
              _QuickAction(
                icon: Icons.calendar_month_outlined,
                label: 'اجتماعاتي',
                onTap: () => context.go('/meetings'),
              ),
              _QuickAction(
                icon: Icons.person_outline,
                label: 'حسابي',
                onTap: () => context.go('/home'),
              ),
            ],
          ),

          const SizedBox(height: 20),
          const _SectionHeader(text: 'قادم الأسبوع'),
          const SizedBox(height: 8),
          meetingsAsync.when(
            loading: () => const Padding(
              padding: EdgeInsets.symmetric(vertical: 20),
              child: Center(child: CircularProgressIndicator()),
            ),
            error: (e, _) => ErrorCard(
              error: e,
              onRetry: () => ref.invalidate(_homeProvider),
            ),
            data: (m) {
              final meetings =
                  (m['meetings'] as List?)?.cast<Map<String, dynamic>>() ??
                      const [];
              if (meetings.isEmpty) {
                return Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: BrandColors.slate200),
                  ),
                  child: const Text(
                    'ما فيش اجتماعات مجدولة في الأسبوع الجاي.',
                    style: TextStyle(
                      color: BrandColors.slate500,
                      fontSize: 12.5,
                    ),
                  ),
                );
              }
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (final mt in meetings.take(5))
                    _UpcomingRow(meeting: mt),
                ],
              );
            },
          ),
                  ],
      ),
    );
  }
}

class _KpiTile extends StatelessWidget {
  final IconData icon;
  final String label;
  final String value;
  final Color accent;
  final VoidCallback onTap;
  const _KpiTile({
    required this.icon,
    required this.label,
    required this.value,
    required this.accent,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(12),
      elevation: 0,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            border: Border.all(color: BrandColors.slate200),
            borderRadius: BorderRadius.circular(12),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Row(
                children: [
                  Icon(icon, size: 20, color: BrandColors.emerald700),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      label,
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: BrandColors.slate500,
                        fontWeight: FontWeight.w600,
                      ),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                ],
              ),
              Align(
                alignment: Alignment.centerRight,
                child: Text(
                  value,
                  style: TextStyle(
                    fontSize: 26,
                    fontWeight: FontWeight.w800,
                    color: accent,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _QuickAction extends StatelessWidget {
  final IconData icon;
  final String label;
  final VoidCallback onTap;
  const _QuickAction({
    required this.icon,
    required this.label,
    required this.onTap,
  });
  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(999),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: BrandColors.emerald50,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: BrandColors.emerald100),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 15, color: BrandColors.emerald700),
            const SizedBox(width: 6),
            Text(
              label,
              style: const TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                color: BrandColors.emerald700,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _SectionHeader extends StatelessWidget {
  final String text;
  const _SectionHeader({required this.text});
  @override
  Widget build(BuildContext context) {
    return Text(
      text,
      style: const TextStyle(
        fontSize: 13,
        fontWeight: FontWeight.w800,
        color: BrandColors.navy900,
      ),
    );
  }
}

class _UpcomingRow extends StatelessWidget {
  final Map<String, dynamic> meeting;
  const _UpcomingRow({required this.meeting});
  @override
  Widget build(BuildContext context) {
    final title = (meeting['title'] ?? '').toString();
    final when = relativeDateAr(meeting['starts_at']);
    final source = (meeting['source'] ?? '').toString();
    final icon = source == 'lead_activity' ? Icons.track_changes_outlined : Icons.calendar_month_outlined;
    return InkWell(
      onTap: () => context.go('/meetings'),
      borderRadius: BorderRadius.circular(10),
      child: Container(
      margin: const EdgeInsets.only(bottom: 6),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Row(
        children: [
          Icon(icon, size: 18, color: BrandColors.emerald700),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                    color: BrandColors.navy900,
                  ),
                ),
                Text(
                  when,
                  style: const TextStyle(
                    fontFamily: 'Rubik',
                    fontSize: 11,
                    color: BrandColors.slate500,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
      ),
    );
  }
}

/// MARSOUD-MOBILE-TRIAL-FIXES-01 (item 18) — compact grid tile for
/// a company module: tinted icon, title, one-line subtitle.
class _ModuleTile extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;
  final Color accent;
  final VoidCallback onTap;
  const _ModuleTile({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.accent,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(18),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(18),
        child: Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: BrandColors.slate200),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Container(
                width: 42,
                height: 42,
                decoration: BoxDecoration(
                  color: accent.withValues(alpha: 0.10),
                  borderRadius: BorderRadius.circular(13),
                ),
                child: Icon(icon, color: accent, size: 22),
              ),
              const SizedBox(height: 10),
              Text(title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 14,
                    fontWeight: FontWeight.w800,
                  )),
              const SizedBox(height: 2),
              Text(subtitle,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 11.5,
                    height: 1.35,
                  )),
            ],
          ),
        ),
      ),
    );
  }
}

/// MARSOUD-MOBILE-UX18-01 (item 3) — one «يومي» section:
/// header with the real count (tap opens the list) + up to
/// five rows, each opening its real place.
class _MyDaySection extends StatelessWidget {
  final Map<String, dynamic> section;
  const _MyDaySection({required this.section});

  @override
  Widget build(BuildContext context) {
    final count = (section['count'] as num?)?.toInt() ?? 0;
    final urgent = section['key'] == 'overdue_tasks' ||
        section['key'] == 'followups_missed';
    final items = (section['items'] as List?)
            ?.cast<Map<String, dynamic>>() ??
        const <Map<String, dynamic>>[];
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
            color: urgent
                ? BrandColors.red700.withValues(alpha: 0.35)
                : BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          InkWell(
            onTap: () => context.go('${section['route']}'),
            borderRadius:
                const BorderRadius.vertical(top: Radius.circular(12)),
            child: Padding(
              padding: const EdgeInsets.fromLTRB(14, 12, 14, 8),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      textOr(section['label_ar'], 'اليوم'),
                      style: TextStyle(
                        fontWeight: FontWeight.w800,
                        fontSize: 13.5,
                        color: urgent
                            ? BrandColors.red700
                            : BrandColors.navy900,
                      ),
                    ),
                  ),
                  Container(
                    padding: const EdgeInsets.symmetric(
                        horizontal: 9, vertical: 2),
                    decoration: BoxDecoration(
                      color: urgent
                          ? BrandColors.red50
                          : BrandColors.emerald50,
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text('$count',
                        style: TextStyle(
                            fontWeight: FontWeight.w800,
                            fontSize: 12,
                            color: urgent
                                ? BrandColors.red700
                                : BrandColors.emerald700)),
                  ),
                ],
              ),
            ),
          ),
          for (final item in items)
            ListTile(
              dense: true,
              title: Text(textOr(item['title'], 'عنصر'),
                  maxLines: 1, overflow: TextOverflow.ellipsis),
              subtitle: hasText(item['subtitle'])
                  ? Text(textOr(item['subtitle'], ''),
                      maxLines: 1, overflow: TextOverflow.ellipsis)
                  : null,
              trailing: const Icon(Icons.chevron_left, size: 18),
              onTap: () => context.push('${item['route']}'),
            ),
          if (count > items.length)
            TextButton(
              onPressed: () => context.go('${section['route']}'),
              child: Text('عرض الكل ($count)'),
            ),
        ],
      ),
    );
  }
}
