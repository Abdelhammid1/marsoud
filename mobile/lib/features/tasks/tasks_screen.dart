// MARSOUD-MOBILE-FLUTTER — مهامي (mirrors app/templates/tasks/index.html
// but scoped to /api/v1/me/tasks so it crosses companies — anywhere
// this user is an assignee).
//
// Grouped by TODO / IN_PROGRESS / REVIEW / DONE / BLOCKED with
// coloured pills matching the web `.badge-*` conventions.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/my_account_repository.dart';
import '../../data/realtime.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

// MARSOUD-MOBILE-UX18-01 (items 1+2+4+6) — family by search
// text; the screen keeps the previous data on screen while a
// refresh/search runs behind it, pages with offset, and can
// complete a task straight from the card.
final _tasksProvider = FutureProvider.autoDispose
    .family<Map<String, dynamic>, String>((ref, q) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.tasks);
  return ref.watch(myAccountRepoProvider).myTasks(q: q);
});

// MARSOUD-MOBILE-TASKS-FILTER-01 (2026-09-17) — was ConsumerWidget
// (stateless). Now stateful so the filter chip row can drive which
// bucket is visible without a full rebuild path. `_activeFilter`
// null means "show every bucket the backend sent"; a status value
// (e.g. "IN_PROGRESS") narrows to that one.
class TasksScreen extends ConsumerStatefulWidget {
  const TasksScreen({super.key});
  @override
  ConsumerState<TasksScreen> createState() => _TasksScreenState();
}

class _TasksScreenState extends ConsumerState<TasksScreen> {
  String? _activeFilter;
  String _q = '';
  Map<String, dynamic>? _lastData;
  final List<Map<String, dynamic>> _extra = [];
  bool _loadingMore = false;
  final Set<int> _completing = {};
  final Set<int> _completedLocally = {};
  // أ2: optimistic hide + offline-pending marks.
  final Set<int> _hiddenLocally = {};
  final Set<int> _pendingOffline = {};

  @override
  void initState() {
    super.initState();
    // Item 1: paint the last cached copy instantly, refresh
    // runs behind it.
    ref
        .read(apiClientProvider)
        .peekCache('tasks', query: {'limit': 50, 'offset': 0})
        .then((cached) {
      if (mounted && cached != null && _lastData == null) {
        setState(() => _lastData = cached);
      }
    });
  }

  Future<void> _loadMore(int shown) async {
    if (_loadingMore) return;
    setState(() => _loadingMore = true);
    try {
      final r =
          await ref.read(myAccountRepoProvider).myTasks(q: _q, offset: shown);
      final rows =
          (r['tasks'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
      if (mounted) setState(() => _extra.addAll(rows));
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(arabicErrorMessage(e)),
            backgroundColor: Colors.red.shade600));
      }
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  /// MARSOUD-MOBILE-REALTIME-01 (أ2/أ7) — optimistic complete:
  /// the row disappears and counters drop instantly, the request
  /// runs behind it, failure restores the row, «تراجع» (5s)
  /// reverts the status, and an offline-queued completion stays
  /// visibly «في الانتظار». No refetch: the response merges
  /// locally; the central surface bump refreshes يومي/بادجات.
  Future<void> _complete(Map<String, dynamic> t) async {
    final id = (t['id'] as num?)?.toInt();
    if (id == null || _completing.contains(id)) return;
    final company = t['company'];
    final companyId = company is Map ? (company['id'] as num?)?.toInt() : null;
    final previousStatus = t['status']?.toString() ?? 'TODO';
    hapticLight();
    setState(() {
      _completing.add(id);
      _completedLocally.add(id);
      if (_activeFilter != 'DONE') _hiddenLocally.add(id);
    });
    try {
      final result = await ref
          .read(myAccountRepoProvider)
          .setTaskStatus(id, 'DONE', companyId: companyId);
      if (!mounted) return;
      final queued = result['queued'] == true;
      setState(() {
        _completing.remove(id);
        if (queued) _pendingOffline.add(id);
      });
      showUndoSnackBar(
        context,
        message: queued
            ? 'تم إتمام المهمة — في الانتظار حتى عودة الاتصال'
            : 'تم إتمام المهمة',
        onUndo: () async {
          if (!mounted) return;
          setState(() {
            _completedLocally.remove(id);
            _hiddenLocally.remove(id);
            _pendingOffline.remove(id);
          });
          try {
            await ref.read(myAccountRepoProvider).setTaskStatus(
                id, previousStatus,
                companyId: companyId);
          } catch (e) {
            if (mounted) {
              ScaffoldMessenger.of(context).showSnackBar(SnackBar(
                  content: Text(arabicErrorMessage(e)),
                  backgroundColor: Colors.red.shade600));
            }
          }
        },
      );
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _completing.remove(id);
        _completedLocally.remove(id);
        _hiddenLocally.remove(id);
      });
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    }
  }

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_tasksProvider(_q));
    if (async.hasValue) _lastData = async.value;
    return Scaffold(
      // MARSOUD-MOBILE-TASK-CREATE-01 (2026-09-17) — new FAB opens
      // /tasks/new.  On return (pop from the create screen), the
      // tasks provider is invalidated so the new row appears
      // without a manual refresh.
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () async {
          await context.push('/tasks/new');
          if (mounted) ref.invalidate(_tasksProvider(_q));
        },
        icon: const Icon(Icons.add),
        label: const Text('مهمة جديدة'),
        backgroundColor: BrandColors.emerald600,
        foregroundColor: Colors.white,
      ),
      // Item 1: stale data stays; only a truly first load
      // (nothing cached/previous) shows the skeleton.
      body: Builder(builder: (context) {
        final data = async.valueOrNull ?? _lastData;
        if (data == null) {
          if (async.hasError) {
            return Padding(
              padding: const EdgeInsets.all(16),
              child: ErrorCard(
                error: async.error,
                onRetry: () =>
                    ref.invalidate(_tasksProvider(_q)),
              ),
            );
          }
          return const SkeletonList();
        }
        final baseTasks =
            (data['tasks'] as List?)?.cast<Map<String, dynamic>>() ??
                const <Map<String, dynamic>>[];
        final tasks = [
          for (final t in [...baseTasks, ..._extra])
            if (!_hiddenLocally.contains((t['id'] as num?)?.toInt()))
              if (_completedLocally
                  .contains((t['id'] as num?)?.toInt()))
                {...t, 'status': 'DONE', 'is_overdue': false}
              else
                t,
        ];
        final total = ((data['total'] as num?)?.toInt() ??
                tasks.length) -
            _hiddenLocally.length;
        // Group by status.
        final buckets = <String, List<Map<String, dynamic>>>{
          'TODO': [],
          'IN_PROGRESS': [],
          'REVIEW': [],
          'DONE': [],
          'BLOCKED': [],
        };
        for (final t in tasks) {
          final s = t['status']?.toString() ?? 'TODO';
          buckets.putIfAbsent(s, () => []).add(t);
        }
        // MARSOUD-MOBILE-TASKS-FILTER-01 — bucket order after the
        // filter is applied: if the user picked a status, only that
        // bucket renders; otherwise every non-empty bucket in the
        // canonical order + any unknown backend-sent statuses at
        // the end.
        final visibleBuckets = _activeFilter != null
            ? [_activeFilter!]
            : [
                ..._order,
                ...buckets.keys.where((k) => !_order.contains(k)),
              ];
        // ب4: lazy builder — row widgets build only when
        // scrolled into view (entries are closures).
        final stamp = cacheStampOf(data);
        final entries = <Widget Function()>[
          () => RefreshingBar(visible: async.isLoading),
          () => LastUpdatedStamp(savedAt: stamp.$1, cached: stamp.$2),
          if (ref.watch(
              surfaceProvider.select((s) => s.hasNew(Surface.tasks))))
            () => NewDataChip(
                onTap: () => ref
                    .read(surfaceProvider.notifier)
                    .bump([Surface.tasks])),
          if (_pendingOffline.isNotEmpty)
            () => Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Text(
                    '${_pendingOffline.length} إجراء في الانتظار حتى عودة الاتصال',
                    style: const TextStyle(
                        color: BrandColors.slate500,
                        fontSize: 12,
                        fontWeight: FontWeight.w700),
                  ),
                ),
          () => InstantSearchField(
                hint: 'ابحث في مهامك…',
                onSearch: (v) => setState(() {
                  _q = v;
                  _extra.clear();
                }),
              ),
          () => const SizedBox(height: 12),
          () => _TasksHeader(
                total: total,
                open: tasks.where((t) => t['status'] != 'DONE').length,
                overdue:
                    tasks.where((t) => t['is_overdue'] == true).length,
              ),
          () => const SizedBox(height: 12),
          () => _CountsRow(
                buckets: buckets,
                activeFilter: _activeFilter,
                onToggle: (status) {
                  setState(() {
                    _activeFilter =
                        _activeFilter == status ? null : status;
                  });
                },
              ),
          () => const SizedBox(height: 12),
          if (tasks.isEmpty)
            () => SectionCard(
                  child: EmptyState(
                    icon: Icons.task_alt,
                    message: _q.isNotEmpty
                        ? 'لا نتائج لبحثك «$_q» في مهامك.'
                        : 'ما فيش مهام مسندة لك حالياً. '
                            'ابدأ أول مهمة، أو من قالب جاهز '
                            'داخل نموذج المهمة.',
                    actionLabel:
                        _q.isNotEmpty ? 'مسح البحث' : 'مهمة جديدة',
                    actionIcon: _q.isNotEmpty
                        ? Icons.close
                        : Icons.add_task_outlined,
                    onAction: () async {
                      if (_q.isNotEmpty) {
                        setState(() {
                          _q = '';
                          _extra.clear();
                        });
                      } else {
                        await context.push('/tasks/new');
                        if (mounted) {
                          ref.invalidate(_tasksProvider(_q));
                        }
                      }
                    },
                  ),
                )
          else if (_activeFilter != null &&
              (buckets[_activeFilter!] ?? const []).isEmpty)
            () => SectionCard(
                  child: EmptyState(
                    icon: Icons.filter_alt_off,
                    message:
                        'مافيش مهام في «${_statusLabel(_activeFilter!)}» — '
                        'بقية مهامك موجودة في الحالات الأخرى.',
                    actionLabel: 'عرض كل المهام',
                    actionIcon: Icons.list_alt_outlined,
                    onAction: () =>
                        setState(() => _activeFilter = null),
                  ),
                )
          else
            for (final bucket in visibleBuckets)
              if ((buckets[bucket] ?? const []).isNotEmpty) ...[
                () => Padding(
                      padding: const EdgeInsets.only(
                          top: 6, right: 4, bottom: 4),
                      child: Row(
                        children: [
                          Text(
                            _statusLabel(bucket),
                            style: const TextStyle(
                              color: BrandColors.slate700,
                              fontWeight: FontWeight.w800,
                              fontSize: 13,
                            ),
                          ),
                          const SizedBox(width: 6),
                          Text(
                            '(${buckets[bucket]!.length})',
                            style: const TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 12,
                            ),
                          ),
                        ],
                      ),
                    ),
                for (final t in buckets[bucket]!)
                  () => _taskEntry(t),
                () => const SizedBox(height: 12),
              ],
          () => LoadMoreFooter(
                shown: tasks.length,
                total: total,
                loading: _loadingMore,
                onLoadMore: () => _loadMore(tasks.length),
              ),
        ];
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async {
            setState(() => _extra.clear());
            ref.invalidate(_tasksProvider(_q));
          },
          child: ListView.builder(
            key: const PageStorageKey('tasks-list'),
            padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
            itemCount: entries.length,
            itemBuilder: (_, i) => entries[i](),
          ),
        );
      }),
    );
  }

  // أ8: swipe (RTL-aware backgrounds) to complete; no swipe
  // for done tasks. confirmDismiss never actually dismisses —
  // the optimistic hide in _complete owns the row's fate.
  Widget _taskEntry(Map<String, dynamic> t) {
    final row = _TaskRow(
      t: t,
      completing: _completing.contains((t['id'] as num?)?.toInt()),
      onComplete: () => _complete(t),
    );
    if (t['status'] == 'DONE') return row;
    return Dismissible(
      key: ValueKey('task-${t['id']}'),
      direction: DismissDirection.horizontal,
      background: _swipeBg(AlignmentDirectional.centerStart),
      secondaryBackground: _swipeBg(AlignmentDirectional.centerEnd),
      confirmDismiss: (_) async {
        await _complete(t);
        return false;
      },
      child: row,
    );
  }

  Widget _swipeBg(AlignmentDirectional align) => Container(
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.symmetric(horizontal: 18),
        alignment: align,
        decoration: BoxDecoration(
          color: BrandColors.emerald600,
          borderRadius: BorderRadius.circular(12),
        ),
        child: const Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.check_circle, color: Colors.white),
            SizedBox(width: 6),
            Text('إتمام',
                style: TextStyle(
                    color: Colors.white,
                    fontWeight: FontWeight.w800)),
          ],
        ),
      );

  static const _order = ['TODO', 'IN_PROGRESS', 'REVIEW', 'BLOCKED', 'DONE'];
  static String _statusLabel(String s) => switch (s) {
        'TODO' => 'جديد',
        'IN_PROGRESS' => 'قيد التنفيذ',
        'REVIEW' => 'مراجعة',
        'DONE' => 'منجزة',
        'BLOCKED' => 'متوقفة',
        'CANCELLED' => 'ملغاة',
        _ => 'أخرى',
      };
}

class _TasksHeader extends StatelessWidget {
  final int total;
  final int open;
  final int overdue;
  const _TasksHeader(
      {required this.total, required this.open, required this.overdue});

  @override
  Widget build(BuildContext context) {
    Widget stat(String label, int value, Color fg) => Expanded(
          child: Column(
            children: [
              Text('$value',
                  style: TextStyle(
                      color: fg, fontSize: 22, fontWeight: FontWeight.w800)),
              const SizedBox(height: 2),
              Text(label,
                  style: const TextStyle(
                      color: Colors.white70,
                      fontSize: 11.5,
                      fontWeight: FontWeight.w600)),
            ],
          ),
        );
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 18),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          begin: Alignment.topRight,
          end: Alignment.bottomLeft,
          colors: [BrandColors.navy900, BrandColors.emerald700],
        ),
        borderRadius: BorderRadius.circular(20),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('مهامي',
              style: TextStyle(
                  color: Colors.white,
                  fontSize: 18,
                  fontWeight: FontWeight.w800)),
          const SizedBox(height: 2),
          const Text('كل مهمة أنت عليها، عبر كل شركاتك.',
              style: TextStyle(color: Colors.white70, fontSize: 12)),
          const SizedBox(height: 16),
          Row(children: [
            stat('كل المهام', total, Colors.white),
            stat('مفتوحة', open, const Color(0xFFA7F3D0)),
            stat('متأخرة', overdue,
                overdue > 0 ? const Color(0xFFFECACA) : Colors.white),
          ]),
        ],
      ),
    );
  }
}

/// Filter pills (item 3): one clear pill per status with its count;
/// tapping toggles the filter, «الكل» clears it.
class _CountsRow extends StatelessWidget {
  final Map<String, List<Map<String, dynamic>>> buckets;
  final String? activeFilter;
  final ValueChanged<String> onToggle;
  const _CountsRow({
    required this.buckets,
    required this.activeFilter,
    required this.onToggle,
  });

  @override
  Widget build(BuildContext context) {
    const defs = [
      ('TODO', 'جديد'),
      ('IN_PROGRESS', 'قيد التنفيذ'),
      ('REVIEW', 'مراجعة'),
      ('BLOCKED', 'متوقفة'),
      ('DONE', 'منجزة'),
    ];
    Widget pill(String? key, String label, int n) {
      final active = activeFilter == key;
      return Padding(
        padding: const EdgeInsetsDirectional.only(end: 8),
        child: InkWell(
          onTap: () => key == null
              ? (activeFilter != null ? onToggle(activeFilter!) : null)
              : onToggle(key),
          borderRadius: BorderRadius.circular(999),
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 180),
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
            decoration: BoxDecoration(
              color: active ? BrandColors.emerald600 : Colors.white,
              borderRadius: BorderRadius.circular(999),
              border: Border.all(
                  color:
                      active ? BrandColors.emerald600 : BrandColors.slate200),
            ),
            child: Text('$label · $n',
                style: TextStyle(
                  color: active ? Colors.white : BrandColors.slate700,
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                )),
          ),
        ),
      );
    }

    final total = buckets.values.fold<int>(0, (a, b) => a + b.length);
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: Row(children: [
        pill(null, 'الكل', total),
        for (final d in defs) pill(d.$1, d.$2, buckets[d.$1]?.length ?? 0),
      ]),
    );
  }
}

class _TaskRow extends StatelessWidget {
  final Map<String, dynamic> t;
  final bool completing;
  final VoidCallback? onComplete;
  const _TaskRow({required this.t, this.completing = false, this.onComplete});
  @override
  Widget build(BuildContext context) {
    final title = t['title']?.toString() ?? '—';
    final _dl = t['deadline']?.toString();
    final deadline = _dl == null ? null : relativeDateAr(_dl);
    final isOverdue = t['is_overdue'] == true;
    final project = t['project'];
    final priority = t['priority']?.toString();
    return Material(
      color: Colors.transparent,
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        // MARSOUD-MOBILE-SHIP-READY-01 (H2) — push so back returns
        // to Tasks, not /home.
        onTap: () {
          final company = t['company'];
          final companyId = company is Map ? company['id'] : null;
          final suffix = companyId == null ? '' : '?company_id=$companyId';
          context.push('/tasks/${t['id']}$suffix');
        },
        child: Container(
          margin: const EdgeInsets.only(bottom: 8),
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: BrandColors.slate200),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  // Item 6: complete straight from the card.
                  if (t['status'] != 'DONE')
                    IconButton(
                      tooltip: 'إتمام المهمة',
                      visualDensity: VisualDensity.compact,
                      onPressed: completing ? null : onComplete,
                      icon: completing
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.check_circle_outline,
                              color: BrandColors.emerald600),
                    )
                  else
                    const Padding(
                      padding: EdgeInsets.all(8),
                      child: Icon(Icons.check_circle,
                          color: BrandColors.emerald600),
                    ),
                  Expanded(
                    child: Text(
                      title,
                      style: const TextStyle(
                        color: BrandColors.navy900,
                        fontWeight: FontWeight.w700,
                        fontSize: 14,
                        height: 1.4,
                      ),
                    ),
                  ),
                  // Item 6: badge only for high/urgent.
                  if (priority == 'HIGH' || priority == 'URGENT') ...[
                    const SizedBox(width: 8),
                    _prioBadge(priority!),
                  ],
                ],
              ),
              const SizedBox(height: 10),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  if (project is Map &&
                      (project['name'] ?? '').toString().isNotEmpty)
                    _projectChip(project['name'].toString()),
                  if (deadline != null)
                    Row(
                      children: [
                        Icon(
                          isOverdue
                              ? Icons.warning_amber
                              : Icons.calendar_today,
                          size: 12,
                          color: isOverdue
                              ? BrandColors.red700
                              : BrandColors.slate500,
                        ),
                        const SizedBox(width: 4),
                        Text(
                          relativeDateAr(deadline),
                          style: TextStyle(
                            color: isOverdue
                                ? BrandColors.red700
                                : BrandColors.slate500,
                            fontSize: 11,
                            fontFamily: 'Rubik',
                            fontWeight:
                                isOverdue ? FontWeight.w800 : FontWeight.w600,
                          ),
                        ),
                      ],
                    ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _projectChip(String name) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
        decoration: BoxDecoration(
          color: BrandColors.blue100,
          borderRadius: BorderRadius.circular(999),
        ),
        child: Text(
          name,
          style: const TextStyle(
            color: BrandColors.blue700,
            fontSize: 10,
            fontWeight: FontWeight.w700,
          ),
        ),
      );

  Widget _prioBadge(String p) {
    late Color bg;
    late Color fg;
    late String label;
    switch (p) {
      case 'URGENT':
        bg = BrandColors.red50;
        fg = BrandColors.red700;
        label = 'عاجلة';
        break;
      case 'HIGH':
        bg = BrandColors.amber50;
        fg = BrandColors.amber700;
        label = 'عالية';
        break;
      case 'LOW':
        bg = BrandColors.slate100;
        fg = BrandColors.slate500;
        label = 'منخفضة';
        break;
      default:
        bg = BrandColors.slate100;
        fg = BrandColors.slate700;
        label = 'متوسطة';
    }
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(label,
          style:
              TextStyle(color: fg, fontSize: 10, fontWeight: FontWeight.w700)),
    );
  }
}
