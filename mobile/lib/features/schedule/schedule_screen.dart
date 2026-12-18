// MARSOUD-MOBILE-TKT-01 (2026-08-18) — جدولي. Read-only list of
// TaskSchedule rows I own or am a member of.
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/mobile_extras_repository.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

final _schedulesProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.schedule);
  return ref.watch(mobileExtrasRepoProvider).schedules();
});

class ScheduleScreen extends ConsumerStatefulWidget {
  const ScheduleScreen({super.key});
  @override
  ConsumerState<ScheduleScreen> createState() => _ScheduleState();
}

class _ScheduleState extends ConsumerState<ScheduleScreen> {
  // أ5 — optimistic toggle overlay (reversible): flips instantly
  // after the confirm guard, rolls back if the server refuses.
  final Map<Object?, Map<String, dynamic>> _overlay = {};

  Future<void> _toggleOptimistic(Map<String, dynamic> s) async {
    final id = s['id'];
    final previous = _overlay[id];
    setState(() => _overlay[id] = {
          ...s,
          'active': s['active'] != true,
        });
    try {
      final r = await ref
          .read(mobileExtrasRepoProvider)
          .toggleSchedule((id as num).toInt());
      final saved =
          (r['schedule'] as Map?)?.cast<String, dynamic>();
      if (mounted && saved != null) {
        setState(() => _overlay[id] = saved);
      }
      bumpSurfaces([Surfaces.schedule, Surfaces.tasks]);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        if (previous == null) {
          _overlay.remove(id);
        } else {
          _overlay[id] = previous;
        }
      });
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    }
  }

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_schedulesProvider);
    return async.when(
      loading: () => const SkeletonList(rows: 5),
      error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_schedulesProvider),
        ),
      ),
      data: (data) {
        final rows = ((data['schedules'] as List?)
                    ?.cast<Map<String, dynamic>>() ??
                const <Map<String, dynamic>>[])
            .map((s) => {...s, ...?_overlay[s['id']]})
            .toList();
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
                        EmptyState(
                          icon: Icons.schedule,
                          message: 'ما فيش جدولات متكررة عندك. '
                              'جدول مهمة متكررة من «مهمة جديدة» '
                              '— اختر «جدولة أو تكرار» بالأسفل '
                              'وهتظهر هنا.',
                          actionLabel: 'مهمة جديدة',
                          actionIcon: Icons.add_task_outlined,
                          onAction: () =>
                              context.push('/tasks/new'),
                        ),
                      ],
                    ),
                  ),
                )
              else
                for (final s in rows)
                    _ScheduleCard(
                      schedule: s,
                      onToggle: () => _toggleOptimistic(s),
                    ),
            ],
          ),
        );
      },
    );
  }
}

class _ScheduleCard extends ConsumerWidget {
  final Map<String, dynamic> schedule;
  final VoidCallback onToggle;
  const _ScheduleCard(
      {required this.schedule, required this.onToggle});

  Future<void> _open(BuildContext context, WidgetRef ref) async {
    final changed = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (_) => _ScheduleDetailSheet(schedule: schedule),
    );
    if (changed == true) onToggle();
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final active = schedule['active'] == true;
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: InkWell(
        onTap: () => _open(context, ref),
        borderRadius: BorderRadius.circular(12),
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
                if (hasText(schedule['start_date']))
                  Text(
                    'من ${relativeDateAr(schedule['start_date'])}'
                    '${hasText(schedule['end_date']) ? ' إلى ${relativeDateAr(schedule['end_date'])}' : ''}',
                    style: const TextStyle(
                        fontSize: 11, color: BrandColors.slate500),
                  ),
              ],
            ),
            const SizedBox(height: 8),
            Text(
              active
                  ? 'اضغط للتفاصيل أو الإيقاف'
                  : 'موقوفة — اضغط للتفاصيل أو التشغيل',
              style: const TextStyle(
                  fontSize: 11,
                  color: BrandColors.emerald700,
                  fontWeight: FontWeight.w700),
            ),
          ],
        ),
        ),
      ),
    );
  }
}

/// MARSOUD-MOBILE-UX18-01 (item 9) — schedule detail +
/// pause/resume with confirmation.
class _ScheduleDetailSheet extends ConsumerStatefulWidget {
  final Map<String, dynamic> schedule;
  const _ScheduleDetailSheet({required this.schedule});
  @override
  ConsumerState<_ScheduleDetailSheet> createState() =>
      _ScheduleDetailSheetState();
}

class _ScheduleDetailSheetState
    extends ConsumerState<_ScheduleDetailSheet> {
  final bool _busy = false;
  String? _error;

  Future<void> _toggle() async {
    final s = widget.schedule;
    final active = s['active'] == true;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: Text(active ? 'إيقاف الجدولة' : 'تشغيل الجدولة'),
        content: Text(
          active
              ? 'إيقاف «${textOr(s['title'], 'الجدولة')}»؟ لن تُنشأ '
                  'مهام جديدة منها حتى تشغّلها تاني.'
              : 'تشغيل «${textOr(s['title'], 'الجدولة')}»؟ ستُنشأ '
                  'المهام في مواعيدها من جديد.',
          style: const TextStyle(height: 1.7),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('رجوع')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: Text(active ? 'تأكيد الإيقاف' : 'تأكيد التشغيل')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    // Confirm guard passed; the list flips optimistically and
    // rolls back on refusal (أ5).
    Navigator.of(context).pop(true);
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.schedule;
    final active = s['active'] == true;
    Widget row(String label, String value) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 5),
          child: Row(
            children: [
              Expanded(
                  child: Text(label,
                      style: const TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 12.5))),
              Flexible(
                  child: Text(value,
                      textAlign: TextAlign.end,
                      style: const TextStyle(
                          color: BrandColors.navy900,
                          fontWeight: FontWeight.w700,
                          fontSize: 12.5))),
            ],
          ),
        );
    return Padding(
      padding: const EdgeInsets.fromLTRB(18, 18, 18, 24),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(textOr(s['title'], 'جدولة مهمة'),
              style: const TextStyle(
                  color: BrandColors.navy900,
                  fontSize: 16,
                  fontWeight: FontWeight.w900)),
          if (hasText(s['description'])) ...[
            const SizedBox(height: 6),
            Text(textOr(s['description']),
                style: const TextStyle(height: 1.65)),
          ],
          const SizedBox(height: 10),
          row('الحالة', active ? 'نشطة' : 'موقوفة'),
          row('التكرار', enumLabelAr(s['recurrence'], 'تكرار')),
          if (hasText(s['project_name']))
            row('المشروع', textOr(s['project_name'])),
          if (hasText(s['start_date']))
            row('البداية',
                '${relativeDateAr(s['start_date'])} (${dateAr(s['start_date'])})'),
          if (hasText(s['end_date']))
            row('النهاية',
                '${relativeDateAr(s['end_date'])} (${dateAr(s['end_date'])})'),
          row('مرات التنفيذ', '${s['generated_count'] ?? 0}'),
          if (hasText(s['last_generated_date']))
            row('آخر تنفيذ',
                relativeDateAr(s['last_generated_date'])),
          if (_error != null) ...[
            const SizedBox(height: 8),
            Text(_error!,
                style: const TextStyle(
                    color: BrandColors.red700,
                    fontWeight: FontWeight.w700)),
          ],
          const SizedBox(height: 14),
          FilledButton.icon(
            onPressed: _busy ? null : _toggle,
            icon: Icon(
                active ? Icons.pause_circle_outline : Icons.play_circle_outline,
                size: 17),
            label: Text(_busy
                ? 'جاري التنفيذ…'
                : active
                    ? 'إيقاف الجدولة'
                    : 'تشغيل الجدولة'),
          ),
        ],
      ),
    );
  }
}
