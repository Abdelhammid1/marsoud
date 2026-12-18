// MARSOUD-MOBILE-APPROVALS-REPORTS-01 — manager approvals
// (batch 4). Unified inbox of what actually waits for THIS
// manager's decision, per server permission + plan: leave,
// late-permission, advance, cash custody, item custody and
// purchase-order requests. Approved prototype identity:
// emerald/navy, Rubik, Material icons only (no emoji). Every
// card opens its real detail; approve/reject always go through
// an explicit confirmation dialog and rejection requires a
// documented reason — the server enforces both.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../utils/format.dart';
import '../../data/api_client.dart';
import '../../data/approvals_reports_repository.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

Map<String, dynamic> _map(Object? v) =>
    (v as Map?)?.cast<String, dynamic>() ?? const {};

List<Map<String, dynamic>> _maps(Object? v) =>
    ((v as List?) ?? const []).cast<Map<String, dynamic>>();

String _money(Object? v, Object? currency) =>
    v == null ? '' : moneyAr(v, currency);

IconData _typeIcon(String type) {
  switch (type) {
    case 'leave':
      return Icons.beach_access_outlined;
    case 'permission':
      return Icons.schedule_outlined;
    case 'advance':
      return Icons.payments_outlined;
    case 'cash_custody':
      return Icons.account_balance_wallet_outlined;
    case 'item_custody':
      return Icons.inventory_2_outlined;
    case 'purchase_order':
      return Icons.shopping_cart_outlined;
    default:
      return Icons.fact_check_outlined;
  }
}

Widget _title(String text, String sub) => Padding(
      padding: const EdgeInsets.only(bottom: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(text,
              style: const TextStyle(
                color: BrandColors.navy900,
                fontSize: 21,
                fontWeight: FontWeight.w800,
              )),
          const SizedBox(height: 4),
          Text(sub,
              style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 12.5,
                height: 1.6,
              )),
        ],
      ),
    );

// ─── Inbox ───────────────────────────────────────────────────────
class ApprovalsScreen extends ConsumerStatefulWidget {
  const ApprovalsScreen({super.key});
  @override
  ConsumerState<ApprovalsScreen> createState() => _ApprovalsState();
}

class _ApprovalsState extends ConsumerState<ApprovalsScreen> {
  String _type = 'all';
  // Item 16 — «بانتظار قرارك» inbox vs «حسمتها» history.
  String _state = 'pending';
  final Set<String> _decidedLocally = {};
  String _q = '';
  bool _loading = true;
  bool _hasData = false;
  bool _loadingMore = false;
  Object? _error;
  Map<String, dynamic> _data = const {};
  final List<Map<String, dynamic>> _extra = [];

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
      _extra.clear();
    });
    try {
      final data = await ref
          .read(approvalsReportsRepoProvider)
          .approvals(type: _type, state: _state, q: _q);
      if (!mounted) return;
      setState(() {
        _data = data;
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

  Future<void> _loadMore(int shown) async {
    if (_loadingMore) return;
    setState(() => _loadingMore = true);
    try {
      final data = await ref
          .read(approvalsReportsRepoProvider)
          .approvals(type: _type, state: _state, q: _q, offset: shown);
      if (!mounted) return;
      setState(() => _extra.addAll(_maps(data['approvals'])));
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

  @override
  Widget build(BuildContext context) {
    final types = _map(_data['types']);
    // Item 16 — a decided request leaves the inbox locally at
    // once (no reload, no lost scroll position).
    final items = [..._maps(_data['approvals']), ..._extra]
        .where((i) =>
            !_decidedLocally.contains('${i['type']}/${i['id']}'))
        .toList();
    final total = ((_data['total'] as num?)?.toInt() ?? 0) -
        (_state == 'pending' ? _decidedLocally.length : 0);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        key: const PageStorageKey('approvals-list'),
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
        children: [
          RefreshingBar(visible: _loading && _hasData),
          _title('الموافقات',
              'كل ما ينتظر قرارك فعلًا حسب صلاحيتك: إجازات واستئذان وسلف وعهد وطلبات شراء.'),
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(
                  value: 'pending',
                  icon: Icon(Icons.hourglass_top_outlined),
                  label: Text('بانتظار قرارك')),
              ButtonSegment(
                  value: 'decided',
                  icon: Icon(Icons.task_alt_outlined),
                  label: Text('حسمتها')),
            ],
            selected: {_state},
            onSelectionChanged: (v) {
              _state = v.first;
              _decidedLocally.clear();
              _load();
            },
          ),
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              gradient: const LinearGradient(
                colors: [BrandColors.navy900, BrandColors.navy700],
              ),
              borderRadius: BorderRadius.circular(20),
            ),
            child: Row(
              children: [
                const Icon(Icons.fact_check_outlined,
                    color: Colors.white, size: 30),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                          _state == 'decided'
                              ? '$total قرار حسمته'
                              : '$total طلب بانتظار قرارك',
                          style: const TextStyle(
                            color: Colors.white,
                            fontSize: 17,
                            fontWeight: FontWeight.w900,
                          )),
                      Text(
                          _state == 'decided'
                              ? 'الأحدث أولًا — سجل قراراتك للمراجعة.'
                              : 'الأقدم أولًا — افتح أي طلب لترى تفاصيله وتقرر.',
                          style: TextStyle(
                            color: Colors.white70,
                            fontSize: 12,
                            height: 1.6,
                          )),
                    ],
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 14),
          InstantSearchField(
            hint: 'ابحث باسم الموظف أو الطلب',
            onSearch: (v) {
              _q = v;
              _load();
            },
          ),
          const SizedBox(height: 12),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: [
                ChoiceChip(
                  label: Text('الكل ($total)'),
                  selected: _type == 'all',
                  onSelected: (_) {
                    _type = 'all';
                    _load();
                  },
                ),
                for (final entry in types.entries)
                  if (_map(entry.value)['allowed'] == true) ...[
                    const SizedBox(width: 8),
                    ChoiceChip(
                      label: Text(
                          '${_map(entry.value)['label_ar']} (${_map(entry.value)['count'] ?? 0})'),
                      selected: _type == entry.key,
                      onSelected: (_) {
                        _type = entry.key;
                        _load();
                      },
                    ),
                  ],
              ],
            ),
          ),
          const SizedBox(height: 14),
          if (_loading && !_hasData)
            const SkeletonList(rows: 5)
          else if (_error != null && !_hasData)
            SectionCard(
              icon: Icons.lock_outline,
              title: 'الموافقات غير متاحة لحسابك الآن',
              subtitle: _error is ApiException &&
                      (_error as ApiException).status == 403
                  ? 'صلاحيتك أو باقة شركتك لا تشمل اعتماد الطلبات. طلباتك الشخصية من «طلباتي»، واطلب تفعيل الصلاحية من مدير الشركة إن كنت تعتمد طلبات فريقك.'
                  : 'تعذّر تحميل الموافقات.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
    ModuleCard(
                    icon: Icons.mail_outline,
                    title: 'طلباتي',
                    subtitle: 'إجازة وإذن وسلفة — طلباتك أنت',
                    onTap: () => context.go('/requests'),
                  ),
                  RetryButton(onRetry: _load),
                ],
              ),
            )
          else if (items.isEmpty)
            SectionCard(
              icon: Icons.task_alt_outlined,
              title: _state == 'decided'
                  ? 'لسه ما حسمتش طلبات'
                  : 'لا شيء ينتظر قرارك',
              subtitle: _state == 'decided'
                  ? 'قراراتك على طلبات الإجازة والسلف والعهد '
                      'وطلبات الشراء هتظهر هنا للمراجعة.'
                  : 'صندوقك فارغ الآن. عندما يقدّم موظف طلب إجازة أو سلفة أو عهدة، أو يصلك طلب شراء للاعتماد، سيظهر هنا فورًا.',
              child: _state == 'decided'
                  ? FilledButton.icon(
                      onPressed: () {
                        _state = 'pending';
                        _load();
                      },
                      icon: const Icon(
                          Icons.hourglass_top_outlined),
                      label: const Text('بانتظار قرارك'),
                    )
                  : const SizedBox.shrink(),
            )
          else
            for (final item in items) ...[
              ModuleCard(
                icon: _typeIcon((item['type'] ?? '').toString()),
                title: (item['title'] ?? '').toString(),
                subtitle: [
                  (item['type_label_ar'] ?? '').toString(),
                  (item['subtitle'] ?? '').toString(),
                  if (item['is_own_request'] == true) 'طلبك أنت',
                  // Item 16 — age badge in plain Arabic.
                  if (_state == 'pending')
                    ageAr(item['created_at'])
                  else ...[
                    (item['status_label_ar'] ?? '').toString(),
                    ageAr(item['reviewed_at']),
                  ],
                ].where((s) => s.isNotEmpty).join(' · '),
                badge: item['amount'] == null
                    ? null
                    : _money(item['amount'], item['currency']),
                onTap: () async {
                  final decided = await context.push<bool>(
                      '/approvals/${item['type']}/${item['id']}');
                  if (!mounted) return;
                  if (decided == true &&
                      _state == 'pending') {
                    setState(() => _decidedLocally
                        .add('${item['type']}/${item['id']}'));
                  }
                },
              ),
              const SizedBox(height: 10),
            ],
          if (items.isNotEmpty)
            LoadMoreFooter(
              shown: items.length,
              total: total,
              loading: _loadingMore,
              onLoadMore: () => _loadMore(items.length),
            ),
        ],
      ),
    );
  }
}

// ─── Detail + decision ───────────────────────────────────────────
class ApprovalDetailScreen extends ConsumerStatefulWidget {
  final String type;
  final int approvalId;
  const ApprovalDetailScreen({
    super.key,
    required this.type,
    required this.approvalId,
  });
  @override
  ConsumerState<ApprovalDetailScreen> createState() =>
      _ApprovalDetailState();
}

class _ApprovalDetailState
    extends ConsumerState<ApprovalDetailScreen> {
  bool _loading = true;
  bool _hasData = false;
  bool _busy = false;
  Object? _error;
  Map<String, dynamic> _approval = const {};
  Map<String, dynamic>? _next;
  int _months = 1;
  int? _paymentMethodId;
  final _amountCtrl = TextEditingController();
  final _conditionCtrl = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _amountCtrl.dispose();
    _conditionCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final data = await ref
          .read(approvalsReportsRepoProvider)
          .approval(widget.type, widget.approvalId);
      if (!mounted) return;
      final approval = _map(data['approval']);
      final methods = _maps(approval['payment_methods']);
      setState(() {
        _approval = approval;
        _next = data['next'] == null
            ? null
            : _map(data['next']);
        _loading = false;
        _paymentMethodId = methods.isEmpty
            ? null
            : (methods.firstWhere(
                    (m) => m['is_default'] == true,
                    orElse: () => methods.first)['id'] as num)
                .toInt();
        if (approval['amount'] != null) {
          _amountCtrl.text =
              (approval['amount'] as num).toStringAsFixed(2);
        }
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  Future<void> _decide(String decision) async {
    final title = (_approval['title'] ?? '').toString();
    final typeLabel = (_approval['type_label_ar'] ?? '').toString();
    String? reason;
    if (decision == 'reject') {
      final ctrl = TextEditingController();
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          scrollable: true,
          title: Text('رفض $typeLabel'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('سيُرفض «$title» ويصل السبب لصاحب الطلب.'),
              const SizedBox(height: 12),
              TextField(
                controller: ctrl,
                maxLines: 3,
                decoration: const InputDecoration(
                  labelText: 'سبب الرفض (إلزامي)',
                  hintText: 'اكتب سببًا واضحًا يساعد صاحب الطلب',
                ),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('تراجع'),
            ),
            FilledButton(
              onPressed: () {
                if (ctrl.text.trim().isEmpty) {
                  ScaffoldMessenger.of(ctx).showSnackBar(
                    const SnackBar(
                        content: Text('سبب الرفض مطلوب قبل التنفيذ.')),
                  );
                  return;
                }
                Navigator.of(ctx).pop(true);
              },
              child: const Text('تأكيد الرفض'),
            ),
          ],
        ),
      );
      reason = ctrl.text.trim();
      ctrl.dispose();
      if (ok != true) return;
    } else {
      final extra = switch (widget.type) {
        'advance' =>
          ' وسيُصرف المبلغ ويُخصم على $_months ${_months == 1 ? 'شهر' : 'شهور'} من الراتب.',
        'cash_custody' => ' وستُصرف العهدة ويُرحّل قيدها.',
        'item_custody' => ' وسيُسلّم العنصر لصاحب الطلب.',
        'purchase_order' => ' وسيصبح أمر شراء معتمدًا.',
        _ => '',
      };
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          scrollable: true,
          title: Text('اعتماد $typeLabel'),
          content: Text('سيُعتمد «$title».$extra'),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('تراجع'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(ctx).pop(true),
              child: const Text('تأكيد الاعتماد'),
            ),
          ],
        ),
      );
      if (ok != true) return;
    }
    setState(() => _busy = true);
    try {
      final result = await ref
          .read(approvalsReportsRepoProvider)
          .decide(
            widget.type,
            widget.approvalId,
            decision: decision,
            reason: reason,
            months: widget.type == 'advance' && decision == 'approve'
                ? _months
                : null,
            paymentMethodId: decision == 'approve'
                ? _paymentMethodId
                : null,
            amount: widget.type == 'cash_custody' &&
                    decision == 'approve'
                ? parseArabicNumber(_amountCtrl.text.trim())
                : null,
            conditionAtHandover:
                widget.type == 'item_custody' &&
                        decision == 'approve'
                    ? _conditionCtrl.text
                    : null,
          );
      if (!mounted) return;
      // أ5 — decision already merges locally (inbox row leaves,
      // next opens); bump badges/myDay/approvals so every other
      // surface reflects it instantly. No optimistic decision:
      // financial approvals wait for the server behind the guard.
      bumpSurfaces([Surfaces.approvals, Surfaces.myDay,
          Surfaces.badges, Surfaces.custody],
          detail: {
            'decided': '${widget.type}/${widget.approvalId}',
          });
      final next = result['next'] == null
          ? null
          : _map(result['next']);
      final message =
          (result['message'] ?? 'تم.').toString();
      if (next == null) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(message)),
        );
        context.pop(true);
        return;
      }
      // Item 16 — sequential approvals: go straight to the
      // next waiting request without bouncing to the list.
      final goNext = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          scrollable: true,
          title: const Text('تم القرار'),
          content: Text(
            '$message\n\nالتالي بانتظار قرارك: '
            '${next['type_label_ar']} — ${next['title']}',
            style: const TextStyle(height: 1.7),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('رجوع للقائمة'),
            ),
            FilledButton.icon(
              onPressed: () => Navigator.pop(ctx, true),
              icon: const Icon(Icons.skip_next_outlined),
              label: const Text('التالي'),
            ),
          ],
        ),
      );
      if (!mounted) return;
      if (goNext == true) {
        context.replace(
            '/approvals/${next['type']}/${next['id']}');
      } else {
        context.pop(true);
      }
    } catch (e) {
      if (!mounted) return;
      setState(() => _busy = false);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(e is ApiException && e.message.isNotEmpty
              ? e.userMessage
              : 'تعذّر تنفيذ القرار. حاول مرة أخرى.'),
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && !_hasData) {
      return const SkeletonList(rows: 5);
    }
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
        children: [
          _title('الطلب', 'تعذّر تحميل تفاصيل الطلب.'),
          ModuleCard(
            icon: Icons.fact_check_outlined,
            title: 'رجوع إلى الموافقات',
            subtitle: 'كل ما ينتظر قرارك',
            onTap: () => context.go('/approvals'),
          ),
          RetryButton(onRetry: _load),
        ],
      );
    }
    final rows = _maps(_approval['detail_rows']);
    final items = _maps(_approval['items']);
    final methods = _maps(_approval['payment_methods']);
    final canDecide = _approval['can_decide'] == true;
    return ListView(
      padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
      children: [
        _title(
          (_approval['title'] ?? 'طلب').toString(),
          '${_approval['type_label_ar']} · ${_approval['status_label_ar']}'
          '${_approval['is_own_request'] == true ? ' · هذا طلبك أنت' : ''}'
          '${ageAr(_approval['created_at']).isNotEmpty ? ' · قُدّم ${ageAr(_approval['created_at'])}' : ''}',
        ),
        if (((_approval['context_ar'] as List?) ?? const [])
            .isNotEmpty) ...[
          SectionCard(
            icon: Icons.person_search_outlined,
            title: 'سياق صاحب الطلب',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final line
                    in ((_approval['context_ar'] as List?) ??
                        const []))
                  Padding(
                    padding:
                        const EdgeInsets.symmetric(vertical: 3),
                    child: Text('• $line',
                        style: const TextStyle(
                          color: BrandColors.slate700,
                          fontSize: 13,
                          height: 1.6,
                        )),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 14),
        ],
        SectionCard(
          icon: _typeIcon(widget.type),
          title: 'تفاصيل الطلب',
          child: Column(
            children: [
              for (final row in rows)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 6),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      SizedBox(
                        width: 120,
                        child: Text((row['label_ar'] ?? '').toString(),
                            style: const TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 12.5,
                              fontWeight: FontWeight.w700,
                            )),
                      ),
                      Expanded(
                        child: Text((row['value'] ?? '').toString(),
                            style: const TextStyle(
                              color: BrandColors.navy900,
                              fontSize: 13,
                              fontWeight: FontWeight.w600,
                              height: 1.6,
                            )),
                      ),
                    ],
                  ),
                ),
              if (items.isNotEmpty) ...[
                const Divider(),
                for (final item in items)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    leading: const Icon(Icons.inventory_2_outlined,
                        color: BrandColors.emerald700),
                    title: Text((item['description'] ?? '').toString()),
                    subtitle: Text(
                        'الكمية ${item['quantity']} × ${item['unit_price']}'),
                    trailing: Text(_money(
                        item['line_total'], _approval['currency'])),
                  ),
              ],
            ],
          ),
        ),
        if (canDecide) ...[
          const SizedBox(height: 14),
          if (widget.type == 'advance')
            SectionCard(
              icon: Icons.calendar_month_outlined,
              title: 'شروط الصرف',
              subtitle:
                  'يُخصم القسط الشهري من الراتب حتى سداد السلفة كاملة.',
              child: Column(
                children: [
                  Row(
                    children: [
                      const Expanded(child: Text('عدد شهور الخصم')),
                      IconButton(
                        icon: const Icon(Icons.remove_circle_outline),
                        onPressed: _months > 1
                            ? () => setState(() => _months--)
                            : null,
                      ),
                      Text('$_months',
                          style: const TextStyle(
                            fontSize: 17,
                            fontWeight: FontWeight.w900,
                            color: BrandColors.navy900,
                          )),
                      IconButton(
                        icon: const Icon(Icons.add_circle_outline),
                        onPressed: _months < 24
                            ? () => setState(() => _months++)
                            : null,
                      ),
                    ],
                  ),
                  if (_approval['amount'] != null)
                    Text(
                      'القسط الشهري تقريبًا ${_money((_approval['amount'] as num) / _months, _approval['currency'])}',
                      style: const TextStyle(
                          color: BrandColors.slate500, fontSize: 12.5),
                    ),
                ],
              ),
            ),
          if (widget.type == 'cash_custody')
            SectionCard(
              icon: Icons.account_balance_wallet_outlined,
              title: 'مبلغ الصرف',
              subtitle:
                  'يمكنك اعتماد مبلغ مختلف عن المطلوب؛ يبقى المبلغ الأصلي محفوظًا في الطلب.',
              child: TextField(
                controller: _amountCtrl,
                keyboardType:
                    const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(
                  labelText: 'المبلغ المعتمد للصرف',
                ),
              ),
            ),
          if (widget.type == 'item_custody')
            SectionCard(
              icon: Icons.handshake_outlined,
              title: 'حالة العنصر عند التسليم',
              child: TextField(
                controller: _conditionCtrl,
                decoration: const InputDecoration(
                  hintText: 'مثال: سليم مع الشاحن والحقيبة',
                ),
              ),
            ),
          if (methods.isNotEmpty) ...[
            const SizedBox(height: 14),
            SectionCard(
              icon: Icons.payments_outlined,
              title: 'طريقة الصرف',
              child: DropdownButtonFormField<int>(
                isExpanded: true,
                initialValue: _paymentMethodId,
                items: [
                  for (final m in methods)
                    DropdownMenuItem<int>(
                      value: (m['id'] as num).toInt(),
                      child: Text((m['name'] ?? '').toString()),
                    ),
                ],
                onChanged: (v) =>
                    setState(() => _paymentMethodId = v),
              ),
            ),
          ],
          const SizedBox(height: 18),
          FilledButton.icon(
            onPressed: _busy ? null : () => _decide('approve'),
            icon: const Icon(Icons.check_circle_outline),
            label: const Text('اعتماد الطلب'),
            style: FilledButton.styleFrom(
              backgroundColor: BrandColors.emerald600,
              minimumSize: const Size.fromHeight(52),
            ),
          ),
          const SizedBox(height: 10),
          OutlinedButton.icon(
            onPressed: _busy ? null : () => _decide('reject'),
            icon: const Icon(Icons.cancel_outlined),
            label: const Text('رفض بسبب'),
            style: OutlinedButton.styleFrom(
              foregroundColor: BrandColors.red700,
              minimumSize: const Size.fromHeight(52),
            ),
          ),
        ] else ...[
          const SizedBox(height: 14),
          SectionCard(
            icon: Icons.task_alt_outlined,
            title: 'هذا الطلب محسوم',
            subtitle: [
              'لا يحتاج قرارًا آخر؛ يظهر هنا للمراجعة فقط.',
              if (hasText(_approval['reviewed_by_name']))
                'حسمه ${_approval['reviewed_by_name']}'
                    '${ageAr(_approval['reviewed_at']).isNotEmpty ? ' ${ageAr(_approval['reviewed_at'])}' : ''}.',
              if (hasText(_approval['review_note']))
                'السبب/الملاحظة: ${_approval['review_note']}',
            ].join(' '),
            child: const SizedBox.shrink(),
          ),
        ],
        if (_next != null) ...[
          const SizedBox(height: 14),
          OutlinedButton.icon(
            onPressed: _busy
                ? null
                : () => context.replace(
                    '/approvals/${_next!['type']}/${_next!['id']}'),
            icon: const Icon(Icons.skip_next_outlined),
            label: Text(
                'التالي: ${_next!['type_label_ar']} — ${_next!['title']}'),
            style: OutlinedButton.styleFrom(
                minimumSize: const Size.fromHeight(50)),
          ),
        ],
              ],
    );
  }
}
