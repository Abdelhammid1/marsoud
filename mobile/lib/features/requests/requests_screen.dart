// MARSOUD-MOBILE-TKT-03 (2026-08-18) — طلباتي. Three forms in
// one screen: leave request / permission request / advance
// request. Each form POSTs to the existing /api/v1/my/*
// endpoints — no new backend code. Employee → Submit →
// Manager (web) → Approve/Reject → Employee notification.
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';

final _accountProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.requests);
  return ref.watch(myAccountRepoProvider).account();
});

// Item 18 — my requests with their live status + leave
// balances (GET /api/v1/my/requests).
final _myRequestsProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.requests);
  return ref.watch(myAccountRepoProvider).myRequests();
});

class RequestsScreen extends ConsumerStatefulWidget {
  const RequestsScreen({super.key});
  @override
  ConsumerState<RequestsScreen> createState() =>
      _RequestsScreenState();
}

class _RequestsScreenState extends ConsumerState<RequestsScreen> {
  // MARSOUD-MOBILE-UX18-01 (item 7) — pick the request type
  // first, then one form, instead of three stacked forms.
  String _type = 'leave';

  @override
  Widget build(BuildContext context) {
    // We need leave types (from /my/account bundle) to populate
    // the leave-request dropdown. Everything else is form-only.
    final acct = ref.watch(_accountProvider);
    return acct.when(
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_accountProvider),
        ),
      ),
      data: (data) {
        final leaveTypes = ((data['leave']
                    as Map<String, dynamic>?)?['types']
                as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async {
            ref.invalidate(_accountProvider);
            ref.invalidate(_myRequestsProvider);
          },
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 32),
            children: [
              const SectionCard(
                icon: Icons.info_outline,
                title: 'طلبات الموظف',
                subtitle:
                    'اختر نوع الطلب وعبّي البيانات. المدير هيراجع طلبك ويوافق أو يرفض — هتوصلك الإجابة كإشعار.',
                child: SizedBox(),
              ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final (key, label, icon) in const [
                    ('leave', 'إجازة', Icons.beach_access_outlined),
                    ('permission', 'استئذان', Icons.timer_outlined),
                    ('advance', 'سلفة', Icons.payments_outlined),
                  ])
                    ChoiceChip(
                      avatar: Icon(icon, size: 16),
                      label: Text(label),
                      selected: _type == key,
                      onSelected: (_) =>
                          setState(() => _type = key),
                    ),
                ],
              ),
              const SizedBox(height: 12),
              if (_type == 'leave')
                _LeaveRequestCard(leaveTypes: leaveTypes)
              else if (_type == 'permission')
                const _PermissionRequestCard()
              else
                const _AdvanceRequestCard(),
              const SizedBox(height: 16),
              const _MyRequestsSection(),
            ],
          ),
        );
      },
    );
  }
}

// ═════ Leave ═════════════════════════════════════════════════════
class _LeaveRequestCard extends ConsumerStatefulWidget {
  final List<Map<String, dynamic>> leaveTypes;
  const _LeaveRequestCard({required this.leaveTypes});
  @override
  ConsumerState<_LeaveRequestCard> createState() =>
      _LeaveRequestCardState();
}

class _LeaveRequestCardState extends ConsumerState<_LeaveRequestCard> {
  int? _typeId;
  DateTime? _start;
  DateTime? _end;
  final _reason = TextEditingController();
  bool _submitting = false;

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SectionCard(
      icon: Icons.beach_access_outlined,
      title: 'طلب إجازة',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          DropdownButtonFormField<int>(
            isExpanded: true,
            initialValue: _typeId,
            decoration: const InputDecoration(
                labelText: 'نوع الإجازة'),
            items: [
              for (final t in widget.leaveTypes)
                DropdownMenuItem(
                  value: t['id'] as int?,
                  child: Text(t['name_ar']?.toString() ??
                              t['name']?.toString() ??
                              '—'),
                ),
            ],
            onChanged: (v) => setState(() => _typeId = v),
          ),
          const SizedBox(height: 8),
          _DateRow(
            label: 'من تاريخ',
            value: _start,
            onPick: (d) => setState(() => _start = d),
          ),
          _DateRow(
            label: 'إلى تاريخ',
            value: _end,
            onPick: (d) => setState(() => _end = d),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _reason,
            decoration: const InputDecoration(labelText: 'السبب'),
            maxLines: 2,
          ),
          const SizedBox(height: 10),
          FilledButton(
            onPressed: _submitting ? null : _submit,
            child: _submitting
                ? const SizedBox(
                    height: 16, width: 16,
                    child: CircularProgressIndicator(strokeWidth: 2))
                : const Text('إرسال الطلب'),
          ),
        ],
      ),
    );
  }

  Future<void> _submit() async {
    if (_typeId == null || _start == null || _end == null) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('عبّي النوع + التاريخين')));
      return;
    }
    setState(() => _submitting = true);
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(myAccountRepoProvider).submitLeave(
            leaveTypeId: _typeId!,
            startDate: _start!.toIso8601String().split('T').first,
            endDate: _end!.toIso8601String().split('T').first,
            reason: _reason.text.trim().isEmpty
                ? null : _reason.text.trim(),
          );
      messenger.showSnackBar(const SnackBar(
          content: Text('تم إرسال طلب الإجازة.')));
      ref.invalidate(_myRequestsProvider);
      _reason.clear();
      setState(() { _typeId = null; _start = null; _end = null; });
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }
}

// ═════ Permission (استئذان) ═════════════════════════════════════
class _PermissionRequestCard extends ConsumerStatefulWidget {
  const _PermissionRequestCard();
  @override
  ConsumerState<_PermissionRequestCard> createState() =>
      _PermissionRequestCardState();
}

class _PermissionRequestCardState
    extends ConsumerState<_PermissionRequestCard> {
  DateTime? _date;
  final _hours = TextEditingController(text: '1');
  final _reason = TextEditingController();
  bool _submitting = false;

  @override
  void dispose() {
    _hours.dispose();
    _reason.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SectionCard(
      icon: Icons.timer_outlined,
      title: 'طلب استئذان',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _DateRow(
            label: 'التاريخ',
            value: _date,
            onPick: (d) => setState(() => _date = d),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _hours,
            decoration: const InputDecoration(
                labelText: 'عدد الساعات'),
            keyboardType:
                const TextInputType.numberWithOptions(decimal: true),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _reason,
            decoration: const InputDecoration(labelText: 'السبب'),
            maxLines: 2,
          ),
          const SizedBox(height: 10),
          FilledButton(
            onPressed: _submitting ? null : _submit,
            child: _submitting
                ? const SizedBox(
                    height: 16, width: 16,
                    child: CircularProgressIndicator(strokeWidth: 2))
                : const Text('إرسال الطلب'),
          ),
        ],
      ),
    );
  }

  Future<void> _submit() async {
    if (_date == null) {
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('اختر التاريخ')));
      return;
    }
    final h = parseArabicNumber(_hours.text);
    if (h == null || h <= 0) {
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('عدد الساعات غير صحيح')));
      return;
    }
    setState(() => _submitting = true);
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(myAccountRepoProvider).submitPermission(
            requestDate:
                _date!.toIso8601String().split('T').first,
            hoursCount: h,
            reason: _reason.text.trim().isEmpty
                ? null : _reason.text.trim(),
          );
      messenger.showSnackBar(const SnackBar(
          content: Text('تم إرسال طلب الاستئذان.')));
      ref.invalidate(_myRequestsProvider);
      _reason.clear();
      setState(() { _date = null; });
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }
}

// ═════ Advance (سلفة) ══════════════════════════════════════════
class _AdvanceRequestCard extends ConsumerStatefulWidget {
  const _AdvanceRequestCard();
  @override
  ConsumerState<_AdvanceRequestCard> createState() =>
      _AdvanceRequestCardState();
}

class _AdvanceRequestCardState extends ConsumerState<_AdvanceRequestCard> {
  final _amount = TextEditingController();
  final _reason = TextEditingController();
  bool _submitting = false;

  @override
  void dispose() {
    _amount.dispose();
    _reason.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SectionCard(
      icon: Icons.payments_outlined,
      title: 'طلب سلفة',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TextField(
            controller: _amount,
            decoration: const InputDecoration(labelText: 'المبلغ'),
            keyboardType:
                const TextInputType.numberWithOptions(decimal: true),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _reason,
            decoration: const InputDecoration(labelText: 'السبب'),
            maxLines: 2,
          ),
          const SizedBox(height: 10),
          FilledButton(
            onPressed: _submitting ? null : _submit,
            child: _submitting
                ? const SizedBox(
                    height: 16, width: 16,
                    child: CircularProgressIndicator(strokeWidth: 2))
                : const Text('إرسال الطلب'),
          ),
        ],
      ),
    );
  }

  Future<void> _submit() async {
    final a = parseArabicNumber(_amount.text);
    if (a == null || a <= 0) {
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('المبلغ غير صحيح')));
      return;
    }
    setState(() => _submitting = true);
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(myAccountRepoProvider).submitAdvance(
            amount: a,
            reason: _reason.text.trim().isEmpty
                ? null : _reason.text.trim(),
          );
      messenger.showSnackBar(const SnackBar(
          content: Text('تم إرسال طلب السلفة.')));
      ref.invalidate(_myRequestsProvider);
      _amount.clear();
      _reason.clear();
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }
}

// ═════ Item 18 — my requests status ════════════════════════════
class _MyRequestsSection extends ConsumerWidget {
  const _MyRequestsSection();

  ({Color bg, Color fg, IconData icon}) _statusStyle(String st) =>
      switch (st) {
        'APPROVED' => (
            bg: BrandColors.emerald50,
            fg: BrandColors.emerald700,
            icon: Icons.check_circle_outline
          ),
        'REJECTED' => (
            bg: BrandColors.red50,
            fg: BrandColors.red700,
            icon: Icons.cancel_outlined
          ),
        'CANCELLED' => (
            bg: BrandColors.slate100,
            fg: BrandColors.slate500,
            icon: Icons.remove_circle_outline
          ),
        _ => (
            bg: BrandColors.amber50,
            fg: BrandColors.amber700,
            icon: Icons.hourglass_top_outlined
          ),
      };

  Future<void> _cancel(
      BuildContext context, WidgetRef ref, Map<String, dynamic> r) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('إلغاء الطلب؟'),
        content: Text(
            'هيتلغي «${r['title']}» ولن يصل للمدير. '
            'تقدر تقدّم طلب جديد في أي وقت.'),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('تراجع')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('إلغاء الطلب')),
        ],
      ),
    );
    if (ok != true || !context.mounted) return;
    try {
      await ref.read(myAccountRepoProvider).cancelMyRequest(
          (r['type'] ?? '').toString(),
          (r['id'] as num).toInt());
      if (!context.mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('أُلغي الطلب.')));
      ref.invalidate(_myRequestsProvider);
    } on ApiException catch (e) {
      if (!context.mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(e.userMessage)));
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(_myRequestsProvider);
    return async.when(
      loading: () => const SectionCard(
        icon: Icons.fact_check_outlined,
        title: 'طلباتي وحالتها',
        child: Padding(
          padding: EdgeInsets.symmetric(vertical: 8),
          child: Center(child: CircularProgressIndicator()),
        ),
      ),
      error: (e, _) => ErrorCard(
        error: e,
        onRetry: () => ref.invalidate(_myRequestsProvider),
      ),
      data: (data) {
        final requests =
            ((data['requests'] as List?) ?? const [])
                .cast<Map<String, dynamic>>();
        final balances =
            ((data['leave_balances'] as List?) ?? const [])
                .cast<Map<String, dynamic>>();
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (balances.isNotEmpty) ...[
              SectionCard(
                icon: Icons.beach_access_outlined,
                title: 'رصيد إجازتي',
                subtitle: 'المتبقي لك هذا العام لكل نوع إجازة.',
                child: Column(
                  children: [
                    for (final b in balances)
                      Padding(
                        padding: const EdgeInsets.symmetric(
                            vertical: 4),
                        child: Row(
                          children: [
                            Expanded(
                                child: Text(
                                    textOr(b['leave_type_name'],
                                        'إجازة'),
                                    style: const TextStyle(
                                        fontSize: 13,
                                        color:
                                            BrandColors.slate700))),
                            Text(
                              'متبقي ${numberAr(b['remaining'])} '
                              'من ${numberAr(b['granted'])} يوم',
                              style: const TextStyle(
                                  fontSize: 13,
                                  fontWeight: FontWeight.w800,
                                  color: BrandColors.navy900),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
            ],
            SectionCard(
              icon: Icons.fact_check_outlined,
              title: 'طلباتي وحالتها',
              subtitle: requests.isEmpty
                  ? null
                  : 'آخر طلباتك وحالة كل طلب لحظة بلحظة.',
              child: requests.isEmpty
                  ? const EmptyState(
                      icon: Icons.inbox_outlined,
                      message:
                          'لسه ما قدّمتش طلبات. اختر نوع الطلب '
                          'من فوق وعبّي البيانات، وحالته هتظهر '
                          'هنا فور إرساله.',
                    )
                  : Column(
                      children: [
                        for (final r in requests) ...[
                          Builder(builder: (context) {
                            final st = _statusStyle(
                                (r['status'] ?? '').toString());
                            return Container(
                              padding: const EdgeInsets.all(12),
                              decoration: BoxDecoration(
                                color: BrandColors.slate50,
                                borderRadius:
                                    BorderRadius.circular(14),
                                border: Border.all(
                                    color: BrandColors.slate200),
                              ),
                              child: Column(
                                crossAxisAlignment:
                                    CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Text(
                                          textOr(r['title']),
                                          style: const TextStyle(
                                              fontSize: 13.5,
                                              fontWeight:
                                                  FontWeight.w800,
                                              color: BrandColors
                                                  .navy900),
                                        ),
                                      ),
                                      Container(
                                        padding:
                                            const EdgeInsets.symmetric(
                                                horizontal: 9,
                                                vertical: 3),
                                        decoration: BoxDecoration(
                                          color: st.bg,
                                          borderRadius:
                                              BorderRadius.circular(
                                                  99),
                                        ),
                                        child: Row(
                                          mainAxisSize:
                                              MainAxisSize.min,
                                          children: [
                                            Icon(st.icon,
                                                size: 13,
                                                color: st.fg),
                                            const SizedBox(width: 4),
                                            Text(
                                                textOr(r[
                                                    'status_label_ar']),
                                                style: TextStyle(
                                                    fontSize: 11,
                                                    fontWeight:
                                                        FontWeight
                                                            .w800,
                                                    color: st.fg)),
                                          ],
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 4),
                                  Text(
                                    [
                                      textOr(r['subtitle']),
                                      if (ageAr(r['created_at'])
                                          .isNotEmpty)
                                        'قُدّم ${ageAr(r['created_at'])}',
                                      if (textOr(r['review_note'])
                                          .isNotEmpty)
                                        'ملاحظة المدير: ${r['review_note']}',
                                    ]
                                        .where((x) => x.isNotEmpty)
                                        .join(' · '),
                                    style: const TextStyle(
                                        fontSize: 12,
                                        color: BrandColors.slate500,
                                        height: 1.6),
                                  ),
                                  if (r['can_cancel'] == true)
                                    Align(
                                      alignment:
                                          AlignmentDirectional
                                              .centerEnd,
                                      child: TextButton.icon(
                                        onPressed: () => _cancel(
                                            context, ref, r),
                                        icon: const Icon(
                                            Icons.close,
                                            size: 16),
                                        label: const Text(
                                            'إلغاء الطلب'),
                                        style: TextButton.styleFrom(
                                            foregroundColor:
                                                BrandColors.red700),
                                      ),
                                    ),
                                ],
                              ),
                            );
                          }),
                          const SizedBox(height: 8),
                        ],
                      ],
                    ),
            ),
          ],
        );
      },
    );
  }
}

// ═════ Shared date row ═════════════════════════════════════════
class _DateRow extends StatelessWidget {
  final String label;
  final DateTime? value;
  final ValueChanged<DateTime> onPick;
  const _DateRow({
    required this.label,
    required this.value,
    required this.onPick,
  });
  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        children: [
          Expanded(
            child: Text(label,
                style: const TextStyle(
                    fontSize: 13, color: BrandColors.slate700)),
          ),
          OutlinedButton.icon(
            onPressed: () async {
              final now = DateTime.now();
              final d = await showDatePicker(
                context: context,
                firstDate: now.subtract(const Duration(days: 30)),
                lastDate: now.add(const Duration(days: 365)),
                initialDate: value ?? now,
              );
              if (d != null) onPick(d);
            },
            icon: const Icon(Icons.event, size: 14),
            label: Text(value == null
                ? 'اختر'
                : relativeDateTimeAr(value)),
          ),
        ],
      ),
    );
  }
}
