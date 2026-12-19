// MARSOUD-MOBILE-FLUTTER — notifications feed. Card list, mint accents,
// unread ones have a bold title + emerald dot.
// MARSOUD-MOBILE-UX18-01 (item 13, 2026-12-18) — «إشعارات تفرغ
// بسرعة»: «الكل / غير مقروء» filter, «تحديد الكل كمقروء»,
// instant navigation on tap (mark-read is optimistic +
// fire-and-forget, never blocks the tap), day grouping and a
// per-kind icon.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/my_account_repository.dart';
import '../../data/realtime.dart';
import '../../utils/format.dart';
import '../../widgets/error_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

class NotificationsScreen extends ConsumerStatefulWidget {
  const NotificationsScreen({super.key});
  @override
  ConsumerState<NotificationsScreen> createState() =>
      _NotificationsState();
}

class _NotificationsState
    extends ConsumerState<NotificationsScreen> {
  bool _unreadOnly = false;
  bool _loading = true;
  bool _hasData = false;
  bool _markingAll = false;
  Object? _error;
  List<Map<String, dynamic>> _items = const [];
  int _unreadCount = 0;
  DateTime? _savedAt;
  bool _cached = false;
  Timer? _markAllTimer;

  @override
  void initState() {
    super.initState();
    // ب2 SWR: paint the cached inbox instantly, refresh behind.
    ref
        .read(apiClientProvider)
        .peekCache('notifications', query: {'limit': 50})
        .then((cached) {
      if (!mounted || cached == null || _hasData) return;
      final stamp = cacheStampOf(cached);
      setState(() {
        _items = ((cached['items'] as List?) ?? const [])
            .cast<Map<String, dynamic>>();
        _unreadCount =
            (cached['unread_count'] as num?)?.toInt() ?? 0;
        _savedAt = stamp.$1;
        _cached = stamp.$2;
        _hasData = true;
      });
    });
    _load();
  }

  @override
  void dispose() {
    _markAllTimer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await ref
          .read(myAccountRepoProvider)
          .notifications(unreadOnly: _unreadOnly);
      if (!mounted) return;
      final stamp = cacheStampOf(data);
      setState(() {
        _items = ((data['items'] as List?) ?? const [])
            .cast<Map<String, dynamic>>();
        _unreadCount =
            (data['unread_count'] as num?)?.toInt() ?? 0;
        _savedAt = stamp.$1;
        _cached = stamp.$2;
        _hasData = true;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  /// أ7: mark-all is optimistic with a real 5s undo — the
  /// server call is delayed until the undo window closes
  /// (there is no un-mark endpoint to revert with).
  Future<void> _markAll() async {
    if (_markingAll || _unreadCount == 0) return;
    final previousItems = _items;
    final previousCount = _unreadCount;
    hapticLight();
    setState(() {
      _markingAll = true;
      _items = [
        for (final n in _items) {...n, 'is_read': true},
      ];
      _unreadCount = 0;
      if (_unreadOnly) _items = const [];
    });
    var undone = false;
    showUndoSnackBar(
      context,
      message: 'تم تحديد الكل كمقروء',
      onUndo: () {
        undone = true;
        _markAllTimer?.cancel();
        if (mounted) {
          setState(() {
            _items = previousItems;
            _unreadCount = previousCount;
            _markingAll = false;
          });
        }
      },
    );
    _markAllTimer?.cancel();
    _markAllTimer = Timer(const Duration(seconds: 5), () async {
      if (undone || !mounted) return;
      try {
        await ref.read(myAccountRepoProvider).markAllRead();
      } catch (e) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(content: Text(arabicErrorMessage(e))));
          _load();
        }
      } finally {
        if (mounted) setState(() => _markingAll = false);
      }
    });
  }

  /// أ8: swipe a notification to mark it read (RTL-aware).
  void _swipeRead(Map<String, dynamic> n) {
    if (n['is_read'] == true) return;
    hapticLight();
    setState(() {
      _items = [
        for (final x in _items)
          if (x['id'] == n['id']) {...x, 'is_read': true} else x,
      ];
      if (_unreadCount > 0) _unreadCount--;
      if (_unreadOnly) {
        _items =
            _items.where((x) => x['is_read'] != true).toList();
      }
    });
    final nid = n['id'];
    if (nid is num) {
      unawaited(ref
          .read(myAccountRepoProvider)
          .markRead(nid.toInt())
          .catchError((_) {}));
    }
  }

  void _open(Map<String, dynamic> n) {
    // Instant navigation: mark read optimistically and in the
    // background; the tap never waits for the network.
    if (n['is_read'] != true) {
      setState(() {
        _items = [
          for (final x in _items)
            if (x['id'] == n['id'])
              {...x, 'is_read': true}
            else
              x,
        ];
        if (_unreadCount > 0) _unreadCount--;
        if (_unreadOnly) {
          _items = _items
              .where((x) => x['is_read'] != true)
              .toList();
        }
      });
      final nid = n['id'];
      if (nid is num) {
        unawaited(ref
            .read(myAccountRepoProvider)
            .markRead(nid.toInt())
            .catchError((_) {}));
      }
    }
    final target = n['mobile_link_url']?.toString() ?? '';
    final hasWebLink = hasText(n['link_url']);
    if (hasText(target)) {
      // MARSOUD-PUSH-COMPLETE-01 — open in the owning company.
      final cid = (n['company_id'] as num?)?.toInt() ??
          int.tryParse(Uri.tryParse(target)
                  ?.queryParameters['company_id'] ??
              '');
      final session = ref.read(authProvider).valueOrNull;
      if (cid != null &&
          session != null &&
          session.activeCompanyId != cid &&
          session.companies.any((c) => c.id == cid)) {
        ref.read(authProvider.notifier).switchCompany(cid).then((_) {
          if (mounted) context.push(target);
        });
      } else {
        context.push(target);
      }
    } else if (hasWebLink) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(
              'هذا الإشعار يفتح على نسخة الويب فقط حاليًا.'),
        ),
      );
    }
  }

  String _groupOf(Map<String, dynamic> n) {
    final dt = parseServerDateTime(n['created_at']);
    if (dt == null) return 'أقدم';
    final now = DateTime.now();
    final today = DateTime(now.year, now.month, now.day);
    final day = DateTime(dt.year, dt.month, dt.day);
    final diff = today.difference(day).inDays;
    if (diff <= 0) return 'اليوم';
    if (diff == 1) return 'أمس';
    return 'أقدم';
  }

  @override
  Widget build(BuildContext context) {
    // أ1: remote/push/write bumps refresh in background.
    ref.listen(surfaceProvider.select(
        (s) => s.versionOf(Surface.notifications)), (_, __) {
      if (!_markingAll) _load();
    });
    // ب4 (merge completion) — grouped rows flattened into one
    // lazy sliver builder (headers are entries too).
    final entries = <Object>[
      for (final group in const ['اليوم', 'أمس', 'أقدم'])
        if (_items.any((n) => _groupOf(n) == group)) ...[
          group,
          for (final n in _items)
            if (_groupOf(n) == group) n,
        ],
    ];
    Widget stateSliver(Widget child) => SliverPadding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 32),
          sliver: SliverToBoxAdapter(child: child),
        );
    return RefreshIndicator(
      color: BrandColors.emerald600,
      onRefresh: _load,
      child: CustomScrollView(
        key: const PageStorageKey('notifications-list'),
        physics: const AlwaysScrollableScrollPhysics(),
        slivers: [
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(16, 16, 16, 0),
            sliver: SliverList.list(children: [
          RefreshingBar(visible: _loading && _hasData),
          LastUpdatedStamp(savedAt: _savedAt, cached: _cached),
          if (ref.watch(surfaceProvider
              .select((s) => s.hasNew(Surface.notifications))))
            NewDataChip(
                onTap: () => ref
                    .read(surfaceProvider.notifier)
                    .bump([Surface.notifications])),
          // ب8: Wrap instead of Row — «غير مقروء (1)» +
          // «تحديد الكل كمقروء» overflowed small screens by
          // 37px; now they flow to a second line safely.
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              ChoiceChip(
                label: const Text('الكل'),
                selected: !_unreadOnly,
                onSelected: (_) {
                  setState(() => _unreadOnly = false);
                  _load();
                },
              ),
              ChoiceChip(
                label: Text(_unreadCount > 0
                    ? 'غير مقروء ($_unreadCount)'
                    : 'غير مقروء'),
                selected: _unreadOnly,
                onSelected: (_) {
                  setState(() => _unreadOnly = true);
                  _load();
                },
              ),
              if (_unreadCount > 0)
                TextButton.icon(
                  onPressed: _markingAll ? null : _markAll,
                  icon: const Icon(Icons.done_all, size: 18),
                  label: const Text('تحديد الكل كمقروء'),
                ),
              TextButton.icon(
                onPressed: () => context.push('/push-preferences'),
                icon: const Icon(Icons.notifications_active_outlined,
                    size: 18),
                label: const Text('إعدادات الإشعارات'),
              ),
            ],
          ),
          const SizedBox(height: 14),
            ]),
          ),
          if (_loading && !_hasData)
            stateSliver(const SkeletonList(rows: 5))
          else if (_error != null && !_hasData)
            stateSliver(ErrorCard(error: _error, onRetry: _load))
          else if (_items.isEmpty)
            stateSliver(SectionCard(
              child: EmptyState(
                icon: Icons.notifications_none,
                message: _unreadOnly
                    ? 'لا توجد إشعارات غير مقروءة — كل شيء تحت السيطرة.'
                    : 'لا توجد إشعارات جديدة. كل شيء تحت السيطرة.',
                actionLabel:
                    _unreadOnly ? 'عرض كل الإشعارات' : null,
                actionIcon: Icons.notifications_outlined,
                onAction: _unreadOnly
                    ? () {
                        setState(() => _unreadOnly = false);
                        _load();
                      }
                    : null,
              ),
            ))
          else
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 32),
              sliver: SliverList.builder(
                itemCount: entries.length,
                itemBuilder: (context, i) {
                  final entry = entries[i];
                  if (entry is String) {
                    return Padding(
                      padding:
                          const EdgeInsets.fromLTRB(2, 6, 2, 8),
                      child: Text(entry,
                          style: const TextStyle(
                            color: BrandColors.slate500,
                            fontWeight: FontWeight.w800,
                            fontSize: 12.5,
                          )),
                    );
                  }
                  final n = entry as Map<String, dynamic>;
                  return Dismissible(
                    key: ValueKey('notif-${n['id']}'),
                    direction: n['is_read'] == true
                        ? DismissDirection.none
                        : DismissDirection.horizontal,
                    background: _swipeBg(
                        AlignmentDirectional.centerStart),
                    secondaryBackground: _swipeBg(
                        AlignmentDirectional.centerEnd),
                    confirmDismiss: (_) async {
                      _swipeRead(n);
                      return false;
                    },
                    child:
                        _NotificationTile(n: n, onTap: () => _open(n)),
                  );
                },
              ),
            ),
        ],
      ),
    );
  }
}

Widget _swipeBg(AlignmentDirectional align) => Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.symmetric(horizontal: 18),
      alignment: align,
      decoration: BoxDecoration(
        color: BrandColors.emerald600,
        borderRadius: BorderRadius.circular(14),
      ),
      child: const Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.done_all, color: Colors.white),
          SizedBox(width: 6),
          Text('مقروء',
              style: TextStyle(
                  color: Colors.white,
                  fontWeight: FontWeight.w800)),
        ],
      ),
    );

IconData _kindIcon(Map<String, dynamic> n) {
  final kind = n['kind'];
  final value = kind is Map
      ? '${kind['value'] ?? ''}'
      : '${kind ?? ''}';
  final link = '${n['mobile_link_url'] ?? n['link_url'] ?? ''}';
  if (value.contains('TASK') || link.contains('/tasks')) {
    return Icons.check_circle_outline;
  }
  if (value.contains('LEAD') || link.contains('/leads')) {
    return Icons.track_changes_outlined;
  }
  if (value.contains('INVOICE') || link.contains('/invoices')) {
    return Icons.receipt_long_outlined;
  }
  if (value.contains('CONTRACT') ||
      link.contains('/contracts')) {
    return Icons.description_outlined;
  }
  if (value.contains('WHATSAPP') ||
      link.contains('/whatsapp')) {
    return Icons.chat_bubble_outline;
  }
  if (value.contains('APPROV') ||
      link.contains('/approvals')) {
    return Icons.fact_check_outlined;
  }
  if (value.contains('MENTION')) {
    return Icons.alternate_email;
  }
  return n['is_read'] == true
      ? Icons.notifications_none
      : Icons.notifications_active;
}

class _NotificationTile extends StatelessWidget {
  final Map<String, dynamic> n;
  final VoidCallback onTap;
  const _NotificationTile({required this.n, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final read = n['is_read'] == true;
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: read ? BrandColors.slate200 : BrandColors.emerald100,
        ),
      ),
      child: Material(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(14),
        child: InkWell(
          borderRadius: BorderRadius.circular(14),
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  width: 36,
                  height: 36,
                  decoration: BoxDecoration(
                    color: read
                        ? BrandColors.slate100
                        : BrandColors.emerald50,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  alignment: Alignment.center,
                  child: Icon(
                    _kindIcon(n),
                    color: read
                        ? BrandColors.slate400
                        : BrandColors.emerald700,
                    size: 20,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(
                            child: Text(
                              textOr(n['title'], 'إشعار'),
                              style: TextStyle(
                                color: BrandColors.navy900,
                                fontWeight: read
                                    ? FontWeight.w600
                                    : FontWeight.w800,
                                fontSize: 14,
                                height: 1.4,
                              ),
                            ),
                          ),
                          if (!read) ...[
                            const SizedBox(width: 6),
                            Container(
                              width: 8,
                              height: 8,
                              margin: const EdgeInsets.only(top: 5),
                              decoration: const BoxDecoration(
                                color: BrandColors.emerald500,
                                shape: BoxShape.circle,
                              ),
                            ),
                          ],
                        ],
                      ),
                      if (hasText(n['body'])) ...[
                        const SizedBox(height: 4),
                        Text(
                          textOr(n['body']),
                          style: const TextStyle(
                            color: BrandColors.slate500,
                            fontSize: 12,
                            height: 1.55,
                          ),
                        ),
                      ],
                      const SizedBox(height: 6),
                      Text(
                        relativeDateTimeAr(n['created_at']),
                        style: const TextStyle(
                          color: BrandColors.slate400,
                          fontSize: 11,
                        ),
                      ),
                    ],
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
