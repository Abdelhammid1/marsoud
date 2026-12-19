// MARSOUD-MOBILE-APPROVALS-REPORTS-01 — basic reports
// (batch 4). Read-only period indicators over the same web
// report services: sales + collection, income, overdue
// receivables, leads + conversion, tasks + completion and the
// upcoming cashflow forecast. Each section appears only when
// the server access map allows it (permission + plan); every
// number card opens its drill-down list. Approved prototype
// identity: emerald/navy, Rubik, Material icons, no emoji.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../utils/format.dart';
import '../../data/api_client.dart';
import '../../data/approvals_reports_repository.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

Map<String, dynamic> _map(Object? v) =>
    (v as Map?)?.cast<String, dynamic>() ?? const {};

List<Map<String, dynamic>> _maps(Object? v) =>
    ((v as List?) ?? const []).cast<Map<String, dynamic>>();

String _money(Object? v, Object? currency) =>
    v == null ? '—' : moneyAr(v, currency);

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

const _periods = <(String, String)>[
  ('month', 'هذا الشهر'),
  ('last30', 'آخر 30 يومًا'),
  ('quarter', 'هذا الربع'),
  ('year', 'هذا العام'),
  ('custom', 'فترة مخصصة'),
];

class ReportsScreen extends ConsumerStatefulWidget {
  const ReportsScreen({super.key});
  @override
  ConsumerState<ReportsScreen> createState() => _ReportsState();
}

class _ReportsState extends ConsumerState<ReportsScreen> {
  String _period = 'month';
  String? _from;
  String? _to;
  bool _loading = true;
  bool _hasData = false;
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
          .read(approvalsReportsRepoProvider)
          .reportsSummary(period: _period, from: _from, to: _to);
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

  Future<void> _pickCustom() async {
    final now = DateTime.now();
    final range = await showDateRangePicker(
      context: context,
      firstDate: DateTime(now.year - 5),
      lastDate: now,
      helpText: 'اختر فترة التقرير',
    );
    if (range == null) return;
    String iso(DateTime d) =>
        '${d.year.toString().padLeft(4, '0')}-'
        '${d.month.toString().padLeft(2, '0')}-'
        '${d.day.toString().padLeft(2, '0')}';
    setState(() {
      _period = 'custom';
      _from = iso(range.start);
      _to = iso(range.end);
    });
    _load();
  }

  void _openItems(String section, String title, {String? kind}) {
    final query = <String, String>{
      'period': _period,
      if (kind != null) 'kind': kind,
      if (_from != null) 'from': _from!,
      if (_to != null) 'to': _to!,
      'title': title,
    };
    context.push(Uri(
      path: '/reports/$section/items',
      queryParameters: query,
    ).toString());
  }

  Widget _kpi(String label, String value, IconData icon,
          VoidCallback onTap) =>
      Expanded(
        child: Material(
          color: Colors.white,
          borderRadius: BorderRadius.circular(16),
          child: InkWell(
            onTap: onTap,
            borderRadius: BorderRadius.circular(16),
            child: Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                border: Border.all(color: BrandColors.slate200),
                borderRadius: BorderRadius.circular(16),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(icon, size: 18, color: BrandColors.emerald600),
                  const SizedBox(height: 6),
                  Text(value,
                      style: const TextStyle(
                        color: BrandColors.navy900,
                        fontSize: 16,
                        fontWeight: FontWeight.w900,
                      )),
                  Text(label,
                      style: const TextStyle(
                        color: BrandColors.slate500,
                        fontSize: 11,
                        height: 1.5,
                      )),
                ],
              ),
            ),
          ),
        ),
      );

  Widget _kpiRow(List<Widget> cards) => Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (var i = 0; i < cards.length; i++) ...[
            if (i > 0) const SizedBox(width: 10),
            cards[i],
          ],
        ],
      );

  Widget _sectionHead(String text) => Padding(
        padding: const EdgeInsets.fromLTRB(2, 18, 2, 10),
        child: Text(text,
            style: const TextStyle(
              color: BrandColors.navy900,
              fontSize: 15,
              fontWeight: FontWeight.w800,
            )),
      );

  Widget _denied(String title, String sub, String route,
          String cardTitle, String cardSub, IconData icon) =>
      SectionCard(
        icon: Icons.lock_outline,
        title: title,
        subtitle: sub,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            ModuleCard(
              icon: icon,
              title: cardTitle,
              subtitle: cardSub,
              onTap: () => context.go(route),
            ),
            RetryButton(onRetry: _load),
          ],
        ),
      );

  @override
  Widget build(BuildContext context) {
    final sections = _map(_data['sections']);
    bool allowed(String key) =>
        _map(sections[key])['allowed'] == true;
    final currency = _data['currency'];
    final period = _map(_data['period']);
    final sc = _map(_data['sales_collection']);
    final inc = _map(_data['income']);
    final rec = _map(_data['receivables']);
    final cf = _map(_data['cashflow']);
    final leads = _map(_data['leads']);
    final tasks = _map(_data['tasks']);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
        children: [
          _title('التقارير',
              'مؤشرات شركتك الأساسية في الفترة المختارة — اضغط أي رقم لترى قائمته.'),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: [
                for (final p in _periods) ...[
                  ChoiceChip(
                    label: Text(p.$2),
                    selected: _period == p.$1,
                    onSelected: (_) {
                      if (p.$1 == 'custom') {
                        _pickCustom();
                      } else {
                        setState(() {
                          _period = p.$1;
                          _from = null;
                          _to = null;
                        });
                        _load();
                      }
                    },
                  ),
                  const SizedBox(width: 8),
                ],
              ],
            ),
          ),
          if (period['from'] != null) ...[
            const SizedBox(height: 8),
            Text('الفترة: ${dateAr(period['from'])} إلى ${dateAr(period['to'])}',
                style: const TextStyle(
                  color: BrandColors.slate500,
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                )),
          ],
          if (_loading && !_hasData)
            const SkeletonList(rows: 5)
          else if (_error != null && !_hasData)
            _denied(
              'التقارير غير متاحة لحسابك الآن',
              _error is ApiException &&
                      (_error as ApiException).status == 403
                  ? 'صلاحيتك أو باقة شركتك لا تشمل التقارير. اطلب تفعيلها من مدير الشركة.'
                  : 'تعذّر تحميل التقارير.',
              '/dashboard',
              'الرئيسية',
              'مؤشرات يومك الحالية',
              Icons.home_outlined,
            )
          else ...[
            if (allowed('financial')) ...[
              _sectionHead('المبيعات والتحصيل'),
              _kpiRow([
                _kpi(
                    'فواتير الفترة (${sc['invoices_count'] ?? 0})',
                    _money(sc['invoices_total'], currency),
                    Icons.receipt_long_outlined,
                    () => _openItems('invoices', 'فواتير الفترة')),
                _kpi(
                    'المحصّل في الفترة (${sc['collected_count'] ?? 0})',
                    _money(sc['collected_total'], currency),
                    Icons.payments_outlined,
                    () => _openItems('payments', 'تحصيل الفترة')),
              ]),
              const SizedBox(height: 10),
              _kpiRow([
                _kpi(
                    'ذمم مستحقة الآن',
                    _money(sc['outstanding_total'], currency),
                    Icons.account_balance_wallet_outlined,
                    () => _openItems('receivables', 'ذمم العملاء')),
                _kpi(
                    'متأخرة (${sc['overdue_count'] ?? 0} فاتورة)',
                    _money(sc['overdue_total'], currency),
                    Icons.warning_amber_outlined,
                    () => _openItems('invoices', 'فواتير متأخرة',
                        kind: 'overdue')),
              ]),
              // MARSOUD-MOBILE-UX18-01 (item 11) — one line
              // per currency when more than the base exists.
              if (_maps(sc['by_currency']).length > 1) ...[
                const SizedBox(height: 10),
                for (final row in _maps(sc['by_currency']))
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: ModuleCard(
                      icon: Icons.currency_exchange_outlined,
                      // MARSOUD-MOBILE-TRIAL2-20261219 — the
                      // amount already carries the short currency
                      // label; no full-name prefix repeating it.
                      title:
                          'فواتير ${_money(row['invoices_total'], row['currency'])}',
                      subtitle:
                          'المحصّل ${_money(row['collected_total'], row['currency'])}'
                          ' (${row['collected_count'] ?? 0} دفعة) · '
                          '${row['invoices_count'] ?? 0} فاتورة في الفترة',
                      onTap: () =>
                          _openItems('invoices', 'فواتير الفترة'),
                    ),
                  ),
              ],
              _sectionHead('نتيجة الفترة'),
              _kpiRow([
                _kpi('الإيرادات', _money(inc['revenue'], currency),
                    Icons.trending_up_outlined,
                    () => _openItems('income', 'إيرادات ومصروفات الفترة')),
                _kpi('المصروفات', _money(inc['expenses'], currency),
                    Icons.trending_down_outlined,
                    () => _openItems('income', 'إيرادات ومصروفات الفترة')),
                _kpi('الصافي', _money(inc['net'], currency),
                    Icons.balance_outlined,
                    () => _openItems('income', 'إيرادات ومصروفات الفترة')),
              ]),
              _sectionHead('أعمار الذمم'),
              ModuleCard(
                icon: Icons.people_outline,
                title:
                    'ذمم ${rec['customers_count'] ?? 0} عميل — ${_money(rec['total'], currency)}',
                subtitle:
                    'حالية ${_money(rec['current'], currency)} · متأخرة حتى 30 يومًا ${_money(rec['d30'], currency)} · أكثر من 90 يومًا ${_money(rec['d90plus'], currency)}',
                onTap: () => _openItems('receivables', 'ذمم العملاء'),
              ),
            ] else
              _denied(
                'التقارير المالية غير متاحة لحسابك',
                'صلاحيتك أو باقة شركتك لا تشمل التقارير المالية والذمم.',
                '/invoices',
                'الفواتير والتحصيل',
                'ما هو متاح لك من الفواتير',
                Icons.receipt_long_outlined,
              ),
            if (allowed('cashflow')) ...[
              _sectionHead('التدفق النقدي القادم (${cf['weeks']} أسبوعًا)'),
              _kpiRow([
                _kpi('الرصيد الافتتاحي',
                    _money(cf['opening'], cf['currency']),
                    Icons.account_balance_outlined,
                    () => _openItems('cashflow', 'أحداث التدفق القادمة')),
                _kpi('داخل متوقع', _money(cf['in_total'], cf['currency']),
                    Icons.arrow_downward_outlined,
                    () => _openItems('cashflow', 'أحداث التدفق القادمة')),
                _kpi('خارج متوقع',
                    _money(cf['out_total'], cf['currency']),
                    Icons.arrow_upward_outlined,
                    () => _openItems('cashflow', 'أحداث التدفق القادمة')),
              ]),
              const SizedBox(height: 10),
              ModuleCard(
                icon: Icons.show_chart_outlined,
                title:
                    'الرصيد المتوقع نهاية الفترة ${_money(cf['closing'], cf['currency'])}',
                subtitle: cf['first_negative_label_ar'] != null
                    ? 'تنبيه: الرصيد قد يصبح سالبًا في ${cf['first_negative_label_ar']}. اضغط لترى الأحداث القادمة.'
                    : 'اضغط لترى أحداث الدخول والخروج القادمة بالترتيب.',
                onTap: () =>
                    _openItems('cashflow', 'أحداث التدفق القادمة'),
              ),
              const SizedBox(height: 10),
              for (final bucket in _maps(cf['buckets']))
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: ModuleCard(
                    icon: bucket['is_overdue'] == true
                        ? Icons.warning_amber_outlined
                        : Icons.calendar_month_outlined,
                    title: (bucket['label_ar'] ?? '').toString(),
                    subtitle:
                        'داخل ${_money(bucket['in'], cf['currency'])} · خارج ${_money(bucket['out'], cf['currency'])} · الرصيد ${_money(bucket['closing'], cf['currency'])}',
                    badge: '${bucket['events_count'] ?? 0} حدث',
                    onTap: () =>
                        _openItems('cashflow', 'أحداث التدفق القادمة'),
                  ),
                ),
            ],
            if (allowed('leads')) ...[
              _sectionHead('العملاء المحتملون والتحويل'),
              _kpiRow([
                _kpi('ليدز جديدة في الفترة',
                    '${leads['created_count'] ?? 0}',
                    Icons.track_changes_outlined,
                    () => _openItems('leads', 'ليدز الفترة')),
                _kpi('تحوّلت لعملاء', '${leads['converted_count'] ?? 0}',
                    Icons.person_add_alt_outlined,
                    () => _openItems('leads', 'ليدز تحوّلت لعملاء',
                        kind: 'converted')),
                _kpi('نسبة التحويل',
                    '${leads['conversion_rate_pct'] ?? 0}%',
                    Icons.percent_outlined,
                    () => _openItems('leads', 'ليدز الفترة')),
              ]),
              const SizedBox(height: 10),
              _kpiRow([
                _kpi('ربحناها', '${leads['won_count'] ?? 0}',
                    Icons.emoji_events_outlined,
                    () => _openItems('leads', 'ليدز ربحناها',
                        kind: 'won')),
                _kpi('خسرناها', '${leads['lost_count'] ?? 0}',
                    Icons.cancel_outlined,
                    () => _openItems('leads', 'ليدز خسرناها',
                        kind: 'lost')),
                _kpi(
                    'مفتوحة الآن (${_money(leads['open_expected_value'], currency)})',
                    '${leads['open_count'] ?? 0}',
                    Icons.hourglass_empty_outlined,
                    () => _openItems('leads', 'ليدز مفتوحة',
                        kind: 'open')),
              ]),
            ],
            if (allowed('tasks')) ...[
              _sectionHead('المهام والإنجاز'),
              _kpiRow([
                _kpi('مهام جديدة في الفترة',
                    '${tasks['created_count'] ?? 0}',
                    Icons.add_task_outlined,
                    () => _openItems('tasks', 'مهام الفترة',
                        kind: 'created')),
                _kpi('أُنجزت في الفترة',
                    '${tasks['completed_count'] ?? 0}',
                    Icons.task_alt_outlined,
                    () => _openItems('tasks', 'مهام منجزة',
                        kind: 'completed')),
                _kpi('نسبة الإنجاز',
                    '${tasks['completion_rate_pct'] ?? 0}%',
                    Icons.percent_outlined,
                    () => _openItems('tasks', 'مهام منجزة',
                        kind: 'completed')),
              ]),
              const SizedBox(height: 10),
              _kpiRow([
                _kpi('مفتوحة الآن', '${tasks['open_count'] ?? 0}',
                    Icons.check_circle_outline,
                    () => _openItems('tasks', 'مهام مفتوحة',
                        kind: 'open')),
                _kpi('متأخرة الآن', '${tasks['overdue_count'] ?? 0}',
                    Icons.warning_amber_outlined,
                    () => _openItems('tasks', 'مهام متأخرة',
                        kind: 'overdue')),
                _kpi('قيد التنفيذ',
                    '${tasks['in_progress_count'] ?? 0}',
                    Icons.play_circle_outline,
                    () => _openItems('tasks', 'مهام مفتوحة',
                        kind: 'open')),
              ]),
            ],
          ],
                  ],
      ),
    );
  }
}

// ─── Drill-down list behind a number ─────────────────────────────
class ReportItemsScreen extends ConsumerStatefulWidget {
  final String section;
  final String title;
  final String period;
  final String? kind;
  final String? from;
  final String? to;
  const ReportItemsScreen({
    super.key,
    required this.section,
    required this.title,
    this.period = 'month',
    this.kind,
    this.from,
    this.to,
  });
  @override
  ConsumerState<ReportItemsScreen> createState() =>
      _ReportItemsState();
}

class _ReportItemsState extends ConsumerState<ReportItemsScreen> {
  bool _loading = true;
  bool _loadingMore = false;
  final List<Map<String, dynamic>> _extra = [];
  bool _hasData = false;
  Object? _error;
  Map<String, dynamic> _data = const {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _extra.clear());
    try {
      final data = await ref
          .read(approvalsReportsRepoProvider)
          .reportItems(
            widget.section,
            period: widget.period,
            kind: widget.kind,
            from: widget.from,
            to: widget.to,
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
      final data = await ref
          .read(approvalsReportsRepoProvider)
          .reportItems(
            widget.section,
            period: widget.period,
            kind: widget.kind,
            from: widget.from,
            to: widget.to,
            offset: shown,
          );
      if (!mounted) return;
      setState(() => _extra.addAll(_maps(data['items'])));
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
    final items = [..._maps(_data['items']), ..._extra];
    final total = (_data['total'] as num?)?.toInt() ?? items.length;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
        children: [
          _title(widget.title,
              'القائمة التي يقف خلفها الرقم — اضغط أي عنصر لفتحه.'),
          if (_loading && !_hasData)
            const SkeletonList(rows: 5)
          else if (_error != null && !_hasData)
            SectionCard(
              icon: Icons.lock_outline,
              title: 'هذه القائمة غير متاحة لحسابك',
              subtitle:
                  'صلاحيتك أو باقة شركتك لا تشمل هذا التقرير.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
    ModuleCard(
                    icon: Icons.bar_chart_outlined,
                    title: 'رجوع إلى التقارير',
                    subtitle: 'مؤشرات الفترة المتاحة لك',
                    onTap: () => context.go('/reports'),
                  ),
                  RetryButton(onRetry: _load),
                ],
              ),
            )
          else if (items.isEmpty)
            const SectionCard(
              icon: Icons.inbox_outlined,
              title: 'لا عناصر في هذه الفترة',
              subtitle:
                  'جرّب فترة أطول من شاشة التقارير، أو ستظهر العناصر هنا فور تسجيلها.',
              child: SizedBox.shrink(),
            )
          else
            for (final item in items) ...[
              ModuleCard(
                icon: Icons.chevron_left,
                title: (item['title'] ?? '').toString(),
                subtitle: [
                  (item['subtitle'] ?? '').toString(),
                  if (item['date'] != null) relativeDateAr(item['date']),
                ].where((s) => s.isNotEmpty).join(' · '),
                badge: item['amount'] == null
                    ? null
                    : _money(item['amount'], _data['currency']),
                onTap: () {
                  final route = item['route']?.toString();
                  if (route != null && route.isNotEmpty) {
                    context.push(route);
                  } else {
                    showDialog<void>(
                      context: context,
                      builder: (ctx) => AlertDialog(
                        scrollable: true,
                        title: Text((item['title'] ?? '').toString()),
                        content: Text(
                          '${item['subtitle'] ?? ''}\n'
                          '${_money(item['amount'], _data['currency'])}'
                          '${item['date'] != null ? '\n${relativeDateAr(item['date'])}' : ''}',
                        ),
                        actions: [
                          FilledButton(
                            onPressed: () => Navigator.of(ctx).pop(),
                            child: const Text('حسنًا'),
                          ),
                        ],
                      ),
                    );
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
