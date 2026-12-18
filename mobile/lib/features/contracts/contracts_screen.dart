// MARSOUD-MOBILE-CONTRACTS-01 — contracts (batch 3).
//
// Approved prototype identity: emerald/navy, Rubik, dashboard
// indicators + search + filter chips (الكل / بانتظار مراجعة
// العميل / قيد التنفيذ لدينا / بانتظار سداد / متأخرة), contract
// cards, upcoming payments, sprint cards with task progress and
// acceptance items, payments with their invoices, acceptance
// minutes. Material icons only (no emoji). Every card opens a
// real screen. Recording a client reply or delivering a sprint
// always goes through an explicit confirmation dialog; an
// override (acceptance before delivery / unmet items, delivery
// past the gate) asks for a documented reason and the server
// refuses undocumented overrides — nothing is silently forced.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../utils/format.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/contracts_repository.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/gradient_button.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

Map<String, dynamic> _map(Object? v) =>
    (v as Map?)?.cast<String, dynamic>() ?? const {};

List<Map<String, dynamic>> _maps(Object? v) =>
    ((v as List?) ?? const []).cast<Map<String, dynamic>>();

String _money(Object? v, Object? currency) => moneyAr(v, currency);

String _labelAr(Object? value, [String fallback = 'حالة أخرى']) =>
    textOr(value, fallback);

String _invoiceStatusAr(Object? raw) => switch ('$raw') {
      'DRAFT' || 'draft' => 'مسودة',
      'SENT' || 'sent' => 'مرسلة',
      'PARTIALLY_PAID' || 'partially_paid' || 'partial' =>
        'مدفوعة جزئيًا',
      'PAID' || 'paid' => 'مدفوعة',
      'OVERDUE' || 'overdue' => 'متأخرة',
      'CANCELLED' || 'CANCELED' || 'cancelled' || 'canceled' =>
        'ملغاة',
      'VOIDED' || 'voided' => 'ملغاة',
      'REFUNDED' || 'refunded' => 'مستردة',
      _ => 'حالة أخرى',
    };

String _minuteKindAr(Object? raw) => switch ('$raw') {
      'sprint' => 'محضر قبول سبرنت',
      'final' => 'محضر قبول نهائي',
      'partial' => 'محضر قبول جزئي',
      'payment' => 'محضر مرتبط بدفعة',
      _ => 'محضر قبول',
    };

String _dateTimeAr(Object? raw) {
  final text = textOr(raw, '');
  if (text.isEmpty) return 'بدون تاريخ مسجل';
  final rel = relativeDateTimeAr(text);
  return rel.isEmpty ? 'بدون تاريخ مسجل' : rel;
}

({IconData icon, Color color}) _eventStyle(String type) {
  if (type.contains('accepted') || type.contains('minute')) {
    return (icon: Icons.verified_outlined, color: BrandColors.emerald600);
  }
  if (type.contains('deliver')) {
    return (icon: Icons.send_outlined, color: BrandColors.blue700);
  }
  if (type.contains('rework') ||
      type.contains('feedback') ||
      type.contains('overdue')) {
    return (icon: Icons.bug_report_outlined, color: BrandColors.red700);
  }
  if (type.contains('payment') || type.contains('invoice')) {
    return (
      icon: Icons.payments_outlined,
      color: BrandColors.amber700
    );
  }
  if (type.contains('change')) {
    return (
      icon: Icons.change_circle_outlined,
      color: BrandColors.navy700
    );
  }
  if (type.contains('portal') || type.contains('weekly') ||
      type.contains('reminder')) {
    return (icon: Icons.mail_outline, color: BrandColors.slate500);
  }
  if (type.contains('acceptance')) {
    return (
      icon: Icons.fact_check_outlined,
      color: BrandColors.emerald700
    );
  }
  if (type.contains('sprint') || type.contains('task')) {
    return (
      icon: Icons.rocket_launch_outlined,
      color: BrandColors.navy700
    );
  }
  return (icon: Icons.history_outlined, color: BrandColors.slate500);
}


Widget _tag(String label, Color bg, Color fg) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(label,
          style: TextStyle(
            color: fg,
            fontSize: 10.5,
            fontWeight: FontWeight.w800,
          )),
    );

Widget _bucketTag(Map<String, dynamic> contract) {
  switch (contract['bucket']) {
    case 'waiting_client':
      return _tag('بانتظار مراجعة العميل', BrandColors.amber50,
          BrandColors.amber700);
    case 'waiting_us':
      return _tag('قيد التنفيذ لدينا', BrandColors.blue100,
          BrandColors.blue700);
    case 'waiting_payment':
      return _tag('بانتظار سداد', BrandColors.red50,
          BrandColors.red700);
    default:
      return _tag(_labelAr(contract['status_label_ar']),
          BrandColors.emerald50, BrandColors.emerald700);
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

String _errorText(Object? e, String fallback) {
  if (e is ApiException && e.message.isNotEmpty) return e.userMessage;
  return fallback;
}

Widget _progressBar(int pct) => ClipRRect(
      borderRadius: BorderRadius.circular(999),
      child: LinearProgressIndicator(
        value: (pct.clamp(0, 100)) / 100,
        minHeight: 7,
        backgroundColor: BrandColors.slate100,
        valueColor:
            const AlwaysStoppedAnimation(BrandColors.emerald600),
      ),
    );

// ─── Contracts board + list ──────────────────────────────────────
const _filters = <(String, String)>[
  ('all', 'الكل'),
  ('waiting_client', 'بانتظار مراجعة العميل'),
  ('waiting_us', 'قيد التنفيذ لدينا'),
  ('waiting_payment', 'بانتظار سداد'),
  ('overdue', 'متأخرة'),
];

class ContractsScreen extends ConsumerStatefulWidget {
  const ContractsScreen({super.key});
  @override
  ConsumerState<ContractsScreen> createState() => _ContractsState();
}

class _ContractsState extends ConsumerState<ContractsScreen> {
  String _filter = 'all';
  String _q = '';
  bool _loading = true;
  bool _hasData = false;
  bool _loadingMore = false;
  Object? _error;
  Map<String, dynamic> _data = const {};
  final List<Map<String, dynamic>> _extra = [];

  void Function()? _unlisten;

  @override
  void initState() {
    super.initState();
    _unlisten = SurfaceBus.instance.listen(Surfaces.contracts, () {
      if (!mounted) return;
      final brief = (SurfaceBus.instance
              .lastDetail(Surfaces.contracts)?['contract'] as Map?)
          ?.cast<String, dynamic>();
      if (brief != null && _hasData) {
        setState(() {
          final rows = _maps(_data['contracts'])
              .map((r) => r['id'] == brief['id']
                  ? {...r, ...brief}
                  : r)
              .toList();
          _data = {..._data, 'contracts': rows};
        });
        // Counts/stats may have moved; refresh silently behind.
        _load(silent: true);
      } else {
        _load(silent: true);
      }
    });
    _load();
  }

  @override
  void dispose() {
    _unlisten?.call();
    super.dispose();
  }

  Future<void> _load({bool silent = false}) async {
    if (!_hasData && !silent) {
      final cached = await ref.read(apiClientProvider).peekCache(
            'contracts',
            query: {
              'filter': _filter,
              'limit': 50,
              'offset': 0,
              if (_q.trim().isNotEmpty) 'q': _q.trim(),
            },
          );
      if (cached != null && mounted && !_hasData) {
        setState(() {
          _data = cached;
          _hasData = true;
        });
      }
    }
    if (!mounted) return;
    setState(() {
      _loading = true;
      _error = null;
      _extra.clear();
    });
    try {
      final data = await ref.read(contractsRepoProvider).contracts(
            filter: _filter,
            q: _q,
          );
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
      final data = await ref.read(contractsRepoProvider).contracts(
            filter: _filter,
            q: _q,
            offset: shown,
          );
      if (!mounted) return;
      setState(() => _extra.addAll(_maps(data['contracts'])));
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(_errorText(e, 'تعذّر تحميل المزيد.')),
            backgroundColor: Colors.red.shade600));
      }
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  // MARSOUD-MOBILE-UX18-01 (item 9) — every KPI card opens
  // its own filter instead of being a dead number.
  Widget _kpi(String label, Object? value, IconData icon,
          String filterKey) =>
      Expanded(
        child: Material(
          color: Colors.white,
          borderRadius: BorderRadius.circular(16),
          child: InkWell(
            onTap: () {
              _filter = filterKey;
              _load();
            },
            borderRadius: BorderRadius.circular(16),
            child: Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: Colors.white,
            border: Border.all(color: BrandColors.slate200),
            borderRadius: BorderRadius.circular(16),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(icon, size: 18, color: BrandColors.emerald600),
              const SizedBox(height: 6),
              Text('${(value as num?)?.toInt() ?? 0}',
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 18,
                    fontWeight: FontWeight.w900,
                  )),
              Text(label,
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                  )),
              const SizedBox(height: 4),
              const Text('اضغط لعرضها',
                  style: TextStyle(
                      color: BrandColors.emerald700,
                      fontSize: 10,
                      fontWeight: FontWeight.w700)),
            ],
          ),
            ),
          ),
        ),
      );

  Widget _contractCard(Map<String, dynamic> contract) {
    final resp = _map(contract['responsibility']);
    final nextPayment = _map(contract['next_payment']);
    final pct = (contract['progress_pct'] as num?)?.toInt() ?? 0;
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(18),
      child: InkWell(
        onTap: () => context.push('/contracts/${contract['id']}'),
        borderRadius: BorderRadius.circular(18),
        child: Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            border: Border.all(color: BrandColors.slate200),
            borderRadius: BorderRadius.circular(18),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Text(
                      (contract['title'] ?? '').toString(),
                      style: const TextStyle(
                        color: BrandColors.navy900,
                        fontSize: 14.5,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                  _bucketTag(contract),
                ],
              ),
              const SizedBox(height: 4),
              Text(
                [
                  (contract['customer_name'] ?? '').toString(),
                  if ((contract['contract_number'] ?? '')
                      .toString()
                      .isNotEmpty)
                    (contract['contract_number']).toString(),
                  _money(contract['value'], contract['currency']),
                ].where((s) => s.isNotEmpty).join(' · '),
                style: const TextStyle(
                  color: BrandColors.slate500,
                  fontSize: 12,
                ),
              ),
              const SizedBox(height: 10),
              _progressBar(pct),
              const SizedBox(height: 6),
              Text(
                'تقدم المهام $pct% '
                '(${contract['tasks_done']}/${contract['tasks_total']})'
                ' · ${_labelAr(resp['label_ar'], 'المسؤولية غير محددة')}',
                style: const TextStyle(
                  color: BrandColors.slate700,
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
              if (nextPayment.isNotEmpty) ...[
                const SizedBox(height: 6),
                Text(
                  'الدفعة التالية: '
                  '${(nextPayment['title'] ?? '').toString()} — '
                  '${_money(nextPayment['amount'], nextPayment['currency'])}'
                  ' (${_labelAr(nextPayment['status_label_ar'])})',
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 12,
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final stats = _map(_data['stats']);
    final counts = _map(_data['filter_counts']);
    final contracts = [..._maps(_data['contracts']), ..._extra];
    final total = (_data['total'] as num?)?.toInt() ?? contracts.length;
    final upcoming = _maps(_data['upcoming_payments']);
    // ب4 — sliver builder: contract cards build lazily instead
    // of the whole page at once.
    return RefreshIndicator(
      onRefresh: _load,
      child: CustomScrollView(
        key: const PageStorageKey('contracts-list'),
        slivers: [
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(14, 14, 14, 0),
            sliver: SliverList.list(children: [
          RefreshingBar(visible: _loading && _hasData),
          Builder(builder: (context) {
            final stamp = cacheStampOf(_data);
            return LastUpdatedStamp(
                savedAt: stamp.$1, cached: stamp.$2);
          }),
          _title('العقود وتشغيل المشاريع',
              'سبرنتات التسليم ومراجعات العميل والدفعات — من يستحق الكرة عنده الآن.'),
          if (_loading && !_hasData)
            const SkeletonList(rows: 5)
          else if (_error != null && !_hasData)
            SectionCard(
              icon: Icons.lock_outline,
              title: 'العقود غير متاحة لحسابك الآن',
              subtitle: _error is ApiException &&
                      (_error as ApiException).status == 403
                  ? 'صلاحيتك أو باقة شركتك لا تشمل العقود. '
                      'اطلب تفعيلها من مدير الشركة.'
                  : _errorText(_error,
                      'تعذّر تحميل العقود.'),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
    ModuleCard(
                    icon: Icons.folder_outlined,
                    title: 'المشاريع',
                    subtitle: 'تابع مشاريع الشركة ومهامها',
                    onTap: () => context.go('/projects'),
                  ),
                  RetryButton(onRetry: _load),
                ],
              ),
            )
          else ...[
            Row(children: [
              _kpi('عقود نشطة', stats['active'],
                  Icons.description_outlined, 'all'),
              const SizedBox(width: 10),
              _kpi('بانتظار مراجعة العميل',
                  stats['waiting_client_review'],
                  Icons.rate_review_outlined, 'waiting_client'),
            ]),
            const SizedBox(height: 10),
            Row(children: [
              _kpi('قيد التنفيذ لدينا', stats['waiting_us'],
                  Icons.engineering_outlined, 'waiting_us'),
              const SizedBox(width: 10),
              _kpi('بانتظار سداد', stats['waiting_payment'],
                  Icons.payments_outlined, 'waiting_payment'),
            ]),
            const SizedBox(height: 14),
            InstantSearchField(
              hint: 'ابحث بعنوان العقد أو العميل أو الرقم',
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
                  for (final (key, label) in _filters)
                    Padding(
                      padding: const EdgeInsetsDirectional.only(end: 8),
                      child: ChoiceChip(
                        label: Text(
                            '$label (${(counts[key] as num?)?.toInt() ?? 0})'),
                        selected: _filter == key,
                        onSelected: (_) {
                          _filter = key;
                          _load();
                        },
                      ),
                    ),
                ],
              ),
            ),
            const SizedBox(height: 14),
            if (contracts.isEmpty)
              SectionCard(
                icon: Icons.description_outlined,
                title: _q.isNotEmpty || _filter != 'all'
                    ? 'لا عقود مطابقة'
                    : 'لا عقود بعد',
                subtitle: _q.isNotEmpty || _filter != 'all'
                    ? 'جرّب بحثًا آخر أو فلتر «الكل» لعرض كل عقود الشركة.'
                    : 'أنشئ أول عقد من الويب (العقود وتشغيل المشاريع) '
                        'بعميل وسبرنتات ودفعات، وبعد تفعيله تظهر هنا '
                        'متابعة التسليم والقبول والدفعات.',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (_q.isNotEmpty || _filter != 'all') ...[
                      FilledButton.icon(
                        onPressed: () {
                          _q = '';
                          _filter = 'all';
                          _load();
                        },
                        icon: const Icon(Icons.clear_all),
                        label: const Text('عرض كل العقود'),
                      ),
                      const SizedBox(height: 10),
                    ],
                    ModuleCard(
                      icon: Icons.people_outline,
                      title: 'العملاء',
                      subtitle: 'عملاء شركتك الذين تُبنى عقودهم',
                      onTap: () => context.go('/customers'),
                    ),
                  ],
                ),
              )
            else
              const SizedBox.shrink(),
            ],
            ]),
          ),
          if (_hasData && contracts.isNotEmpty) ...[
            SliverPadding(
              padding: const EdgeInsets.symmetric(horizontal: 14),
              sliver: SliverList.builder(
                itemCount: contracts.length,
                itemBuilder: (_, i) => Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: _contractCard(contracts[i]),
                ),
              ),
            ),
            SliverPadding(
              padding: const EdgeInsets.symmetric(horizontal: 14),
              sliver: SliverToBoxAdapter(
                child: LoadMoreFooter(
                  shown: contracts.length,
                  total: total,
                  loading: _loadingMore,
                  onLoadMore: () => _loadMore(contracts.length),
                ),
              ),
            ),
          ],
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(14, 0, 14, 28),
            sliver: SliverList.list(children: [
            if (upcoming.isNotEmpty) ...[
              const SizedBox(height: 6),
              const Text('دفعات قادمة',
                  style: TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 15,
                    fontWeight: FontWeight.w800,
                  )),
              const SizedBox(height: 10),
              for (final row in upcoming) ...[
                ModuleCard(
                  icon: Icons.payments_outlined,
                  title:
                      '${(row['contract_title'] ?? '').toString()} — '
                      '${(_map(row['payment'])['title'] ?? '').toString()}',
                  subtitle:
                      '${_money(row['amount'], row['currency'])}'
                      '${(row['date'] ?? '').toString().isNotEmpty ? ' · متوقعة ${relativeDateAr(row['date'])}' : ''}'
                      ' · ${_labelAr(_map(row['payment'])['status_label_ar'])}',
                  onTap: () =>
                      context.push('/contracts/${row['contract_id']}'),
                ),
                const SizedBox(height: 10),
              ],
            ],
            ]),
          ),
        ],
      ),
    );
  }
}

// ─── Contract detail ─────────────────────────────────────────────
class ContractDetailScreen extends ConsumerStatefulWidget {
  final int contractId;
  const ContractDetailScreen({super.key, required this.contractId});
  @override
  ConsumerState<ContractDetailScreen> createState() =>
      _ContractDetailState();
}

class _ContractDetailState
    extends ConsumerState<ContractDetailScreen> {
  bool _loading = true;
  bool _hasData = false;
  bool _busy = false;
  final Set<int> _togglingAcceptance = {};
  Object? _error;
  Map<String, dynamic> _data = const {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await ref
          .read(contractsRepoProvider)
          .contract(widget.contractId);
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

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(text)));
  }

  /// Explicit confirmation dialog (manual-action guard): shows
  /// exactly what will happen; nothing runs without «تأكيد».
  Future<bool> _confirm(String title, String body) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        scrollable: true,
        title: Text(title),
        content: Text(body),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('تأكيد'),
          ),
        ],
      ),
    );
    return ok == true;
  }

  /// Documented-reason prompt for overrides; null = cancelled.
  Future<String?> _askReason(String title, String why) async {
    final controller = TextEditingController();
    String? error;
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, setDialog) => AlertDialog(
        scrollable: true,
        title: Text(title),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(why),
            const SizedBox(height: 12),
            TextField(
              controller: controller,
              autofocus: true,
              maxLines: 3,
              decoration: InputDecoration(
                hintText: 'سبب موثق يُحفظ في سجل العقد',
                errorText: error,
              ),
              onChanged: (_) => setDialog(() => error = null),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            onPressed: () {
              // Item 10: validate inside, keep the typed text.
              if (controller.text.trim().isEmpty) {
                setDialog(() => error = 'اكتب السبب الموثق أولًا.');
                return;
              }
              Navigator.pop(context, true);
            },
            child: const Text('حفظ وتنفيذ'),
          ),
        ],
        ),
      ),
    );
    if (ok != true) return null;
    return controller.text.trim();
  }

  Future<void> _run(Future<Map<String, dynamic>> Function() action,
      String fallback) async {
    setState(() => _busy = true);
    try {
      final result = await action();
      // أ5 — external/financial action waited behind the confirm
      // guard; now merge contract+sprint+due payments+minute
      // from the response itself, no second GET. Acceptance
      // creates draft invoices server-side, so invoices/myDay/
      // badges are bumped too.
      if (mounted) {
        setState(() {
          final sprint = _map(result['sprint']);
          final sprints = _maps(_data['sprints'])
              .map((sp) => sp['id'] == sprint['id']
                  ? {...sp, ...sprint}
                  : sp)
              .toList();
          final payments = _maps(_data['payments']);
          for (final due in _maps(result['due_payments'])) {
            final i =
                payments.indexWhere((pay) => pay['id'] == due['id']);
            if (i >= 0) {
              payments[i] = {...payments[i], ...due};
            } else {
              payments.add(due);
            }
          }
          final minutes = _maps(_data['minutes']);
          final minute = _map(result['minute']);
          if (minute.isNotEmpty &&
              !minutes.any((m) => m['id'] == minute['id'])) {
            minutes.add(minute);
          }
          _data = {
            ..._data,
            if (_map(result['contract']).isNotEmpty)
              'contract': {
                ..._map(_data['contract']),
                ..._map(result['contract']),
              },
            'sprints': sprints,
            'payments': payments,
            'minutes': minutes,
          };
        });
      }
      bumpSurfaces(
          [Surfaces.contracts, Surfaces.invoices, Surfaces.myDay,
           Surfaces.badges],
          detail: {'contract': _map(result['contract'])});
      _snack((result['message'] ?? 'تم التنفيذ.').toString());
    } catch (e) {
      _snack(_errorText(e, fallback));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _toggleAcceptance(
      Map<String, dynamic> item, bool target) async {
    final id = (item['id'] as num?)?.toInt();
    if (id == null || _togglingAcceptance.contains(id)) return;
    final previous = item['is_met'] == true;
    final previousMetAt = item['met_at'];
    setState(() {
      item['is_met'] = target;
      _togglingAcceptance.add(id);
    });
    try {
      final result = await ref
          .read(contractsRepoProvider)
          .toggleAcceptance(widget.contractId, id, target);
      final saved = _map(result['item']);
      if (!mounted) return;
      setState(() {
        item['is_met'] = saved['is_met'] == true;
        item['met_at'] = saved['met_at'];
        _togglingAcceptance.remove(id);
      });
      _snack(target
          ? 'تم تعليم بند القبول كمُتحقق وحفظه.'
          : 'تم إلغاء تحقق بند القبول وحفظه.');
    } catch (e) {
      if (!mounted) return;
      setState(() {
        item['is_met'] = previous;
        item['met_at'] = previousMetAt;
        _togglingAcceptance.remove(id);
      });
      _snack(_errorText(e, 'تعذّر حفظ بند القبول. حاول مرة أخرى.'));
    }
  }

  Future<void> _deliver(Map<String, dynamic> sprint) async {
    final blockers = ((sprint['delivery_blockers'] as List?) ?? const [])
        .map((e) => e.toString())
        .toList();
    final name = (sprint['name_ar'] ?? sprint['title']).toString();
    if (!await _confirm(
      'تسليم السبرنت للعميل',
      'سيُسلّم «$name» للعميل وتبدأ مهلة مراجعته، '
          'ويصله إشعار التسليم حسب إعدادات العقد.',
    )) {
      return;
    }
    String? reason;
    if (blockers.isNotEmpty) {
      reason = await _askReason(
        'تجاوز بوابة التسليم',
        'بوابة التسليم تمنع التسليم الآن: ${blockers.join('، ')}. '
            'التجاوز يحتاج سببًا موثقًا يُحفظ في سجل العقد.',
      );
      if (reason == null) return;
      if (reason.isEmpty) {
        _snack('تجاوز بوابة التسليم يحتاج سببًا موثقًا.');
        return;
      }
    }
    await _run(
      () => ref.read(contractsRepoProvider).deliver(
            widget.contractId,
            (sprint['id'] as num).toInt(),
            force: blockers.isNotEmpty,
            guardReason: reason,
          ),
      'تعذّر تسليم السبرنت.',
    );
  }

  Future<void> _replyAccepted(Map<String, dynamic> sprint) async {
    final name = (sprint['name_ar'] ?? sprint['title']).toString();
    final items = _maps(sprint['acceptance_items']);
    final unmet = items.where((i) => i['is_met'] != true).length;
    final inReview = sprint['can_reply'] == true;
    if (!await _confirm(
      'تسجيل قبول العميل',
      'سيُسجّل قبول العميل لـ«$name»: تُقبل السبرنت، وتستحق '
          'الدفعات المرتبطة بها، وتتولد فواتيرها المسودة '
          '(السداد خلال مهلة العقد من الإصدار)، ويصدر محضر قبول.',
    )) {
      return;
    }
    String? reason;
    final overrides = <String>[
      if (!inReview) 'قبول قبل التسليم/دورة المراجعة',
      if (unmet > 0) '$unmet بند قبول غير متحقق',
    ];
    if (overrides.isNotEmpty) {
      reason = await _askReason(
        'تجاوز موثق مطلوب',
        'هذا القبول تجاوز للمسار الطبيعي (${overrides.join('، ')}). '
            'اكتب السبب الموثق ليُحفظ في سجل العقد.',
      );
      if (reason == null) return;
      if (reason.isEmpty) {
        _snack('القبول المتجاوز يحتاج سببًا موثقًا.');
        return;
      }
    }
    await _run(
      () => ref.read(contractsRepoProvider).reply(
            widget.contractId,
            (sprint['id'] as num).toInt(),
            replyType: 'accepted',
            guardReason: reason,
          ),
      'تعذّر تسجيل قبول العميل.',
    );
  }

  Future<void> _replyIssues(
      Map<String, dynamic> sprint, String replyType) async {
    final isChange = replyType == 'change_request';
    final name = (sprint['name_ar'] ?? sprint['title']).toString();
    final textController = TextEditingController();
    final daysController = TextEditingController(text: '3');
    String? textError;
    String? daysError;
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, setDialog) => AlertDialog(
        scrollable: true,
        title: Text(isChange
            ? 'طلب تغيير من العميل'
            : 'ملاحظات عيوب من العميل'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('على سبرنت «$name» — ستُفتح دورة إصلاح '
                'وتُنشأ مهمة داخلية بالملاحظات.'),
            const SizedBox(height: 12),
            TextField(
              controller: textController,
              autofocus: true,
              maxLines: 4,
              decoration: InputDecoration(
                hintText: isChange
                    ? 'نص طلب التغيير كما وصلك من العميل'
                    : 'نص ملاحظات العميل كما وصلك',
                errorText: textError,
              ),
              onChanged: (_) => setDialog(() => textError = null),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: daysController,
              keyboardType: TextInputType.number,
              decoration: InputDecoration(
                labelText: 'أيام الإصلاح (أيام عمل)',
                errorText: daysError,
              ),
              onChanged: (_) => setDialog(() => daysError = null),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            onPressed: () {
              // Item 10: validate inside the dialog so the
              // typed notes are never lost.
              if (textController.text.trim().isEmpty) {
                setDialog(() =>
                    textError = 'اكتب نص ملاحظات العميل أولًا.');
                return;
              }
              final days = parseArabicInt(daysController.text);
              if (days == null || days <= 0) {
                setDialog(() => daysError =
                    'أيام الإصلاح يجب أن تكون رقمًا أكبر من صفر.');
                return;
              }
              Navigator.pop(context, true);
            },
            child: const Text('تأكيد التسجيل'),
          ),
        ],
        ),
      ),
    );
    if (ok != true) return;
    await _run(
      () => ref.read(contractsRepoProvider).reply(
            widget.contractId,
            (sprint['id'] as num).toInt(),
            replyType: replyType,
            issuesText: textController.text,
            fixDays: parseArabicInt(daysController.text) ?? 0,
          ),
      'تعذّر تسجيل رد العميل.',
    );
  }

  bool _isFinished(Map<String, dynamic> s) =>
      s['status'] == 'accepted' || s['status'] == 'cancelled';

  List<Map<String, dynamic>> _finishedSprints(
          List<Map<String, dynamic>> sprints) =>
      sprints.where(_isFinished).toList();

  List<Map<String, dynamic>> _currentSprints(
      List<Map<String, dynamic>> sprints) {
    final open = sprints.where((s) => !_isFinished(s)).toList();
    if (open.isEmpty) return const [];
    final active =
        open.where((s) => s['status'] != 'planned').toList();
    return active.isNotEmpty ? active : [open.first];
  }

  List<Map<String, dynamic>> _upcomingSprints(
      List<Map<String, dynamic>> sprints) {
    final current = _currentSprints(sprints).toSet();
    return sprints
        .where((s) => !_isFinished(s) && !current.contains(s))
        .toList();
  }

  Widget _sprintCard(Map<String, dynamic> sprint, bool canManage) {
    final items = _maps(sprint['acceptance_items']);
    final deliveries = _maps(sprint['deliveries']);
    final pct = (sprint['progress_pct'] as num?)?.toInt() ?? 0;
    final status = (sprint['status'] ?? '').toString();
    final settled = status == 'accepted' || status == 'cancelled';
    return SectionCard(
      icon: Icons.rocket_launch_outlined,
      title: (sprint['name_ar'] ?? sprint['title']).toString(),
      subtitle: [
        _labelAr(sprint['status_label_ar']),
        if ((sprint['forecast_end'] ?? '').toString().isNotEmpty)
          'التسليم المتوقع ${relativeDateAr(sprint['forecast_end'])}',
        if ((sprint['review_deadline'] ?? '').toString().isNotEmpty)
          'مهلة المراجعة ${relativeDateAr(sprint['review_deadline'])}',
      ].where((s) => s.isNotEmpty).join(' · '),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if ((sprint['goal'] ?? '').toString().isNotEmpty) ...[
            Text((sprint['goal']).toString(),
                style: const TextStyle(
                  color: BrandColors.slate700,
                  fontSize: 12.5,
                  height: 1.6,
                )),
            const SizedBox(height: 10),
          ],
          _progressBar(pct),
          const SizedBox(height: 6),
          Text(
            'تقدم المهام الداخلية $pct% '
            '(${sprint['tasks_done']}/${sprint['tasks_total']})',
            style: const TextStyle(
              color: BrandColors.slate500,
              fontSize: 12,
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 12),
          const Text('بنود القبول',
              style: TextStyle(
                color: BrandColors.navy900,
                fontSize: 13,
                fontWeight: FontWeight.w800,
              )),
          const SizedBox(height: 6),
          if (items.isEmpty)
            const Text(
              'لا بنود قبول بعد — أضفها من الويب قبل التسليم '
              'حتى يعرف العميل على ماذا يقبل.',
              style: TextStyle(
                  color: BrandColors.slate500, fontSize: 12),
            )
          else
            for (final item in items)
              Container(
                margin: const EdgeInsets.only(bottom: 8),
                decoration: BoxDecoration(
                  color: item['is_met'] == true
                      ? BrandColors.emerald50
                      : BrandColors.slate50,
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(
                    color: item['is_met'] == true
                        ? BrandColors.emerald100
                        : BrandColors.slate200,
                  ),
                ),
                child: CheckboxListTile(
                  dense: true,
                  contentPadding:
                      const EdgeInsets.symmetric(horizontal: 8),
                  controlAffinity: ListTileControlAffinity.leading,
                  value: item['is_met'] == true,
                  onChanged: (!canManage ||
                          _togglingAcceptance
                              .contains((item['id'] as num?)?.toInt()))
                      ? null
                      : (v) => _toggleAcceptance(item, v ?? false),
                  title: Text(
                    textOr(item['text'], 'بند قبول'),
                    style: TextStyle(
                      color: BrandColors.navy900,
                      fontSize: 13,
                      height: 1.55,
                      fontWeight: item['is_met'] == true
                          ? FontWeight.w700
                          : FontWeight.w600,
                      decoration: item['is_met'] == true
                          ? TextDecoration.lineThrough
                          : null,
                    ),
                  ),
                  subtitle: Text(
                    _togglingAcceptance
                            .contains((item['id'] as num?)?.toInt())
                        ? 'جارٍ الحفظ…'
                        : item['is_met'] == true
                            ? 'مُتحقق${hasText(item['met_at']) ? ' · ${_dateTimeAr(item['met_at'])}' : ''}'
                            : canManage
                                ? 'اضغط للتعليم كمُتحقق وحفظه'
                                : 'غير مُتحقق بعد',
                    style: const TextStyle(
                        color: BrandColors.slate500, fontSize: 11.5),
                  ),
                ),
              ),
          if (deliveries.isNotEmpty) ...[
            const SizedBox(height: 8),
            const Text('دورات التسليم والمراجعة',
                style: TextStyle(
                  color: BrandColors.navy900,
                  fontSize: 13,
                  fontWeight: FontWeight.w800,
                )),
            const SizedBox(height: 6),
            for (final d in deliveries)
              Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Text(
                  'دورة ${d['cycle_no']}: '
                  '${_labelAr(d['status_label_ar'])}'
                  '${(d['review_deadline'] ?? '').toString().isNotEmpty ? ' · مراجعة ${relativeDateAr(d['review_deadline'])}' : ''}'
                  '${(d['issues_text'] ?? '').toString().isNotEmpty ? '\n${d['issues_text']}' : ''}',
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 12,
                    height: 1.6,
                  ),
                ),
              ),
          ],
          if (canManage && !settled) ...[
            const SizedBox(height: 12),
            if (sprint['can_deliver'] == true)
              GradientButton(
                label: 'تسليم السبرنت للعميل',
                icon: Icons.send_outlined,
                loading: _busy,
                onPressed: _busy ? null : () => _deliver(sprint),
              ),
            if (sprint['can_reply'] == true ||
                sprint['can_deliver'] == true) ...[
              const SizedBox(height: 10),
              const Text('تسجيل رد العميل',
                  style: TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 13,
                    fontWeight: FontWeight.w800,
                  )),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  FilledButton.icon(
                    onPressed:
                        _busy ? null : () => _replyAccepted(sprint),
                    icon: const Icon(Icons.verified_outlined, size: 17),
                    label: const Text('قبول العميل'),
                  ),
                  OutlinedButton.icon(
                    onPressed: _busy || sprint['can_reply'] != true
                        ? null
                        : () => _replyIssues(sprint, 'issues'),
                    icon: const Icon(Icons.bug_report_outlined,
                        size: 17),
                    label: const Text('ملاحظات عيوب'),
                  ),
                  OutlinedButton.icon(
                    onPressed: _busy || sprint['can_reply'] != true
                        ? null
                        : () =>
                            _replyIssues(sprint, 'change_request'),
                    icon: const Icon(Icons.change_circle_outlined,
                        size: 17),
                    label: const Text('طلب تغيير'),
                  ),
                ],
              ),
              if (sprint['can_reply'] != true)
                const Padding(
                  padding: EdgeInsets.only(top: 8),
                  child: Text(
                    'ملاحظات العيوب وطلبات التغيير تُسجّل بعد '
                    'التسليم وفتح دورة المراجعة؛ القبول قبل '
                    'التسليم تجاوز يحتاج سببًا موثقًا.',
                    style: TextStyle(
                        color: BrandColors.slate500, fontSize: 11.5),
                  ),
                ),
            ],
          ],
        ],
      ),
    );
  }

  Widget _paymentCard(Map<String, dynamic> payment) {
    final invoice = _map(payment['invoice']);
    return ModuleCard(
      icon: Icons.payments_outlined,
      title:
          '${(payment['title'] ?? '').toString()} — '
          '${_money(payment['amount'], payment['currency'])}',
      subtitle: [
        _labelAr(payment['status_label_ar']),
        _labelAr(payment['trigger_label_ar'], 'عند الاستحقاق'),
        if ((payment['expected_date'] ?? '').toString().isNotEmpty)
          'متوقعة ${relativeDateAr(payment['expected_date'])}',
        if (invoice.isNotEmpty)
          'فاتورة ${textOr(invoice['number'], 'بدون رقم')} · ${_invoiceStatusAr(invoice['status'])}'
              '${(invoice['due_date'] ?? '').toString().isNotEmpty ? ' سداد ${relativeDateAr(invoice['due_date'])}' : ''}',
      ].where((s) => s.isNotEmpty).join(' · '),
      onTap: invoice.isNotEmpty
          ? () => context.push('/invoices/${invoice['id']}')
          : () => context.go('/invoices'),
    );
  }

  void _showMinute(Map<String, dynamic> minute) {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: Text('محضر قبول ${minute['number']}'),
        content: Text(
          '${_minuteKindAr(minute['kind'])}'
          '${hasText(minute['accepted_at']) ? '\nقُبل ${relativeDateTimeAr(minute['accepted_at'])} (${dateAr(minute['accepted_at'])})' : ''}'
          '\nالمحضر محفوظ في سجل العقد على الويب.',
          style: const TextStyle(height: 1.7),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('إغلاق')),
        ],
      ),
    );
  }

  void _showChange(Map<String, dynamic> change) {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: Text(textOr(change['title'], 'طلب تغيير')),
        content: Text(
          'الحالة: ${_labelAr(change['status_label_ar'])}\n'
          'أثر الجدول: ${change['days_impact']} يوم\n'
          'أثر القيمة: ${_money(change['value_impact'], _map(_data['contract'])['currency'])}'
          '${hasText(change['description']) ? '\n\n${textOr(change['description'])}' : ''}',
          style: const TextStyle(height: 1.7),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('إغلاق')),
        ],
      ),
    );
  }

  /// MARSOUD-MOBILE-UX18-01 (item 8) — «الإجراء التالي» strip:
  /// whose move, what exactly, and the nearest payment, before
  /// any sprint card.
  Widget _nextActionStrip(Map<String, dynamic> contract) {
    final next = _map(contract['next_action']);
    final resp = _map(contract['responsibility']);
    final pay = _map(contract['next_payment']);
    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        gradient: const LinearGradient(colors: [
          BrandColors.emerald700,
          BrandColors.emerald600,
        ]),
        borderRadius: BorderRadius.circular(16),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Row(
            children: [
              Icon(Icons.bolt_outlined, color: Colors.white, size: 18),
              SizedBox(width: 6),
              Text('الإجراء التالي',
                  style: TextStyle(
                      color: Colors.white,
                      fontWeight: FontWeight.w900,
                      fontSize: 13)),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            textOr(next['label_ar'],
                _labelAr(resp['label_ar'], 'لا إجراء معلق حاليًا')),
            style: const TextStyle(
                color: Colors.white,
                fontSize: 15,
                fontWeight: FontWeight.w800,
                height: 1.5),
          ),
          if (hasText(resp['label_ar'])) ...[
            const SizedBox(height: 4),
            Text(_labelAr(resp['label_ar']),
                style: const TextStyle(
                    color: Colors.white70, fontSize: 12)),
          ],
          if (pay.isNotEmpty) ...[
            const SizedBox(height: 8),
            InkWell(
              onTap: _map(pay['invoice']).isNotEmpty
                  ? () => context
                      .push('/invoices/${_map(pay['invoice'])['id']}')
                  : null,
              child: Text(
                'أقرب دفعة: ${textOr(pay['title'], 'دفعة')} — '
                '${_money(pay['amount'], pay['currency'])}'
                '${hasText(pay['expected_date']) ? ' · متوقعة ${relativeDateAr(pay['expected_date'])}' : ''}'
                ' · ${_labelAr(pay['status_label_ar'])}',
                style: const TextStyle(
                    color: Colors.white,
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                    decoration: TextDecoration.underline),
              ),
            ),
          ],
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final contract = _map(_data['contract']);
    final resp = _map(contract['responsibility']);
    final canManage = _data['can_manage'] == true;
    final sprints = _maps(_data['sprints']);
    final payments = _maps(_data['payments']);
    final minutes = _maps(_data['minutes']);
    final changes = _maps(_data['change_requests']);
    final events = _maps(_data['events']);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
        children: [
          if (_loading && !_hasData)
            const SkeletonList(rows: 5)
          else if (_error != null)
            SectionCard(
              icon: Icons.lock_outline,
              title: 'تعذّر فتح العقد',
              subtitle: _errorText(_error,
                  'العقد غير موجود أو غير متاح لحسابك.'),
              child: ModuleCard(
                icon: Icons.description_outlined,
                title: 'كل العقود',
                subtitle: 'ارجع للوحة العقود',
                onTap: () => context.go('/contracts'),
              ),
            )
          else ...[
            _title(
              (contract['title'] ?? '').toString(),
              [
                (contract['customer_name'] ?? '').toString(),
                _labelAr(contract['status_label_ar']),
                _money(contract['value'], contract['currency']),
                _labelAr(resp['label_ar'], 'المسؤولية غير محددة'),
              ].where((s) => s.isNotEmpty).join(' · '),
            ),
            _nextActionStrip(contract),
            if (!canManage)
              const Padding(
                padding: EdgeInsets.only(bottom: 12),
                child: Text(
                  'عرض فقط: تسليم السبرنتات وتسجيل رد العميل '
                  'يحتاج صلاحية إدارة العقود.',
                  style: TextStyle(
                      color: BrandColors.slate500, fontSize: 12),
                ),
              ),
            const Text('السبرنتات',
                style: TextStyle(
                  color: BrandColors.navy900,
                  fontSize: 15,
                  fontWeight: FontWeight.w800,
                )),
            const SizedBox(height: 10),
            if (sprints.isEmpty)
              SectionCard(
                icon: Icons.rocket_launch_outlined,
                title: 'لا سبرنتات بعد',
                subtitle: 'أضف سبرنتات العقد وبنود قبولها من الويب، '
                    'ثم تابع التسليم والمراجعة من هنا.',
                child: ModuleCard(
                  icon: Icons.description_outlined,
                  title: 'كل العقود',
                  subtitle: 'ارجع للوحة العقود',
                  onTap: () => context.go('/contracts'),
                ),
              )
            else ...[
              // MARSOUD-MOBILE-UX18-01 (item 8) — current sprint
              // open, finished + upcoming folded.
              for (final sprint in _currentSprints(sprints)) ...[
                _sprintCard(sprint, canManage),
                const SizedBox(height: 12),
              ],
              if (_upcomingSprints(sprints).isNotEmpty) ...[
                MoreOptionsTile(
                  icon: Icons.schedule_outlined,
                  title:
                      'سبرنتات قادمة (${_upcomingSprints(sprints).length})',
                  subtitle: 'لسه ما بدأتش — افتحها للاطلاع',
                  children: [
                    for (final sprint in _upcomingSprints(sprints)) ...[
                      _sprintCard(sprint, canManage),
                      const SizedBox(height: 12),
                    ],
                  ],
                ),
                const SizedBox(height: 12),
              ],
              if (_finishedSprints(sprints).isNotEmpty) ...[
                MoreOptionsTile(
                  icon: Icons.verified_outlined,
                  title:
                      'سبرنتات منتهية (${_finishedSprints(sprints).length})',
                  subtitle: 'مقبولة أو ملغاة — مطوية عشان تركز على الحالي',
                  children: [
                    for (final sprint in _finishedSprints(sprints)) ...[
                      _sprintCard(sprint, canManage),
                      const SizedBox(height: 12),
                    ],
                  ],
                ),
                const SizedBox(height: 12),
              ],
            ],
            const Text('الدفعات وفواتيرها',
                style: TextStyle(
                  color: BrandColors.navy900,
                  fontSize: 15,
                  fontWeight: FontWeight.w800,
                )),
            const SizedBox(height: 6),
            Text(
              'الدفعة تستحق عند قبول سبرنتاتها، وتتولد فاتورة '
              'مسودة سدادها خلال '
              '${_data['payment_terms_business_days'] ?? 5} '
              'أيام عمل من الإصدار.',
              style: const TextStyle(
                  color: BrandColors.slate500, fontSize: 12),
            ),
            const SizedBox(height: 10),
            if (payments.isEmpty)
              const Padding(
                padding: EdgeInsets.only(bottom: 12),
                child: Text(
                  'لا دفعات مجدولة بعد — أضف دفعات العقد وربطها '
                  'بالسبرنتات من الويب.',
                  style: TextStyle(
                      color: BrandColors.slate500, fontSize: 12.5),
                ),
              )
            else
              for (final payment in payments) ...[
                _paymentCard(payment),
                const SizedBox(height: 10),
              ],
            if (minutes.isNotEmpty) ...[
              const SizedBox(height: 6),
              const Text('محاضر القبول',
                  style: TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 15,
                    fontWeight: FontWeight.w800,
                  )),
              const SizedBox(height: 10),
              for (final minute in minutes) ...[
                ModuleCard(
                  icon: Icons.verified_outlined,
                  title: 'محضر قبول ${minute['number']}',
                  subtitle:
                      '${_minuteKindAr(minute['kind'])}'
                      '${hasText(minute['accepted_at']) ? ' · ${_dateTimeAr(minute['accepted_at'])}' : ''}',
                  onTap: () => _showMinute(minute),
                ),
                const SizedBox(height: 10),
              ],
            ],
            if (changes.isNotEmpty) ...[
              const SizedBox(height: 6),
              const Text('طلبات التغيير',
                  style: TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 15,
                    fontWeight: FontWeight.w800,
                  )),
              const SizedBox(height: 10),
              for (final change in changes) ...[
                ModuleCard(
                  icon: Icons.change_circle_outlined,
                  title: (change['title'] ?? '').toString(),
                  subtitle:
                      '${_labelAr(change['status_label_ar'])}'
                      ' · أثر ${change['days_impact']} يوم',
                  onTap: () => _showChange(change),
                ),
                const SizedBox(height: 10),
              ],
            ],
            if (events.isNotEmpty) ...[
              const SizedBox(height: 6),
              const Text('آخر أحداث العقد',
                  style: TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 15,
                    fontWeight: FontWeight.w800,
                  )),
              const SizedBox(height: 10),
              SectionCard(
                icon: Icons.timeline_outlined,
                title: 'سجل أحداث العقد',
                subtitle: 'الأحدث أولًا، بترتيب واضح وتواريخ كاملة.',
                child: Column(
                  children: [
                    for (var i = 0; i < events.length; i++)
                      _ContractEventTile(
                        event: events[i],
                        isLast: i == events.length - 1,
                      ),
                  ],
                ),
              ),
            ],
          ],
                  ],
      ),
    );
  }
}


class _ContractEventTile extends StatelessWidget {
  final Map<String, dynamic> event;
  final bool isLast;
  const _ContractEventTile({required this.event, required this.isLast});

  @override
  Widget build(BuildContext context) {
    final style = _eventStyle(textOr(event['event_type'], ''));
    final actor = switch (textOr(event['actor'], '')) {
      'client' => 'العميل',
      'us' || 'team' || 'company' => 'فريقنا',
      'system' => 'النظام',
      _ => '',
    };
    return IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            width: 38,
            child: Column(
              children: [
                Container(
                  width: 34,
                  height: 34,
                  decoration: BoxDecoration(
                    color: style.color.withValues(alpha: 0.12),
                    shape: BoxShape.circle,
                    border: Border.all(
                        color: style.color.withValues(alpha: 0.28)),
                  ),
                  child: Icon(style.icon, size: 17, color: style.color),
                ),
                if (!isLast)
                  Expanded(
                    child: Container(
                      width: 2,
                      margin: const EdgeInsets.symmetric(vertical: 4),
                      color: BrandColors.slate200,
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Padding(
              padding: EdgeInsets.only(bottom: isLast ? 2 : 18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Wrap(
                    spacing: 7,
                    runSpacing: 3,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      Text(
                        _labelAr(event['label_ar'], 'حدث في العقد'),
                        style: const TextStyle(
                            color: BrandColors.navy900,
                            fontSize: 13.5,
                            fontWeight: FontWeight.w800),
                      ),
                      if (actor.isNotEmpty)
                        Container(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 7, vertical: 2),
                          decoration: BoxDecoration(
                            color: BrandColors.slate100,
                            borderRadius: BorderRadius.circular(999),
                          ),
                          child: Text(actor,
                              style: const TextStyle(
                                  color: BrandColors.slate700,
                                  fontSize: 10.5,
                                  fontWeight: FontWeight.w700)),
                        ),
                    ],
                  ),
                  if (hasText(event['summary'])) ...[
                    const SizedBox(height: 3),
                    Text(textOr(event['summary']),
                        style: const TextStyle(
                            color: BrandColors.slate700,
                            fontSize: 12.5,
                            height: 1.65)),
                  ],
                  const SizedBox(height: 4),
                  Row(
                    children: [
                      const Icon(Icons.schedule_outlined,
                          size: 13, color: BrandColors.slate400),
                      const SizedBox(width: 4),
                      Flexible(
                        child: Text(_dateTimeAr(event['occurred_at']),
                            style: const TextStyle(
                                color: BrandColors.slate500,
                                fontSize: 11.5,
                                fontWeight: FontWeight.w600)),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
