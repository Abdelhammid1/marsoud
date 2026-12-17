// MARSOUD-MOBILE-CONTRACTS-01 — contracts (batch 3).
//
// Approved prototype identity: emerald/navy, Cairo, dashboard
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
import '../../data/api_client.dart';
import '../../data/contracts_repository.dart';
import '../../widgets/gradient_button.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';

Map<String, dynamic> _map(Object? v) =>
    (v as Map?)?.cast<String, dynamic>() ?? const {};

List<Map<String, dynamic>> _maps(Object? v) =>
    ((v as List?) ?? const []).cast<Map<String, dynamic>>();

String _money(Object? v, Object? currency) {
  final n = (v as num?)?.toDouble() ?? 0;
  final whole = n == n.roundToDouble();
  final text = whole ? n.toInt().toString() : n.toStringAsFixed(2);
  return '$text ${(currency ?? '').toString()}'.trim();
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
      return _tag((contract['status_label_ar'] ?? '').toString(),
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
  if (e is ApiException && e.message.isNotEmpty) return e.message;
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
      final data = await ref.read(contractsRepoProvider).contracts(
            filter: _filter,
            q: _q,
          );
      if (!mounted) return;
      setState(() {
        _data = data;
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

  Widget _kpi(String label, Object? value, IconData icon) => Expanded(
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
            ],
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
                ' · ${(resp['label_ar'] ?? '').toString()}',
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
                  ' (${(nextPayment['status_label_ar'] ?? '').toString()})',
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
    final contracts = _maps(_data['contracts']);
    final upcoming = _maps(_data['upcoming_payments']);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
        children: [
          _title('العقود وتشغيل المشاريع',
              'سبرنتات التسليم ومراجعات العميل والدفعات — من يستحق الكرة عنده الآن.'),
          if (_loading)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 36),
              child: Center(child: CircularProgressIndicator()),
            )
          else if (_error != null)
            SectionCard(
              icon: Icons.lock_outline,
              title: 'العقود غير متاحة لحسابك الآن',
              subtitle: _error is ApiException &&
                      (_error as ApiException).status == 403
                  ? 'صلاحيتك أو باقة شركتك لا تشمل العقود. '
                      'اطلب تفعيلها من مدير الشركة.'
                  : _errorText(_error,
                      'تعذّر تحميل العقود. اسحب للأسفل للمحاولة مرة أخرى.'),
              child: ModuleCard(
                icon: Icons.folder_outlined,
                title: 'المشاريع',
                subtitle: 'تابع مشاريع الشركة ومهامها',
                onTap: () => context.go('/projects'),
              ),
            )
          else ...[
            Row(children: [
              _kpi('عقود نشطة', stats['active'],
                  Icons.description_outlined),
              const SizedBox(width: 10),
              _kpi('بانتظار مراجعة العميل',
                  stats['waiting_client_review'],
                  Icons.rate_review_outlined),
            ]),
            const SizedBox(height: 10),
            Row(children: [
              _kpi('قيد التنفيذ لدينا', stats['waiting_us'],
                  Icons.engineering_outlined),
              const SizedBox(width: 10),
              _kpi('بانتظار سداد', stats['waiting_payment'],
                  Icons.payments_outlined),
            ]),
            const SizedBox(height: 14),
            TextField(
              decoration: const InputDecoration(
                hintText: 'ابحث بعنوان العقد أو العميل أو الرقم',
                prefixIcon: Icon(Icons.search),
              ),
              onSubmitted: (v) {
                _q = v.trim();
                _load();
              },
              textInputAction: TextInputAction.search,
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
                child: ModuleCard(
                  icon: Icons.people_outline,
                  title: 'العملاء',
                  subtitle: 'عملاء شركتك الذين تُبنى عقودهم',
                  onTap: () => context.go('/customers'),
                ),
              )
            else
              for (final contract in contracts) ...[
                _contractCard(contract),
                const SizedBox(height: 10),
              ],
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
                      '${(row['date'] ?? '').toString().isNotEmpty ? ' · متوقعة ${row['date']}' : ''}'
                      ' · ${(_map(row['payment'])['status_label_ar'] ?? '').toString()}',
                  onTap: () =>
                      context.push('/contracts/${row['contract_id']}'),
                ),
                const SizedBox(height: 10),
              ],
            ],
          ],
          const DeveloperFooter(),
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
  bool _busy = false;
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
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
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
              decoration: const InputDecoration(
                hintText: 'سبب موثق يُحفظ في سجل العقد',
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('حفظ وتنفيذ'),
          ),
        ],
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
      _snack((result['message'] ?? 'تم التنفيذ.').toString());
      await _load();
    } catch (e) {
      _snack(_errorText(e, fallback));
    } finally {
      if (mounted) setState(() => _busy = false);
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
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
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
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: daysController,
              keyboardType: TextInputType.number,
              decoration: const InputDecoration(
                labelText: 'أيام الإصلاح (أيام عمل)',
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('تأكيد التسجيل'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    if (textController.text.trim().isEmpty) {
      _snack('اكتب نص ملاحظات العميل أولًا.');
      return;
    }
    await _run(
      () => ref.read(contractsRepoProvider).reply(
            widget.contractId,
            (sprint['id'] as num).toInt(),
            replyType: replyType,
            issuesText: textController.text,
            fixDays: int.tryParse(daysController.text.trim()) ?? 0,
          ),
      'تعذّر تسجيل رد العميل.',
    );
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
        (sprint['status_label_ar'] ?? '').toString(),
        if ((sprint['forecast_end'] ?? '').toString().isNotEmpty)
          'التسليم المتوقع ${sprint['forecast_end']}',
        if ((sprint['review_deadline'] ?? '').toString().isNotEmpty)
          'مهلة المراجعة حتى ${sprint['review_deadline']}',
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
              Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Icon(
                      item['is_met'] == true
                          ? Icons.check_circle
                          : Icons.radio_button_unchecked,
                      size: 17,
                      color: item['is_met'] == true
                          ? BrandColors.emerald600
                          : BrandColors.slate400,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text((item['text'] ?? '').toString(),
                          style: const TextStyle(
                            color: BrandColors.slate700,
                            fontSize: 12.5,
                            height: 1.5,
                          )),
                    ),
                  ],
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
                  '${(d['status_label_ar'] ?? '').toString()}'
                  '${(d['review_deadline'] ?? '').toString().isNotEmpty ? ' · مراجعة حتى ${d['review_deadline']}' : ''}'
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
        (payment['status_label_ar'] ?? '').toString(),
        (payment['trigger_label_ar'] ?? '').toString(),
        if ((payment['expected_date'] ?? '').toString().isNotEmpty)
          'متوقعة ${payment['expected_date']}',
        if (invoice.isNotEmpty)
          'فاتورة ${invoice['number']} (${invoice['status']})'
              '${(invoice['due_date'] ?? '').toString().isNotEmpty ? ' سداد حتى ${invoice['due_date']}' : ''}',
      ].where((s) => s.isNotEmpty).join(' · '),
      onTap: invoice.isNotEmpty
          ? () => context.push('/invoices/${invoice['id']}')
          : () => context.go('/invoices'),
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
          if (_loading)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 36),
              child: Center(child: CircularProgressIndicator()),
            )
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
                (contract['status_label_ar'] ?? '').toString(),
                _money(contract['value'], contract['currency']),
                (resp['label_ar'] ?? '').toString(),
              ].where((s) => s.isNotEmpty).join(' · '),
            ),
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
            else
              for (final sprint in sprints) ...[
                _sprintCard(sprint, canManage),
                const SizedBox(height: 12),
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
                      '${(minute['kind'] ?? '').toString()}'
                      '${(minute['accepted_at'] ?? '').toString().isNotEmpty ? ' · ${minute['accepted_at']}' : ''}',
                  onTap: () => context.go('/contracts'),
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
                      '${(change['status_label_ar'] ?? '').toString()}'
                      ' · أثر ${change['days_impact']} يوم',
                  onTap: () => context.go('/contracts'),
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
              for (final event in events)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Text(
                    '${(event['label_ar'] ?? '').toString()} — '
                    '${(event['summary'] ?? '').toString()}',
                    style: const TextStyle(
                      color: BrandColors.slate500,
                      fontSize: 12,
                      height: 1.6,
                    ),
                  ),
                ),
            ],
          ],
          const DeveloperFooter(),
        ],
      ),
    );
  }
}
