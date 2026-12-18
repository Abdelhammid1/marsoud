// MARSOUD-MOBILE-TKT-01 (2026-08-18) — جدولي. Read-only list of
// TaskSchedule rows I own or am a member of.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/mobile_extras_repository.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';

final _schedulesProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) {
  return ref.watch(mobileExtrasRepoProvider).schedules();
});

class ScheduleScreen extends ConsumerWidget {
  const ScheduleScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(_schedulesProvider);
    return async.when(
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Text(arabicErrorMessage(e)),
        ),
      ),
      data: (data) {
        final rows = (data['schedules'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async => ref.invalidate(_schedulesProvider),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 32),
            children: [
              if (rows.isEmpty)
                SectionCard(
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 12),
                    child: Column(
                      children: [
                        const EmptyState(
                          icon: Icons.schedule,
                          message: 'ما فيش جدولات متكررة عندك.',
                        ),
                        const SizedBox(height: 8),
                        Text(
                          'الجدولات المتكررة بتتعمل من نسخة الويب —\n'
                          'داخل المشروع، اختر "جدولة مهمة متكررة" \n'
                          'وهتظهر هنا تلقائياً.',
                          textAlign: TextAlign.center,
                          style: const TextStyle(
                            fontSize: 12,
                            color: BrandColors.slate500,
                            height: 1.5,
                          ),
                        ),
                      ],
                    ),
                  ),
                )
              else
                for (final s in rows) _ScheduleCard(schedule: s),
            ],
          ),
        );
      },
    );
  }
}

class _ScheduleCard extends StatelessWidget {
  final Map<String, dynamic> schedule;
  const _ScheduleCard({required this.schedule});
  @override
  Widget build(BuildContext context) {
    final active = schedule['active'] == true;
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    textOr(schedule['title'], 'جدولة مهمة'),
                    style: const TextStyle(
                        fontWeight: FontWeight.w700,
                        fontSize: 13,
                        color: BrandColors.navy900),
                  ),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(
                      horizontal: 8, vertical: 2),
                  decoration: BoxDecoration(
                    color: active
                        ? const Color(0xFFD1FAE5)
                        : BrandColors.slate100,
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text(
                    active ? 'نشط' : 'موقوف',
                    style: TextStyle(
                        fontSize: 10,
                        color: active
                            ? const Color(0xFF047857)
                            : BrandColors.slate500),
                  ),
                ),
              ],
            ),
            if (hasText(schedule['description'])) ...[
              const SizedBox(height: 6),
              Text(textOr(schedule['description']),
                  style: const TextStyle(
                      fontSize: 11, color: BrandColors.slate500)),
            ],
            const SizedBox(height: 6),
            Wrap(
              spacing: 12,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                const Icon(Icons.repeat,
                    size: 12, color: BrandColors.slate400),
                const SizedBox(width: 4),
                Text(
                  enumLabelAr(schedule['recurrence'], 'تكرار'),
                  style: const TextStyle(
                      fontSize: 11, color: BrandColors.slate500),
                ),
                const Icon(Icons.play_arrow,
                    size: 12, color: BrandColors.slate400),
                const SizedBox(width: 4),
                Text(
                  '${schedule['generated_count'] ?? 0} تنفيذ',
                  style: const TextStyle(
                      fontSize: 11, color: BrandColors.slate500),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
