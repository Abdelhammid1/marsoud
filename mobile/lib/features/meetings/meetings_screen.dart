// MARSOUD-MOBILE-TKT-01 (2026-08-18) — اجتماعاتي. Reads
// /api/v1/my/meetings (merged CalendarEvent + LeadActivity
// meetings) grouped by today / tomorrow / this week.
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/mobile_extras_repository.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';
import 'package:go_router/go_router.dart';

final _meetingsProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.meetings);
  return ref.watch(mobileExtrasRepoProvider).meetings(days: 30);
});

class MeetingsScreen extends ConsumerStatefulWidget {
  const MeetingsScreen({super.key});
  @override
  ConsumerState<MeetingsScreen> createState() => _MeetingsState();
}

class _MeetingsState extends ConsumerState<MeetingsScreen> {
  // أ5 — local overlay: created/edited meetings merge in,
  // cancelled ones leave, with no refetch.
  final Map<Object?, Map<String, dynamic>> _overlay = {};
  final Set<Object?> _removedIds = {};
  final List<Map<String, dynamic>> _added = [];

  void _applyResult(Map<String, dynamic>? result) {
    if (result == null) return;
    setState(() {
      final cancelled = result['cancelled_id'];
      if (cancelled != null) _removedIds.add(cancelled);
      final meeting =
          (result['meeting'] as Map?)?.cast<String, dynamic>();
      if (meeting != null) {
        _overlay[meeting['id']] = meeting;
        if (result['created'] == true &&
            !_added.any((m) => m['id'] == meeting['id'])) {
          _added.add(meeting);
        }
      }
    });
    bumpSurfaces([Surfaces.meetings, Surfaces.myDay, Surfaces.badges]);
  }

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_meetingsProvider);
    return Scaffold(
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _openCreateSheet(context, ref),
        icon: const Icon(Icons.add),
        label: const Text('اجتماع جديد'),
        backgroundColor: BrandColors.emerald600,
        foregroundColor: Colors.white,
      ),
      body: async.when(
        loading: () => const SkeletonList(rows: 5),
        error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_meetingsProvider),
        ),
      ),
        data: (data) {
          final base = (data['meetings'] as List?)
                  ?.cast<Map<String, dynamic>>() ??
              const <Map<String, dynamic>>[];
          final meetings = [
            for (final m in base)
              if (!_removedIds.contains(m['id']))
                {...m, ...?_overlay[m['id']]},
            for (final m in _added)
              if (!base.any((b) => b['id'] == m['id']) &&
                  !_removedIds.contains(m['id']))
                m,
          ]..sort((a, b) => '${a['starts_at']}'
              .compareTo('${b['starts_at']}'));
          return RefreshIndicator(
            color: BrandColors.emerald600,
            onRefresh: () async => ref.invalidate(_meetingsProvider),
            child: ListView(
              padding: const EdgeInsets.fromLTRB(12, 12, 12, 80),
              children: [
                if (meetings.isEmpty)
                  SectionCard(
                    child: Padding(
                      padding: const EdgeInsets.symmetric(vertical: 12),
                      child: Column(
                        children: [
                          EmptyState(
                            icon: Icons.event_note,
                            message:
                                'ما فيش اجتماعات قادمة خلال 30 يوم. '
                                'أضف أول اجتماع من الزر أسفل الشاشة.',
                          ),
                        ],
                      ),
                    ),
                  )
                else
                  // MARSOUD-MOBILE-UX18-01 (item 9) — grouped
                  // اليوم / بكرة / قادمة, live cards.
                  for (final (label, rows) in _groupMeetings(meetings))
                    if (rows.isNotEmpty) ...[
                      Padding(
                        padding:
                            const EdgeInsets.fromLTRB(4, 10, 4, 6),
                        child: Text(label,
                            style: const TextStyle(
                                color: BrandColors.navy900,
                                fontWeight: FontWeight.w900,
                                fontSize: 13.5)),
                      ),
                      for (final m in rows)
                        _MeetingCard(
                          meeting: m,
                          onChanged: _applyResult,
                        ),
                    ],
              ],
            ),
          );
        },
      ),
    );
  }

  List<(String, List<Map<String, dynamic>>)> _groupMeetings(
      List<Map<String, dynamic>> meetings) {
    final now = DateTime.now();
    final today = DateTime(now.year, now.month, now.day);
    final groups = <String, List<Map<String, dynamic>>>{
      'اليوم': [],
      'بكرة': [],
      'قادمة': [],
    };
    for (final m in meetings) {
      final dt = DateTime.tryParse('${m['starts_at'] ?? ''}');
      if (dt == null) {
        groups['قادمة']!.add(m);
        continue;
      }
      final day = DateTime(dt.year, dt.month, dt.day);
      final diff = day.difference(today).inDays;
      groups[diff <= 0 ? 'اليوم' : diff == 1 ? 'بكرة' : 'قادمة']!
          .add(m);
    }
    return [for (final e in groups.entries) (e.key, e.value)];
  }

  void _openCreateSheet(BuildContext context, WidgetRef ref) {
    showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      builder: (_) => const _CreateMeetingSheet(),
    ).then(_applyResult);
  }
}

class _MeetingCard extends ConsumerWidget {
  final Map<String, dynamic> meeting;
  final ValueChanged<Map<String, dynamic>?> onChanged;
  const _MeetingCard(
      {required this.meeting, required this.onChanged});

  Future<void> _open(BuildContext context, WidgetRef ref) async {
    final leadId = (meeting['lead_id'] as num?)?.toInt();
    if (meeting['source'] == 'lead_activity' && leadId != null) {
      context.push('/leads/$leadId');
      return;
    }
    final changed = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (_) => _MeetingDetailSheet(meeting: meeting),
    );
    onChanged(changed);
  }
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final source = meeting['source']?.toString() ?? '';
    final icon = source == 'lead_activity' ? Icons.track_changes_outlined : Icons.calendar_month_outlined;
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: ListTile(
        onTap: () => _open(context, ref),
        leading: Icon(icon, size: 22, color: BrandColors.emerald700),
        title: Text(meeting['title']?.toString() ?? '',
            style: const TextStyle(
                fontWeight: FontWeight.w700, fontSize: 13)),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              relativeDateTimeAr(meeting['starts_at']),
              style: const TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                  color: BrandColors.emerald700),
            ),
            if ((meeting['location'] ?? '').toString().isNotEmpty)
              Text('${meeting['location']}',
                  style: const TextStyle(
                      fontSize: 11, color: BrandColors.slate500)),
            Text(
              source == 'lead_activity'
                  ? 'اضغط لفتح العميل المحتمل'
                  : meeting['can_edit'] == true
                      ? 'اضغط للتفاصيل والتعديل أو الإلغاء'
                      : 'اضغط للتفاصيل',
              style: const TextStyle(
                  fontSize: 11,
                  color: BrandColors.slate500,
                  fontWeight: FontWeight.w600),
            ),
          ],
        ),
        trailing: const Icon(Icons.chevron_left,
            color: BrandColors.slate400),
      ),
    );
  }
}

/// MARSOUD-MOBILE-UX18-01 (item 9) — meeting detail with
/// edit/cancel for whoever may edit it (confirm-guarded).
class _MeetingDetailSheet extends ConsumerStatefulWidget {
  final Map<String, dynamic> meeting;
  const _MeetingDetailSheet({required this.meeting});
  @override
  ConsumerState<_MeetingDetailSheet> createState() =>
      _MeetingDetailSheetState();
}

class _MeetingDetailSheetState
    extends ConsumerState<_MeetingDetailSheet> {
  late final _title = TextEditingController(
      text: textOr(widget.meeting['title'], ''));
  late final _location = TextEditingController(
      text: textOr(widget.meeting['location'], ''));
  late DateTime? _startsAt =
      DateTime.tryParse('${widget.meeting['starts_at'] ?? ''}');
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _title.dispose();
    _location.dispose();
    super.dispose();
  }

  bool get _canEdit => widget.meeting['can_edit'] == true;

  Future<void> _pick() async {
    final now = DateTime.now();
    final date = await showDatePicker(
      context: context,
      firstDate: now.subtract(const Duration(days: 30)),
      lastDate: now.add(const Duration(days: 365)),
      initialDate: _startsAt ?? now,
    );
    if (date == null || !mounted) return;
    final time = await showTimePicker(
      context: context,
      initialTime: _startsAt == null
          ? TimeOfDay.now()
          : TimeOfDay.fromDateTime(_startsAt!),
    );
    if (time == null || !mounted) return;
    setState(() => _startsAt = DateTime(
        date.year, date.month, date.day, time.hour, time.minute));
  }

  Future<void> _save() async {
    if (_title.text.trim().isEmpty || _startsAt == null) {
      setState(() => _error = 'العنوان والموعد مطلوبان.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final r = await ref.read(mobileExtrasRepoProvider).updateMeeting(
            (widget.meeting['id'] as num).toInt(),
            title: _title.text.trim(),
            startsAt: _startsAt!.toIso8601String(),
            location: _location.text.trim(),
            description:
                textOr(widget.meeting['description'], ''),
          );
      if (mounted) Navigator.of(context).pop(r);
    } catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = arabicErrorMessage(e);
        });
      }
    }
  }

  Future<void> _cancel() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('إلغاء الاجتماع'),
        content: Text(
            'إلغاء «${textOr(widget.meeting['title'], 'الاجتماع')}» '
            '(${relativeDateTimeAr(widget.meeting['starts_at'])})؟ '
            'لن يظهر في اجتماعات الفريق بعدها.',
            style: const TextStyle(height: 1.7)),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('رجوع')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('تأكيد الإلغاء')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() => _busy = true);
    try {
      final r = await ref
          .read(mobileExtrasRepoProvider)
          .cancelMeeting((widget.meeting['id'] as num).toInt());
      if (mounted) Navigator.of(context).pop(r);
    } catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = arabicErrorMessage(e);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.fromLTRB(
          18, 18, 18, MediaQuery.of(context).viewInsets.bottom + 18),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(textOr(widget.meeting['title'], 'اجتماع'),
              style: const TextStyle(
                  color: BrandColors.navy900,
                  fontSize: 16,
                  fontWeight: FontWeight.w900)),
          const SizedBox(height: 4),
          Text(
            '${relativeDateTimeAr(widget.meeting['starts_at'])}'
            '${hasText(widget.meeting['location']) ? ' · ${textOr(widget.meeting['location'])}' : ''}',
            style: const TextStyle(
                color: BrandColors.slate500, fontSize: 12.5),
          ),
          if (hasText(widget.meeting['description'])) ...[
            const SizedBox(height: 8),
            Text(textOr(widget.meeting['description']),
                style: const TextStyle(height: 1.65)),
          ],
          if (_canEdit) ...[
            const SizedBox(height: 14),
            TextField(
              controller: _title,
              textInputAction: TextInputAction.next,
              decoration:
                  const InputDecoration(labelText: 'عنوان الاجتماع *'),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _location,
              textInputAction: TextInputAction.done,
              decoration: const InputDecoration(labelText: 'المكان'),
            ),
            const SizedBox(height: 10),
            OutlinedButton.icon(
              onPressed: _busy ? null : _pick,
              icon: const Icon(Icons.event_outlined),
              label: Text(_startsAt == null
                  ? 'اختر الموعد *'
                  : relativeDateTimeAr(_startsAt)),
            ),
            if (_error != null) ...[
              const SizedBox(height: 8),
              Text(_error!,
                  style: const TextStyle(
                      color: BrandColors.red700,
                      fontWeight: FontWeight.w700)),
            ],
            const SizedBox(height: 14),
            FilledButton.icon(
              onPressed: _busy ? null : _save,
              icon: const Icon(Icons.check, size: 17),
              label: Text(_busy ? 'جاري الحفظ…' : 'حفظ التعديل'),
            ),
            const SizedBox(height: 8),
            OutlinedButton.icon(
              onPressed: _busy ? null : _cancel,
              icon: const Icon(Icons.event_busy_outlined, size: 17),
              label: const Text('إلغاء الاجتماع'),
              style: OutlinedButton.styleFrom(
                  foregroundColor: BrandColors.red700),
            ),
          ] else ...[
            const SizedBox(height: 12),
            const Text(
                'التعديل أو الإلغاء لمن أنشأ الاجتماع أو إدارة الشركة.',
                style: TextStyle(
                    color: BrandColors.slate500, fontSize: 12)),
          ],
        ],
      ),
    );
  }
}

class _CreateMeetingSheet extends ConsumerStatefulWidget {
  const _CreateMeetingSheet();
  @override
  ConsumerState<_CreateMeetingSheet> createState() =>
      _CreateMeetingSheetState();
}

class _CreateMeetingSheetState extends ConsumerState<_CreateMeetingSheet> {
  final _title = TextEditingController();
  final _location = TextEditingController();
  DateTime? _startsAt;
  bool _submitting = false;

  @override
  void dispose() {
    _title.dispose();
    _location.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.only(
        left: 16, right: 16, top: 16,
        bottom: MediaQuery.of(context).viewInsets.bottom + 16,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text('اجتماع جديد',
              style: TextStyle(
                  fontSize: 15, fontWeight: FontWeight.w700)),
          const SizedBox(height: 12),
          TextField(
            controller: _title,
            textInputAction: TextInputAction.next,
            decoration: const InputDecoration(labelText: 'العنوان *'),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _location,
            textInputAction: TextInputAction.done,
            decoration: const InputDecoration(labelText: 'المكان'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: _pickDateTime,
            icon: const Icon(Icons.event),
            label: Text(_startsAt == null
                ? 'اختر التاريخ والوقت *'
                : relativeDateTimeAr(_startsAt)),
          ),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: _submitting ? null : _submit,
            child: _submitting
                ? const SizedBox(
                    height: 16, width: 16,
                    child: CircularProgressIndicator(strokeWidth: 2))
                : const Text('إنشاء'),
          ),
        ],
      ),
    );
  }

  Future<void> _pickDateTime() async {
    final now = DateTime.now();
    final date = await showDatePicker(
      context: context,
      firstDate: now,
      lastDate: now.add(const Duration(days: 365)),
      initialDate: now,
    );
    if (date == null || !mounted) return;
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.now(),
    );
    if (time == null || !mounted) return;
    setState(() {
      _startsAt = DateTime(
          date.year, date.month, date.day, time.hour, time.minute);
    });
  }

  Future<void> _submit() async {
    if (_title.text.trim().isEmpty || _startsAt == null) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('اكتب عنوان الاجتماع واختر موعده.')));
      return;
    }
    setState(() => _submitting = true);
    final messenger = ScaffoldMessenger.of(context);
    try {
      final r = await ref.read(mobileExtrasRepoProvider).createMeeting(
        title: _title.text.trim(),
        startsAt: _startsAt!.toIso8601String(),
        location: _location.text.trim().isEmpty
            ? null : _location.text.trim(),
      );
      if (mounted) {
        Navigator.of(context).pop({...r, 'created': true});
      }
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }
}
