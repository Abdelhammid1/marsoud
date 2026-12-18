// MARSOUD-MOBILE-FLUTTER — تقاريري اليومية (mirrors portal_emp/daily_reports_list.html).
// MARSOUD-MOBILE-REALTIME-SCREENS-01 (Abdelhamid 2026-12-18) —
// diagnosis of «التقارير اليومية فيها مشكلة»: (1) an owner/admin
// with no Employee row in the active company got a bare 404
// «العنصر غير موجود» + retry loop; now a guided explanation.
// (2) the list fetched every report ever (.all(), now bounded)
// and built every row at once; now a lazy builder + skeleton.
// (3) submitting chained notes+submit+refetch; now one request
// merged locally, and this list reflects it via the surface bump.
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../utils/format.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

final _reportsProvider = FutureProvider.autoDispose<Map<String, dynamic>>(
    (ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.dailyReports);
  return ref.watch(myAccountRepoProvider).dailyReports();
});

class DailyReportsScreen extends ConsumerStatefulWidget {
  const DailyReportsScreen({super.key});
  @override
  ConsumerState<DailyReportsScreen> createState() =>
      _DailyReportsState();
}

class _DailyReportsState extends ConsumerState<DailyReportsScreen> {
  final Map<Object?, Map<String, dynamic>> _overlay = {};
  void Function()? _unlisten;

  @override
  void initState() {
    super.initState();
    _unlisten =
        SurfaceBus.instance.listen(Surfaces.dailyReports, () {
      if (!mounted) return;
      final report = (SurfaceBus.instance
              .lastDetail(Surfaces.dailyReports)?['report'] as Map?)
          ?.cast<String, dynamic>();
      if (report != null) {
        setState(() => _overlay[report['id']] = report);
      }
    });
  }

  @override
  void dispose() {
    _unlisten?.call();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_reportsProvider);
    return async.when(
      loading: () => const SkeletonList(rows: 5),
      error: (e, _) {
        final noEmployee = e is ApiException &&
            e.status == 404 &&
            e.message == 'no_employee_record';
        return ListView(
          padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
          children: [
            if (noEmployee)
              SectionCard(
                icon: Icons.badge_outlined,
                title: 'لا يوجد سجل موظف لك في هذه الشركة',
                subtitle:
                    'التقارير اليومية تُبنى من نشاط سجل الموظف. '
                    'حسابك الحالي مالك/مدير بلا سجل موظف هنا، '
                    'فلا توجد تقارير لعرضها.',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Text(
                      'بدّل الشركة من اسمها في الأعلى إن كان سجلّك '
                      'في شركة أخرى، أو اطلب من إدارة الشركة '
                      'إنشاء سجل موظف لحسابك.',
                      style: TextStyle(height: 1.7, fontSize: 12.5),
                    ),
                    const SizedBox(height: 12),
                    ModuleCard(
                      icon: Icons.person_outline,
                      title: 'حسابي',
                      subtitle: 'بياناتك وشركتك الحالية',
                      onTap: () => context.go('/home'),
                    ),
                  ],
                ),
              )
            else
              ErrorCard(
                error: e,
                onRetry: () => ref.invalidate(_reportsProvider),
              ),
          ],
        );
      },
      data: (data) {
        // Merge integration: the backend now answers a guided
        // empty list (has_employee_record=false + message_ar)
        // instead of the old 404; show that guidance, and keep
        // the 404 branch above for older servers.
        if (data['has_employee_record'] == false) {
          return ListView(
            padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
            children: [
              SectionCard(
                icon: Icons.badge_outlined,
                title: 'لا يوجد سجل موظف لك في هذه الشركة',
                subtitle: (data['message_ar'] ?? '').toString(),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Text(
                      'بدّل الشركة من اسمها في الأعلى إن كان سجلّك '
                      'في شركة أخرى، أو اطلب من إدارة الشركة '
                      'إنشاء سجل موظف لحسابك.',
                      style: TextStyle(height: 1.7, fontSize: 12.5),
                    ),
                    const SizedBox(height: 12),
                    ModuleCard(
                      icon: Icons.person_outline,
                      title: 'حسابي',
                      subtitle: 'بياناتك وشركتك الحالية',
                      onTap: () => context.go('/home'),
                    ),
                  ],
                ),
              ),
            ],
          );
        }
        final base = (data['reports'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const <Map<String, dynamic>>[];
        final reports = base
            .map((r) => {...r, ...?_overlay[r['id']]})
            .toList();
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async => ref.invalidate(_reportsProvider),
          child: CustomScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            slivers: [
              const SliverPadding(
                padding: EdgeInsets.fromLTRB(14, 14, 14, 0),
                sliver: SliverToBoxAdapter(
                  child: SectionCard(
                    icon: Icons.edit_note_outlined,
                    title: 'تقاريري اليومية',
                    subtitle:
                        'تقارير تلقائية بيتم بناؤها في نهاية كل يوم من نشاطك. راجعها، أضف ملاحظاتك، وأرسلها للمالك.',
                    child: SizedBox.shrink(),
                  ),
                ),
              ),
              if (reports.isEmpty)
                const SliverPadding(
                  padding: EdgeInsets.fromLTRB(14, 12, 14, 28),
                  sliver: SliverToBoxAdapter(
                    child: SectionCard(
                      child: EmptyState(
                        icon: Icons.description_outlined,
                        message: 'لا توجد تقارير بعد.\n'
                            'التقارير بتتولد تلقائياً عند نهاية اليوم.',
                      ),
                    ),
                  ),
                )
              else
                SliverPadding(
                  padding: const EdgeInsets.fromLTRB(14, 12, 14, 28),
                  sliver: SliverList.builder(
                    itemCount: reports.length,
                    itemBuilder: (context, i) {
                      final r = reports[i];
                      return InkWell(
                        onTap: () =>
                            context.push('/daily-reports/${r['id']}'),
                        borderRadius: BorderRadius.circular(12),
                        child: _ReportRow(r: r),
                      );
                    },
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}

class _ReportRow extends StatelessWidget {
  final Map<String, dynamic> r;
  const _ReportRow({required this.r});
  @override
  Widget build(BuildContext context) {
    final status = r['status'];
    final val = status is Map ? status['value'] : status;
    final isDraft = val == 'DRAFT';
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: isDraft
            ? BrandColors.amber50.withValues(alpha: 0.35)
            : Colors.white,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: isDraft
              ? const Color(0xFFFDE68A)
              : BrandColors.slate200,
        ),
      ),
      child: Row(
        children: [
          Container(
            width: 44,
            height: 44,
            decoration: BoxDecoration(
              color:
                  isDraft ? BrandColors.amber50 : BrandColors.emerald50,
              borderRadius: BorderRadius.circular(10),
            ),
            alignment: Alignment.center,
            child: Icon(
              isDraft
                  ? Icons.edit_note_outlined
                  : Icons.check_circle_outline,
              color:
                  isDraft ? BrandColors.amber700 : BrandColors.emerald700,
              size: 21,
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${relativeDateAr(r['report_date'])} · '
                  '${dateAr(r['report_date'])}',
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w800,
                    fontSize: 14,
                  ),
                ),
                const SizedBox(height: 3),
                Text(
                  isDraft ? 'مسودة — محتاج ترسله' : 'اتبعت للمالك',
                  style: TextStyle(
                    color: isDraft
                        ? BrandColors.amber700
                        : BrandColors.emerald700,
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ],
            ),
          ),
          const Icon(Icons.chevron_left, color: BrandColors.slate400),
        ],
      ),
    );
  }
}
