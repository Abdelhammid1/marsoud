// MARSOUD-MOBILE-FLUTTER — أرشيف مهامي (mirrors portal_emp/archive.html).
import 'dart:async';

import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

final _archiveProvider = FutureProvider.autoDispose<Map<String, dynamic>>(
    (ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.archive);
  return ref.watch(myAccountRepoProvider).archive();
});

class ArchiveScreen extends ConsumerStatefulWidget {
  const ArchiveScreen({super.key});
  @override
  ConsumerState<ArchiveScreen> createState() => _ArchiveState();
}

class _ArchiveState extends ConsumerState<ArchiveScreen> {
  final Set<int> _restoring = {};
  final Map<int, Timer> _timers = {};

  @override
  void dispose() {
    for (final t in _timers.values) {
      t.cancel();
    }
    super.dispose();
  }

  /// أ7: restore is optimistic with 5s undo (delayed commit —
  /// no re-archive endpoint to revert with).
  void _restore(Map<String, dynamic> t) {
    final id = t['id'] as int;
    hapticLight();
    setState(() => _restoring.add(id));
    var undone = false;
    showUndoSnackBar(
      context,
      message: 'تم استعادة: ${t['title'] ?? ''}',
      onUndo: () {
        undone = true;
        _timers[id]?.cancel();
        if (mounted) setState(() => _restoring.remove(id));
      },
    );
    _timers[id] = Timer(const Duration(seconds: 5), () async {
      if (undone || !mounted) return;
      try {
        await ref.read(myAccountRepoProvider).restoreArchived(id);
        // أ5: the restored task reappears in tasks/يومي at once.
        bumpSurfaces(
            [Surfaces.archive, Surfaces.tasks, Surfaces.myDay]);
      } on ApiException catch (e) {
        if (mounted) {
          setState(() => _restoring.remove(id));
          ScaffoldMessenger.of(context)
              .showSnackBar(SnackBar(content: Text(e.userMessage)));
        }
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_archiveProvider);
    return async.when(
      loading: () => const SkeletonList(rows: 5),
      error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_archiveProvider),
        ),
      ),
      data: (data) {
        final tasks = [
          for (final t in (data['tasks'] as List?)
                  ?.cast<Map<String, dynamic>>() ??
              const <Map<String, dynamic>>[])
            if (!_restoring.contains(t['id'])) t,
        ];
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async => ref.invalidate(_archiveProvider),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
            children: [
              SectionCard(
                icon: Icons.archive_outlined,
                title: 'أرشيف مهامي',
                subtitle:
                    'المهام اللي كانت مسندة لك أو أنشأتها وتم إغلاقها. '
                    'الأرشفة التلقائية تحصل بعد 30 يوم من الإتمام.',
                child: tasks.isEmpty
                    ? const EmptyState(
                        icon: Icons.inbox_outlined,
                        message: 'لا توجد مهام مؤرشفة في حسابك.\n'
                            'المهام المكتملة بيتم أرشفتها بعد 30 يوم.',
                      )
                    : Column(
                        children: [
                          for (final t in tasks)
                            _ArchivedTaskRow(
                              t: t,
                              onRestore: () async => _restore(t),
                            ),
                        ],
                      ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _ArchivedTaskRow extends StatelessWidget {
  final Map<String, dynamic> t;
  final Future<void> Function() onRestore;
  const _ArchivedTaskRow({required this.t, required this.onRestore});
  @override
  Widget build(BuildContext context) {
    final status = t['status'];
    final statusLabel = enumLabelAr(status);
    // Relative Arabic time (UTC-aware), never a raw timestamp.
    final archivedAt = relativeDateTimeAr(t['archived_at']);
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            (t['title'] ?? '—').toString(),
            style: const TextStyle(
              color: BrandColors.navy900,
              fontWeight: FontWeight.w800,
              fontSize: 14,
            ),
          ),
          const SizedBox(height: 6),
          Row(
            children: [
              StatusBadge.draft(statusLabel),
              const SizedBox(width: 8),
              Text(
                archivedAt.isEmpty ? '—' : archivedAt,
                style: const TextStyle(
                  color: BrandColors.slate500,
                  fontSize: 11,
                  fontFamily: 'Rubik',
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              onPressed: () async {
                final ok = await showDialog<bool>(
                  context: context,
                  builder: (ctx) => AlertDialog(
                    scrollable: true,
                    title: const Text('استعادة المهمة'),
                    content: const Text('استعادة المهمة للبورد؟'),
                    actions: [
                      TextButton(
                        onPressed: () => Navigator.of(ctx).pop(false),
                        child: const Text('إلغاء'),
                      ),
                      FilledButton(
                        onPressed: () => Navigator.of(ctx).pop(true),
                        child: const Text('استعادة'),
                      ),
                    ],
                  ),
                );
                if (ok == true) await onRestore();
              },
              icon: const Icon(Icons.restore,
                  color: BrandColors.emerald700, size: 16),
              label: const Text(
                'استعادة',
                style: TextStyle(
                  color: BrandColors.emerald700,
                  fontWeight: FontWeight.w700,
                  fontSize: 12,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
