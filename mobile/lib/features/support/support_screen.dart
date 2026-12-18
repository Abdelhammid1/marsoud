// MARSOUD-MOBILE-FLUTTER — الدعم الفني (mirrors support/index.html).
//
// List my tickets + a floating action button to open a new one.
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../widgets/gradient_button.dart';
import '../../widgets/section_card.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

final _ticketsProvider = FutureProvider.autoDispose<Map<String, dynamic>>(
    (ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.support);
  return ref.watch(myAccountRepoProvider).supportTickets();
});

class SupportScreen extends ConsumerStatefulWidget {
  const SupportScreen({super.key});
  @override
  ConsumerState<SupportScreen> createState() => _SupportState();
}

class _SupportState extends ConsumerState<SupportScreen> {
  // أ5 — created ticket merges into the list instantly.
  final List<Map<String, dynamic>> _added = [];

  Future<void> _newTicket() async {
    final created =
        await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (_) => const _NewTicketSheet(),
    );
    if (created != null && mounted) {
      setState(() => _added.insert(0, created));
      bumpSurfaces([Surfaces.support, Surfaces.badges]);
    }
  }

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_ticketsProvider);
    return async.when(
      loading: () => const SkeletonList(rows: 5),
      error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_ticketsProvider),
        ),
      ),
      data: (data) {
        final base = (data['tickets'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const <Map<String, dynamic>>[];
        final items = [
          for (final t in _added)
            if (!base.any((b) => b['id'] == t['id'])) t,
          ...base,
        ];
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async => ref.invalidate(_ticketsProvider),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
            children: [
              SectionCard(
                icon: Icons.support_agent_outlined,
                title: 'الدعم الفني',
                subtitle:
                    'افتح تذكرة لفريق دعم مرصود لأي مشكلة أو سؤال. متوسط الردّ خلال يوم عمل.',
                child: GradientButton(
                  label: 'فتح تذكرة جديدة',
                  icon: Icons.add,
                  onPressed: _newTicket,
                ),
              ),
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.assignment_outlined,
                title: 'تذاكري',
                child: items.isEmpty
                    ? EmptyState(
                        icon: Icons.support_agent,
                        message: 'لا يوجد تذاكر مفتوحة. '
                            'لو عندك مشكلة أو سؤال، افتح تذكرة '
                            'وفريق الدعم هيرد عليك هنا.',
                        actionLabel: 'فتح تذكرة جديدة',
                        actionIcon: Icons.add,
                        onAction: _newTicket,
                      )
                    : Column(
                        children: [
                          for (final t in items)
                            _TicketRow(
                              t: t,
                              onTap: () async {
                                // MARSOUD-MOBILE-UX18-01
                                // (item 9) — ticket card opens
                                // the conversation + reply.
                                await showModalBottomSheet<void>(
                                  context: context,
                                  isScrollControlled: true,
                                  backgroundColor: Colors.white,
                                  shape:
                                      const RoundedRectangleBorder(
                                    borderRadius:
                                        BorderRadius.vertical(
                                            top: Radius.circular(20)),
                                  ),
                                  builder: (_) => _TicketDetailSheet(
                                      ticketId:
                                          (t['id'] as num).toInt()),
                                );
                                bumpSurfaces([Surfaces.support]);
                              },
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

class _TicketRow extends StatelessWidget {
  final Map<String, dynamic> t;
  final VoidCallback? onTap;
  const _TicketRow({required this.t, this.onTap});
  @override
  Widget build(BuildContext context) {
    final title = textOr(t['title'], '—');
    final status = t['status']?.toString() ?? 'OPEN';
    final priority = t['priority']?.toString() ?? 'MEDIUM';
    final commentCount = t['comment_count'] ?? 0;
    final createdAt = relativeDateTimeAr(t['created_at']);
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(10),
      child: Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  title,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w800,
                    fontSize: 14,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              _statusBadge(status),
            ],
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Icon(_prioIcon(priority),
                  size: 12, color: _prioColor(priority)),
              const SizedBox(width: 4),
              Text(
                _prioLabel(priority),
                style: TextStyle(
                  color: _prioColor(priority),
                  fontSize: 11,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(width: 12),
              const Icon(Icons.comment,
                  size: 12, color: BrandColors.slate500),
              const SizedBox(width: 4),
              Text('$commentCount',
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 11,
                  )),
              const Spacer(),
              Text(
                createdAt,
                style: const TextStyle(
                  color: BrandColors.slate400,
                  fontSize: 11,
                  fontFamily: 'Rubik',
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          const Row(
            children: [
              Icon(Icons.chat_bubble_outline,
                  size: 13, color: BrandColors.emerald700),
              SizedBox(width: 4),
              Text('افتح المحادثة والرد',
                  style: TextStyle(
                      color: BrandColors.emerald700,
                      fontSize: 11,
                      fontWeight: FontWeight.w700)),
            ],
          ),
        ],
      ),
      ),
    );
  }

  static String _statusLabel(Object? s) => switch ('$s') {
        'OPEN' => 'مفتوحة',
        'IN_PROGRESS' || 'ONGOING' => 'جاري العمل',
        'RESOLVED' || 'CLOSED' => 'مغلقة',
        _ => enumLabelAr(s),
      };

  static Widget _statusBadge(String s) {
    switch (s) {
      case 'OPEN':
        return StatusBadge.pending('مفتوحة');
      case 'IN_PROGRESS':
      case 'ONGOING':
        return StatusBadge.partial('جاري العمل');
      case 'RESOLVED':
      case 'CLOSED':
        return StatusBadge.approved('مغلقة');
      default:
        return StatusBadge.draft(enumLabelAr(s));
    }
  }

  static String _prioLabel(String p) {
    switch (p) {
      case 'LOW':
        return 'أولوية عادية';
      case 'MEDIUM':
        return 'متوسطة';
      case 'HIGH':
        return 'عالية';
      case 'URGENT':
        return 'عاجلة';
      default:
        return enumLabelAr(p);
    }
  }

  static IconData _prioIcon(String p) {
    if (p == 'URGENT') return Icons.priority_high;
    if (p == 'HIGH') return Icons.warning_amber;
    return Icons.flag_outlined;
  }

  static Color _prioColor(String p) {
    if (p == 'URGENT') return BrandColors.red700;
    if (p == 'HIGH') return BrandColors.amber700;
    return BrandColors.slate500;
  }
}

class _NewTicketSheet extends ConsumerStatefulWidget {
  const _NewTicketSheet();
  @override
  ConsumerState<_NewTicketSheet> createState() => _NewTicketSheetState();
}

class _NewTicketSheetState extends ConsumerState<_NewTicketSheet> {
  final _title = TextEditingController();
  final _desc = TextEditingController();
  String _priority = 'MEDIUM';
  bool _submitting = false;

  @override
  void dispose() {
    _title.dispose();
    _desc.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_title.text.trim().isEmpty || _desc.text.trim().isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('اكتب العنوان والوصف.'),
      ));
      return;
    }
    setState(() => _submitting = true);
    try {
      final r = await ref.read(myAccountRepoProvider).createSupportTicket(
            title: _title.text.trim(),
            description: _desc.text.trim(),
            priority: _priority,
          );
      if (!mounted) return;
      Navigator.of(context).pop(
          (r['ticket'] as Map?)?.cast<String, dynamic>() ??
              <String, dynamic>{
                'title': _title.text.trim(),
                'status': 'OPEN',
                'priority': _priority,
                'comment_count': 0,
              });
    } on ApiException catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final bottom = MediaQuery.of(context).viewInsets.bottom;
    return Padding(
      padding: EdgeInsets.only(bottom: bottom),
      child: Container(
        decoration: const BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
        ),
        padding: const EdgeInsets.all(20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Center(
              child: Container(
                width: 44, height: 4,
                margin: const EdgeInsets.only(bottom: 14),
                decoration: BoxDecoration(
                  color: BrandColors.slate200,
                  borderRadius: BorderRadius.circular(4),
                ),
              ),
            ),
            const Text(
              'فتح تذكرة جديدة',
              style: TextStyle(
                color: BrandColors.navy900,
                fontSize: 17,
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 14),
            TextField(
              controller: _title,
              decoration: const InputDecoration(
                labelText: 'عنوان مختصر للمشكلة',
              ),
              textInputAction: TextInputAction.next,
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _desc,
              minLines: 4, maxLines: 8,
              decoration: const InputDecoration(
                labelText: 'وصف مفصّل',
                alignLabelWithHint: true,
              ),
            ),
            const SizedBox(height: 10),
            DropdownButtonFormField<String>(
              isExpanded: true,
              initialValue: _priority,
              decoration: const InputDecoration(labelText: 'الأولوية'),
              items: const [
                DropdownMenuItem(value: 'LOW', child: Text('عادية')),
                DropdownMenuItem(value: 'MEDIUM', child: Text('متوسطة')),
                DropdownMenuItem(value: 'HIGH', child: Text('عالية')),
                DropdownMenuItem(value: 'URGENT', child: Text('عاجلة')),
              ],
              onChanged: (v) => setState(() => _priority = v ?? 'MEDIUM'),
            ),
            const SizedBox(height: 16),
            GradientButton(
              label: 'إرسال التذكرة',
              icon: Icons.send,
              loading: _submitting,
              onPressed: _submitting ? null : _submit,
            ),
          ],
        ),
      ),
    );
  }
}


/// MARSOUD-MOBILE-UX18-01 (item 9) — ticket conversation:
/// description + public comments + reply (backend was ready;
/// the card was dead). Reply is confirm-guarded.
class _TicketDetailSheet extends ConsumerStatefulWidget {
  final int ticketId;
  const _TicketDetailSheet({required this.ticketId});
  @override
  ConsumerState<_TicketDetailSheet> createState() =>
      _TicketDetailSheetState();
}

class _TicketDetailSheetState
    extends ConsumerState<_TicketDetailSheet> {
  Map<String, dynamic>? _ticket;
  Object? _error;
  bool _sending = false;
  final _reply = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _reply.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await ref
          .read(myAccountRepoProvider)
          .supportTicket(widget.ticketId);
      if (!mounted) return;
      setState(() {
        _ticket =
            (r['ticket'] as Map?)?.cast<String, dynamic>() ?? r;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _send() async {
    final text = _reply.text.trim();
    if (text.isEmpty || _sending) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('تأكيد إرسال الرد'),
        content: Text('سيصل هذا الرد لفريق دعم مرصود:\n\n$text',
            style: const TextStyle(height: 1.7)),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('رجوع')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('إرسال الرد')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    // أ5 — optimistic reply bubble (confirm guard already
    // passed); rolled back if the server refuses.
    final previous = _ticket;
    setState(() {
      _sending = true;
      if (_ticket != null) {
        _ticket = {
          ..._ticket!,
          'comments': [
            ...((_ticket!['comments'] as List?) ?? const []),
            {
              'user_name': 'أنت',
              'content': text,
              'created_at': DateTime.now().toIso8601String(),
              'pending': true,
            },
          ],
        };
      }
    });
    try {
      final r = await ref.read(myAccountRepoProvider).supportComment(
            ticketId: widget.ticketId,
            content: text,
          );
      if (!mounted) return;
      _reply.clear();
      setState(() {
        _ticket =
            (r['ticket'] as Map?)?.cast<String, dynamic>() ?? _ticket;
        _sending = false;
      });
      bumpSurfaces([Surfaces.support, Surfaces.badges]);
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('تم إرسال ردك لفريق الدعم.')));
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _ticket = previous;
        _sending = false;
      });
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = _ticket;
    final comments = ((t?['comments'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    return SizedBox(
      height: MediaQuery.of(context).size.height * 0.85,
      child: Padding(
        padding: EdgeInsets.only(
            bottom: MediaQuery.of(context).viewInsets.bottom),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(18, 16, 18, 16),
                children: [
                  if (_error != null)
                    ErrorCard(error: _error, onRetry: _load)
                  else if (t == null)
                    const Center(child: CircularProgressIndicator())
                  else ...[
                    Text(textOr(t['title'], 'تذكرة دعم'),
                        style: const TextStyle(
                            color: BrandColors.navy900,
                            fontSize: 16,
                            fontWeight: FontWeight.w900)),
                    const SizedBox(height: 4),
                    Text(
                      '${_TicketRow._statusLabel(t['status'])} · '
                      'فُتحت ${relativeDateTimeAr(t['created_at'])}',
                      style: const TextStyle(
                          color: BrandColors.slate500, fontSize: 12),
                    ),
                    const SizedBox(height: 12),
                    Container(
                      padding: const EdgeInsets.all(12),
                      decoration: BoxDecoration(
                        color: BrandColors.slate50,
                        borderRadius: BorderRadius.circular(12),
                        border:
                            Border.all(color: BrandColors.slate200),
                      ),
                      child: Text(textOr(t['description'], '—'),
                          style: const TextStyle(height: 1.7)),
                    ),
                    const SizedBox(height: 14),
                    const Text('الردود',
                        style: TextStyle(
                            color: BrandColors.navy900,
                            fontWeight: FontWeight.w800)),
                    const SizedBox(height: 8),
                    if (comments.isEmpty)
                      const Text(
                          'لا ردود بعد — اكتب ردك بالأسفل وسيصله '
                          'فريق الدعم.',
                          style: TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 12.5))
                    else
                      for (final c in comments)
                        Container(
                          margin: const EdgeInsets.only(bottom: 8),
                          padding: const EdgeInsets.all(12),
                          decoration: BoxDecoration(
                            color: Colors.white,
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(
                                color: BrandColors.slate200),
                          ),
                          child: Column(
                            crossAxisAlignment:
                                CrossAxisAlignment.start,
                            children: [
                              Text(
                                '${textOr(c['user_name'], 'فريق الدعم')} · '
                                '${c['pending'] == true ? 'جارٍ الإرسال…' : relativeDateTimeAr(c['created_at'])}',
                                style: const TextStyle(
                                    color: BrandColors.slate500,
                                    fontSize: 11,
                                    fontWeight: FontWeight.w700),
                              ),
                              const SizedBox(height: 4),
                              Text(textOr(c['content'], ''),
                                  style: const TextStyle(
                                      height: 1.65)),
                            ],
                          ),
                        ),
                  ],
                ],
              ),
            ),
            Container(
              padding: const EdgeInsets.fromLTRB(14, 10, 14, 14),
              decoration: const BoxDecoration(
                color: Colors.white,
                border: Border(
                    top: BorderSide(color: BrandColors.slate200)),
              ),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Expanded(
                    child: TextField(
                      controller: _reply,
                      minLines: 1,
                      maxLines: 4,
                      textInputAction: TextInputAction.send,
                      onSubmitted: (_) => _send(),
                      decoration: const InputDecoration(
                        hintText: 'اكتب ردك لفريق الدعم…',
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton.icon(
                    onPressed: _sending ? null : _send,
                    icon: _sending
                        ? const SizedBox(
                            width: 15,
                            height: 15,
                            child: CircularProgressIndicator(
                                strokeWidth: 2, color: Colors.white))
                        : const Icon(Icons.send, size: 16),
                    label: const Text('رد'),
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
