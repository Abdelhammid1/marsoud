// MARSOUD-MOBILE-INVOICES-01 — invoices & collection (batch 1).
//
// Approved prototype identity: emerald/navy, Rubik, summary card,
// status chips, one clear primary action, guided empty states,
// Material icons only (no emoji). Every card opens a real screen.
// The recognition state is stated plainly: a sent invoice under
// the first-payment rule shows «لم تُرحّل بعد — بانتظار أول دفعة»
// until first money recognises it in the ledger.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../utils/format.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/invoices_repository.dart';
import '../../data/pdf_share.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/gradient_button.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

String _money(Object? v, String? currency) =>
    moneyAr(v, currency, alwaysDecimals: true);

({Color bg, Color fg}) _statusColors(Map<String, dynamic> inv) {
  if (inv['recognition_pending'] == true &&
      inv['status'] == 'SENT') {
    return (bg: BrandColors.blue100, fg: BrandColors.blue700);
  }
  switch (inv['status']) {
    case 'PAID':
      return (bg: BrandColors.emerald100, fg: BrandColors.emerald700);
    case 'OVERDUE':
      return (bg: BrandColors.red50, fg: BrandColors.red700);
    case 'PARTIALLY_PAID':
      return (bg: BrandColors.amber50, fg: BrandColors.amber700);
    default:
      return (bg: BrandColors.slate100, fg: BrandColors.slate500);
  }
}

Widget _statusChip(Map<String, dynamic> inv) {
  final colors = _statusColors(inv);
  var label = textOr(inv['status_label_ar'], 'حالة أخرى');
  final days = (inv['days_overdue'] as num?)?.toInt() ?? 0;
  if (inv['status'] == 'OVERDUE' && days > 0) {
    label = 'متأخرة $days يوم';
  }
  return Container(
    padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
    decoration: BoxDecoration(
      color: colors.bg,
      borderRadius: BorderRadius.circular(999),
    ),
    child: Text(label,
        style: TextStyle(
          color: colors.fg,
          fontSize: 10.5,
          fontWeight: FontWeight.w800,
        )),
  );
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

// ─── List ────────────────────────────────────────────────────────
const _filters = <(String, String)>[
  ('all', 'الكل'),
  ('pending_recognition', 'لم تُرحّل بعد'),
  ('partial', 'مدفوعة جزئيًا'),
  ('overdue', 'متأخرة'),
  ('paid', 'مدفوعة'),
  ('draft', 'مسودة'),
];

class InvoicesScreen extends ConsumerStatefulWidget {
  final int? customerId;
  const InvoicesScreen({super.key, this.customerId});
  @override
  ConsumerState<InvoicesScreen> createState() => _InvoicesState();
}

class _InvoicesState extends ConsumerState<InvoicesScreen> {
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
    // أ1/أ5 — a payment/send/create anywhere bumps 'invoices';
    // this list refreshes silently underneath instead of
    // showing stale rows on return.
    _unlisten = SurfaceBus.instance.listen(Surfaces.invoices, () {
      if (!mounted) return;
      // Merge the changed row locally when the writer sent it;
      // only fall back to a silent reload otherwise.
      final brief = (SurfaceBus.instance
              .lastDetail(Surfaces.invoices)?['invoice'] as Map?)
          ?.cast<String, dynamic>();
      if (brief != null && _hasData) {
        setState(() {
          final rows = ((_data['invoices'] as List?) ?? const [])
              .cast<Map<String, dynamic>>()
              .map((r) => r['id'] == brief['id']
                  ? {...r, ...brief}
                  : r)
              .toList();
          _data = {..._data, 'invoices': rows};
          for (var i = 0; i < _extra.length; i++) {
            if (_extra[i]['id'] == brief['id']) {
              _extra[i] = {..._extra[i], ...brief};
            }
          }
        });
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
      // ب2 — paint last real data instantly while refreshing.
      final cached = await ref.read(apiClientProvider).peekCache(
            'invoices',
            query: {
              'filter': _filter,
              'limit': 50,
              'offset': 0,
              if (_q.trim().isNotEmpty) 'q': _q.trim(),
              if (widget.customerId != null)
                'customer_id': widget.customerId,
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
      final data = await ref.read(invoicesRepoProvider).invoices(
            filter: _filter,
            q: _q,
            customerId: widget.customerId,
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
      final data = await ref.read(invoicesRepoProvider).invoices(
            filter: _filter,
            q: _q,
            customerId: widget.customerId,
            offset: shown,
          );
      if (!mounted) return;
      setState(() => _extra.addAll(
          ((data['invoices'] as List?) ?? const [])
              .cast<Map<String, dynamic>>()));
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

  Widget _summaryCard() {
    final rows = ((_data['summary_by_currency'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    if (rows.isEmpty) return const SizedBox.shrink();
    final base = (_data['base_currency'] ?? '').toString();
    final s = rows.firstWhere(
      (r) => r['currency'] == base,
      orElse: () => rows.first,
    );
    final currency = (s['currency'] ?? '').toString();
    // MARSOUD-MOBILE-TRIAL-20261219 — amount+currency is one
    // unbreakable line that scales down; the currency label must
    // never wrap onto its own line under the number.
    // MARSOUD-MOBILE-TRIAL2-20261219 — the three amounts were
    // stuck together with no breathing room. Now: real gaps +
    // hairline dividers between columns, and on a narrow card
    // (320px phones) or with enlarged system text the summary
    // stacks into label/amount rows instead of squeezing three
    // columns until they touch. Short currency labels (ج.م /
    // ر.س) help every width.
    const amountStyle = TextStyle(
      color: Colors.white,
      fontSize: 15,
      fontWeight: FontWeight.w800,
    );
    const labelStyle = TextStyle(
      color: Colors.white70,
      fontSize: 11.5,
      height: 1.4,
    );
    Widget amount(Object? value, {AlignmentGeometry? alignment}) =>
        FittedBox(
          fit: BoxFit.scaleDown,
          alignment: alignment ?? Alignment.center,
          child: Text(_money(value, currency),
              maxLines: 1, softWrap: false, style: amountStyle),
        );
    Widget cell(String label, Object? value) => Expanded(
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4),
            child: Column(
              children: [
                amount(value),
                const SizedBox(height: 3),
                Text(label,
                    maxLines: 2,
                    textAlign: TextAlign.center,
                    overflow: TextOverflow.ellipsis,
                    style: labelStyle),
              ],
            ),
          ),
        );
    Widget stackedRow(String label, Object? value) => Row(
          children: [
            Expanded(child: Text(label, style: labelStyle)),
            const SizedBox(width: 12),
            Flexible(
              child: amount(value,
                  alignment: AlignmentDirectional.centerEnd),
            ),
          ],
        );
    const divider = SizedBox(
      height: 38,
      child: VerticalDivider(
        width: 1,
        thickness: 1,
        color: Colors.white24,
      ),
    );
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 16),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          begin: Alignment.topRight,
          end: Alignment.bottomLeft,
          colors: [BrandColors.navy900, BrandColors.navy700],
        ),
        borderRadius: BorderRadius.circular(20),
      ),
      child: LayoutBuilder(
        builder: (context, constraints) {
          final textScale = MediaQuery.textScalerOf(context).scale(1);
          // Inner width: ~260 on a 320px phone (stack), ~300 on
          // a 360px phone (three columns with gaps fit).
          final stacked =
              constraints.maxWidth < 285 || textScale > 1.35;
          if (stacked) {
            return Column(
              children: [
                stackedRow('مستحق التحصيل', s['outstanding']),
                const Divider(height: 17, color: Colors.white24),
                stackedRow('تم تحصيله', s['collected']),
                const Divider(height: 17, color: Colors.white24),
                stackedRow('متأخر', s['overdue']),
              ],
            );
          }
          return Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              cell('مستحق التحصيل', s['outstanding']),
              const SizedBox(width: 10),
              divider,
              const SizedBox(width: 10),
              cell('تم تحصيله', s['collected']),
              const SizedBox(width: 10),
              divider,
              const SizedBox(width: 10),
              cell('متأخر', s['overdue']),
            ],
          );
        },
      ),
    );
  }

  Widget _invoiceCard(Map<String, dynamic> inv) {
    final currency = (inv['currency'] ?? '').toString();
    final paid = (inv['paid_amount'] as num?)?.toDouble() ?? 0;
    final remaining = (inv['remaining'] as num?)?.toDouble() ?? 0;
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(18),
      child: InkWell(
        onTap: () => context.push('/invoices/${inv['id']}'),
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
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                            (inv['customer_name'] ?? 'زبون نقدي')
                                .toString(),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              color: BrandColors.navy900,
                              fontSize: 14.5,
                              fontWeight: FontWeight.w800,
                            )),
                        const SizedBox(height: 2),
                        Text(
                            '${inv['number']} · الاستحقاق: '
                            '${relativeDateAr(inv['due_date'])}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              color: BrandColors.slate400,
                              fontSize: 11.5,
                            )),
                      ],
                    ),
                  ),
                  _statusChip(inv),
                ],
              ),
              const SizedBox(height: 10),
              const Divider(height: 1),
              const SizedBox(height: 10),
              // MARSOUD-MOBILE-TRIAL-20261219 — the amount appears
              // ONCE (it was duplicated left+right and overflowed
              // the card by 20-25px on device). Partial: paid on
              // the quiet side, remaining bold. Otherwise the
              // total bold with a plain label opposite.
              Row(
                children: [
                  Expanded(
                    child: Text(
                      paid > 0 && remaining > 0
                          ? 'تم دفع ${_money(paid, currency)}'
                          : 'الإجمالي',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        color: BrandColors.slate500,
                        fontSize: 12,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Flexible(
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      alignment: AlignmentDirectional.centerEnd,
                      child: Text(
                        remaining > 0 && paid > 0
                            ? '${_money(remaining, currency)} متبقي'
                            : _money(inv['total'], currency),
                        maxLines: 1,
                        softWrap: false,
                        style: const TextStyle(
                          color: BrandColors.navy900,
                          fontSize: 15,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final counts =
        ((_data['filter_counts'] as Map?) ?? const {}).cast<String, dynamic>();
    final rows = [
      ...((_data['invoices'] as List?) ?? const [])
          .cast<Map<String, dynamic>>(),
      ..._extra,
    ];
    final total = (_data['total'] as num?)?.toInt() ?? rows.length;
    // ب4 — lazy builder: 50 cards are no longer built at once.
    final header = <Widget>[
          RefreshingBar(visible: _loading && _hasData),
          Builder(builder: (context) {
            final stamp = cacheStampOf(_data);
            return LastUpdatedStamp(
                savedAt: stamp.$1, cached: stamp.$2);
          }),
          _title('الفواتير',
              'متابعة الإصدار والتحصيل والترحيل. الفاتورة المرسلة لا تُرحّل محاسبيًا إلا عند أول دفعة.'),
          FilledButton.icon(
            onPressed: () => context.push(
                widget.customerId == null
                    ? '/invoices/new'
                    : '/invoices/new?customer_id=${widget.customerId}'),
            icon: const Icon(Icons.add),
            label: const Text('فاتورة جديدة'),
          ),
          const SizedBox(height: 14),
          if (_hasData) ...[
            _summaryCard(),
            const SizedBox(height: 14),
          ],
          InstantSearchField(
            hint: 'ابحث برقم الفاتورة أو اسم العميل',
            onSearch: (v) {
              _q = v;
              _load();
            },
          ),
          const SizedBox(height: 12),
          SizedBox(
            height: 36,
            child: ListView(
              scrollDirection: Axis.horizontal,
              children: [
                for (final f in _filters) ...[
                  ChoiceChip(
                    label: Text(counts[f.$1] == null
                        ? f.$2
                        : '${f.$2} (${counts[f.$1]})'),
                    selected: _filter == f.$1,
                    selectedColor: BrandColors.emerald600,
                    labelStyle: TextStyle(
                      color: _filter == f.$1
                          ? Colors.white
                          : BrandColors.slate500,
                      fontWeight: FontWeight.w700,
                      fontSize: 12.5,
                    ),
                    backgroundColor: Colors.white,
                    side: const BorderSide(color: BrandColors.slate200),
                    showCheckmark: false,
                    onSelected: (_) {
                      _filter = f.$1;
                      _load();
                    },
                  ),
                  const SizedBox(width: 8),
                ],
              ],
            ),
          ),
          const SizedBox(height: 14),
        ];
    Widget stateSliver(Widget child) => SliverPadding(
          padding: const EdgeInsets.fromLTRB(14, 0, 14, 28),
          sliver: SliverToBoxAdapter(child: child),
        );
    return RefreshIndicator(
      onRefresh: _load,
      child: CustomScrollView(
        key: const PageStorageKey('invoices-list'),
        physics: const AlwaysScrollableScrollPhysics(),
        slivers: [
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(14, 14, 14, 0),
            sliver: SliverToBoxAdapter(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: header,
              ),
            ),
          ),
          if (_loading && !_hasData)
            stateSliver(const SkeletonList(rows: 5))
          else if (_error != null && !_hasData)
            stateSliver(SectionCard(
              icon: Icons.lock_outline,
              title: 'الفواتير غير متاحة لحسابك الآن',
              subtitle: _error is ApiException &&
                      (_error as ApiException).status == 403
                  ? 'صلاحيتك أو باقة شركتك لا تشمل الفواتير. اطلب تفعيلها من مدير الشركة.'
                  : 'تعذّر تحميل الفواتير.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
    ModuleCard(
                    icon: Icons.people_outline,
                    title: 'العملاء',
                    subtitle: 'أرصدة عملائك الحالية',
                    onTap: () => context.go('/customers'),
                  ),
                  RetryButton(onRetry: _load),
                ],
              ),
            ))
          else if (rows.isEmpty)
            stateSliver(SectionCard(
              icon: Icons.receipt_long_outlined,
              title: 'لا توجد فواتير هنا بعد',
              subtitle: _q.isNotEmpty
                  ? 'لا نتائج لبحثك «$_q» في الفواتير.'
                  : _filter == 'all'
                      ? 'أنشئ أول فاتورة وتابع تحصيلها من هنا.'
                      : 'لا توجد فواتير بهذه الحالة الآن — '
                          'بقية فواتيرك موجودة في «الكل».',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  FilledButton.icon(
                    onPressed: () {
                      if (_q.isNotEmpty || _filter != 'all') {
                        setState(() {
                          _q = '';
                          _filter = 'all';
                          _extra.clear();
                        });
                        _load();
                      } else {
                        context.push('/invoices/new');
                      }
                    },
                    icon: Icon(_q.isNotEmpty || _filter != 'all'
                        ? Icons.filter_alt_off_outlined
                        : Icons.add),
                    label: Text(_q.isNotEmpty || _filter != 'all'
                        ? 'عرض كل الفواتير'
                        : 'فاتورة جديدة'),
                  ),
                  const SizedBox(height: 10),
                  ModuleCard(
                    icon: Icons.people_outline,
                    title: 'العملاء',
                    subtitle: 'عملاء شركتك وأرصدتهم',
                    onTap: () => context.go('/customers'),
                  ),
                ],
              ),
            ))
          else ...[
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(14, 0, 14, 0),
              sliver: SliverList.builder(
                itemCount: rows.length,
                itemBuilder: (context, i) => Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: _invoiceCard(rows[i]),
                ),
              ),
            ),
            stateSliver(LoadMoreFooter(
              shown: rows.length,
              total: total,
              loading: _loadingMore,
              onLoadMore: () => _loadMore(rows.length),
            )),
          ],
        ],
      ),
    );
  }
}

// ─── Detail + record payment ─────────────────────────────────────
class InvoiceDetailScreen extends ConsumerStatefulWidget {
  final int invoiceId;
  const InvoiceDetailScreen({super.key, required this.invoiceId});
  @override
  ConsumerState<InvoiceDetailScreen> createState() =>
      _InvoiceDetailState();
}

class _InvoiceDetailState extends ConsumerState<InvoiceDetailScreen> {
  bool _loading = true;
  bool _hasData = false;
  // MARSOUD-MOBILE-UX18-01 (item 11) — double-tap lock while a
  // payment/draft-send is in flight.
  bool _paying = false;
  Object? _error;
  Map<String, dynamic> _inv = const {};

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
      final data =
          await ref.read(invoicesRepoProvider).invoice(widget.invoiceId);
      if (!mounted) return;
      setState(() {
        _inv = (data['invoice'] as Map).cast<String, dynamic>();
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

  Widget _row(String label, String value, {bool bold = false}) =>
      Padding(
        padding: const EdgeInsets.symmetric(vertical: 5),
        child: Row(
          children: [
            Expanded(
              child: Text(label,
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 12.5,
                    height: 1.4,
                  )),
            ),
            const SizedBox(width: 12),
            Flexible(
              child: Text(value,
                  textAlign: TextAlign.end,
                style: TextStyle(
                  color: BrandColors.navy900,
                  fontSize: bold ? 15 : 13,
                  fontWeight: bold ? FontWeight.w800 : FontWeight.w600,
                )),
            ),
          ],
        ),
      );

  String _paymentMethodAr(Object? raw) => switch ('$raw') {
        'cash' => 'نقدي',
        'bank' || 'bank_transfer' || 'transfer' => 'تحويل بنكي',
        'card' => 'بطاقة',
        'wallet' => 'محفظة إلكترونية',
        'cheque' || 'check' => 'شيك',
        'null' || '' => 'طريقة دفع مسجلة',
        _ => textOr(raw, 'طريقة دفع مسجلة'),
      };

  Future<void> _sendDraft() async {
    final inv = _inv;
    final currency = (inv['currency'] ?? '').toString();
    var emailCustomer = true;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialog) => AlertDialog(
          scrollable: true,
          title: const Text('تأكيد إرسال المسودة'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                'إرسال فاتورة ${textOr(inv['number'])} إلى '
                '${textOr(inv['customer_name'], 'العميل')} '
                'بإجمالي ${_money(inv['total'], currency)}؟\n'
                'لن تُرحّل محاسبيًا إلا عند أول دفعة.',
                style: const TextStyle(height: 1.7),
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('إرسال إشعار بالبريد للعميل'),
                value: emailCustomer,
                onChanged: (v) =>
                    setDialog(() => emailCustomer = v),
              ),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('رجوع')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('تأكيد الإرسال')),
          ],
        ),
      ),
    );
    if (ok != true || !mounted || _paying) return;
    setState(() => _paying = true);
    try {
      final r = await ref.read(invoicesRepoProvider).sendDraft(
            widget.invoiceId,
            emailCustomer: emailCustomer,
          );
      if (!mounted) return;
      // أ5 — merge the returned invoice locally; no second GET.
      // Financial/external action: waited for the server behind
      // the confirm guard, then updates instantly.
      final brief = (r['invoice'] as Map?)?.cast<String, dynamic>();
      setState(() {
        if (brief != null) _inv = {..._inv, ...brief};
      });
      bumpSurfaces([Surfaces.invoices, Surfaces.customers,
          Surfaces.myDay, Surfaces.badges],
          detail: {'invoice': brief});
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(r['emailed'] == true
            ? 'تم إرسال الفاتورة وإشعار العميل بالبريد.'
            : 'تم إرسال الفاتورة.'),
      ));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(arabicErrorMessage(e))),
      );
    } finally {
      if (mounted) setState(() => _paying = false);
    }
  }

  Future<void> _recordPayment() async {
    if (_paying) return;
    final currency = (_inv['currency'] ?? '').toString();
    final remaining = (_inv['remaining'] as num?)?.toDouble() ?? 0;
    final methods = ((_inv['payment_methods'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final amountCtrl =
        TextEditingController(text: remaining.toStringAsFixed(2));
    final fxCtrl = TextEditingController();
    var method = 'cash';
    // Item 11: clear default — first configured method.
    int? paymentMethodId = methods.isEmpty
        ? null
        : (methods.first['id'] as num).toInt();
    var notify = false;
    String? amountError;
    String? fxError;
    final foreign = _inv['is_foreign_currency'] == true;
    final pending = _inv['recognition_pending'] == true;

    final confirmed = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      builder: (sheetContext) => StatefulBuilder(
        builder: (sheetContext, setSheet) => Padding(
          padding: EdgeInsets.fromLTRB(
              18, 18, 18, MediaQuery.of(sheetContext).viewInsets.bottom + 18),
          child: SingleChildScrollView(
            child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('تسجيل دفعة — فاتورة ${_inv['number']}',
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 17,
                    fontWeight: FontWeight.w800,
                  )),
              const SizedBox(height: 6),
              Text(
                pending
                    ? 'هذه أول دفعة: عند تسجيلها تُرحّل الفاتورة كاملة محاسبيًا (إيراد وضريبة وتكلفة)، ويبقى المتبقي في ذمم العميل.'
                    : 'المتبقي على العميل ${_money(remaining, currency)}.',
                style: const TextStyle(
                  color: BrandColors.slate500,
                  fontSize: 12.5,
                  height: 1.6,
                ),
              ),
              const SizedBox(height: 14),
              TextField(
                controller: amountCtrl,
                keyboardType:
                    const TextInputType.numberWithOptions(decimal: true),
                decoration: InputDecoration(
                  labelText: 'المبلغ المستلم (${currencyNameAr(currency)})',
                  hintText: 'يقبل أرقامًا عربية مثل ١٠٠٠',
                  prefixIcon: const Icon(Icons.payments_outlined),
                  errorText: amountError,
                ),
                onChanged: (_) =>
                    setSheet(() => amountError = null),
              ),
              const SizedBox(height: 8),
              // Item 11: quick amount chips.
              Wrap(
                spacing: 8,
                children: [
                  for (final (label, frac) in const [
                    ('المبلغ الكامل', 1.0),
                    ('النصف', 0.5),
                    ('الربع', 0.25),
                  ])
                    ActionChip(
                      label: Text(label),
                      onPressed: () => setSheet(() {
                        amountCtrl.text =
                            (remaining * frac).toStringAsFixed(2);
                        amountError = null;
                      }),
                    ),
                ],
              ),
              const SizedBox(height: 12),
              if (methods.isNotEmpty)
                DropdownButtonFormField<int>(
                  isExpanded: true,
                  initialValue: paymentMethodId,
                  decoration: const InputDecoration(
                    labelText: 'طريقة الدفع',
                    prefixIcon: Icon(Icons.account_balance_wallet_outlined),
                  ),
                  items: [
                    for (final m in methods)
                      DropdownMenuItem<int>(
                        value: (m['id'] as num).toInt(),
                        child: Text((m['name'] ?? '').toString()),
                      ),
                  ],
                  onChanged: (v) => setSheet(() => paymentMethodId = v),
                )
              else
                Row(
                  children: [
                    ChoiceChip(
                      label: const Text('نقدي'),
                      selected: method == 'cash',
                      selectedColor: BrandColors.emerald600,
                      labelStyle: TextStyle(
                          color: method == 'cash'
                              ? Colors.white
                              : BrandColors.slate500,
                          fontWeight: FontWeight.w700),
                      showCheckmark: false,
                      onSelected: (_) => setSheet(() => method = 'cash'),
                    ),
                    const SizedBox(width: 8),
                    ChoiceChip(
                      label: const Text('تحويل بنكي'),
                      selected: method == 'bank',
                      selectedColor: BrandColors.emerald600,
                      labelStyle: TextStyle(
                          color: method == 'bank'
                              ? Colors.white
                              : BrandColors.slate500,
                          fontWeight: FontWeight.w700),
                      showCheckmark: false,
                      onSelected: (_) => setSheet(() => method = 'bank'),
                    ),
                  ],
                ),
              if (foreign) ...[
                const SizedBox(height: 12),
                TextField(
                  controller: fxCtrl,
                  keyboardType: const TextInputType.numberWithOptions(
                      decimal: true),
                  decoration: InputDecoration(
                    labelText: 'سعر الصرف عند التحصيل',
                    prefixIcon:
                        const Icon(Icons.currency_exchange_outlined),
                    errorText: fxError,
                  ),
                  onChanged: (_) => setSheet(() => fxError = null),
                ),
              ],
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('إرسال إشعار للعميل بالبريد',
                    style: TextStyle(fontSize: 13)),
                value: notify,
                activeThumbColor: BrandColors.emerald600,
                onChanged: (v) => setSheet(() => notify = v),
              ),
              const SizedBox(height: 8),
              GradientButton(
                label: 'مراجعة وتأكيد الدفعة',
                icon: Icons.check_circle_outline,
                onPressed: () {
                  final amount = parseArabicNumber(amountCtrl.text);
                  if (amount == null || amount <= 0) {
                    setSheet(() => amountError =
                        'المبلغ يجب أن يكون أكبر من صفر.');
                    return;
                  }
                  if (amount > remaining + 0.01) {
                    setSheet(() => amountError =
                        'المبلغ أكبر من المتبقي (${_money(remaining, currency)}).');
                    return;
                  }
                  if (foreign) {
                    final fx = parseArabicNumber(fxCtrl.text);
                    if (fx == null || fx <= 0) {
                      setSheet(() => fxError =
                          'سعر الصرف مطلوب لتحصيل فاتورة بعملة أجنبية.');
                      return;
                    }
                  }
                  Navigator.of(sheetContext).pop(true);
                },
              ),
            ],
            ),
          ),
        ),
      ),
    );
    if (confirmed != true || !mounted) return;

    final amount = parseArabicNumber(amountCtrl.text) ?? 0;
    final fx = foreign ? parseArabicNumber(fxCtrl.text) : null;
    final methodName = methods.isNotEmpty
        ? textOr(
            methods
                .where((m) =>
                    (m['id'] as num?)?.toInt() == paymentMethodId)
                .map((m) => m['name'])
                .firstOrNull,
            'طريقة دفع')
        : _paymentMethodAr(method);
    final baseCurrency =
        textOr(_inv['base_currency'], currency).toUpperCase();

    // Explicit confirmation guard — nothing is sent before this.
    final go = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        scrollable: true,
        title: const Text('تأكيد تسجيل الدفعة'),
        content: Text(
          // Item 11: full summary — amount, method, remaining,
          // exchange, email notice, first-payment rule.
          'العميل: ${textOr(_inv['customer_name'], 'العميل')}\n'
          'الفاتورة: ${_inv['number']}\n'
          'المبلغ: ${_money(amount, currency)}\n'
          'طريقة الدفع: $methodName\n'
          'المتبقي بعدها: ${_money(remaining - amount, currency)}'
          '${foreign && fx != null ? '\nسعر الصرف: $fx — يعادل ${_money(amount * fx, baseCurrency)}' : ''}'
          '\nإشعار البريد للعميل: ${notify ? 'سيُرسل' : 'لن يُرسل'}'
          '${pending ? '\nهذه أول دفعة، وستُرحّل الفاتورة كاملة محاسبيًا عند التسجيل.' : ''}',
          style: const TextStyle(height: 1.7),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(false),
            child: const Text('رجوع'),
          ),
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(true),
            child: const Text('تأكيد التسجيل'),
          ),
        ],
      ),
    );
    if (go != true || !mounted || _paying) return;
    setState(() => _paying = true);
    try {
      final result = await ref.read(invoicesRepoProvider).recordPayment(
            widget.invoiceId,
            amount: amount,
            method: method,
            paymentMethodId: paymentMethodId,
            exchangeRate: fx,
            notifyCustomer: notify,
          );
      if (!mounted) return;
      // أ5 — merge payment + updated invoice from the response
      // itself (first-payment recognition state included); the
      // list underneath refreshes via the surface bump.
      final brief =
          (result['invoice'] as Map?)?.cast<String, dynamic>();
      final payment =
          (result['payment'] as Map?)?.cast<String, dynamic>();
      setState(() {
        _inv = {
          ..._inv,
          ...?brief,
          'payments': [
            ...((_inv['payments'] as List?) ?? const []),
            if (payment != null)
              {...payment, 'method': methodName},
          ],
        };
      });
      bumpSurfaces([Surfaces.invoices],
          detail: {'invoice': brief});
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(result['recognized_now'] == true
              ? 'تم تسجيل الدفعة ورُحّلت الفاتورة عند أول دفعة.'
              : 'تم تسجيل الدفعة بنجاح.'),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(e is ApiException
              ? e.userMessage
              : 'تعذّر تسجيل الدفعة. حاول مرة أخرى.'),
        ),
      );
    } finally {
      if (mounted) setState(() => _paying = false);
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
          _title('الفاتورة', 'تعذّر تحميل بيانات الفاتورة.'),
          ModuleCard(
            icon: Icons.receipt_long_outlined,
            title: 'رجوع إلى الفواتير',
            subtitle: 'كل فواتير الشركة',
            onTap: () => context.go('/invoices'),
          ),
          RetryButton(onRetry: _load),
        ],
      );
    }
    final inv = _inv;
    final currency = (inv['currency'] ?? '').toString();
    final items = ((inv['items'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final payments = ((inv['payments'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: _title(
                  (inv['customer_name'] ?? 'زبون نقدي').toString(),
                  'فاتورة ${inv['number']} · إصدار ${dateAr(inv['issue_date'])} · استحقاق ${relativeDateAr(inv['due_date'])}',
                ),
              ),
              _statusChip(inv),
            ],
          ),
          SectionCard(
            icon: Icons.account_balance_outlined,
            title: 'حالة الترحيل المحاسبي',
            subtitle: (inv['recognition_label_ar'] ?? '').toString(),
            child: Column(
              children: [
                _row('الإجمالي', _money(inv['total'], currency)),
                _row('المدفوع', _money(inv['paid_amount'], currency)),
                _row('المتبقي', _money(inv['remaining'], currency),
                    bold: true),
              ],
            ),
          ),
          const SizedBox(height: 14),
          SectionCard(
            icon: Icons.list_alt_outlined,
            title: 'بنود الفاتورة',
            child: Column(
              children: [
                if (items.isEmpty)
                  const Text('لا توجد بنود مسجلة على هذه الفاتورة.',
                      style: TextStyle(color: BrandColors.slate500)),
                for (final it in items)
                  _row(
                    '${textOr(it['description'], 'بند')} × ${it['quantity'] ?? 1}',
                    _money(it['line_total'], currency),
                  ),
                const Divider(),
                _row('المجموع قبل الضريبة',
                    _money(inv['subtotal'], currency)),
                _row('الضريبة', _money(inv['tax_amount'], currency)),
                _row('الإجمالي', _money(inv['total'], currency),
                    bold: true),
              ],
            ),
          ),
          const SizedBox(height: 14),
          SectionCard(
            icon: Icons.payments_outlined,
            title: 'الدفعات المسجلة',
            subtitle: payments.isEmpty
                ? 'لم تُسجّل أي دفعة بعد.'
                : null,
            child: Column(
              children: [
                for (final p in payments)
                  _row(
                    '${relativeDateAr(p['payment_date'])} · ${_paymentMethodAr(p['method'])}',
                    _money(p['amount'], currency),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 16),
          if (inv['status'] == 'DRAFT') ...[
            GradientButton(
              label: _paying ? 'جاري الإرسال…' : 'إرسال هذه المسودة',
              icon: Icons.send_outlined,
              loading: _paying,
              onPressed: _paying ? null : _sendDraft,
            ),
            const SizedBox(height: 10),
            OutlinedButton.icon(
              onPressed: _paying
                  ? null
                  : () async {
                      await context
                          .push('/invoices/${inv['id']}/edit');
                      if (mounted) _load();
                    },
              icon: const Icon(Icons.edit_outlined),
              label: const Text('تعديل المسودة'),
              style: OutlinedButton.styleFrom(
                  minimumSize: const Size.fromHeight(50)),
            ),
            const SizedBox(height: 12),
          ],
          // Item 18 — invoice PDF via the system share sheet
          // (guarded; nothing is sent automatically).
          OutlinedButton.icon(
            onPressed: () async {
              final ok = await confirmSharePdf(context,
                  title: 'مشاركة PDF الفاتورة',
                  summary:
                      'هنجهّز PDF الفاتورة ${inv['number'] ?? ''} '
                      'ونفتح مشاركة الجهاز. لن يُرسل شيء '
                      'تلقائيًا — إنت تختار لمن تبعته.');
              if (!ok || !mounted) return;
              await sharePdfFromApi(
                context,
                ref.read(apiClientProvider),
                path: '/api/v1/invoices/${inv['id']}/pdf',
                filename:
                    'invoice-${inv['number'] ?? inv['id']}.pdf',
                shareText:
                    'فاتورة ${inv['number'] ?? ''} من مرصود',
              );
            },
            icon: const Icon(Icons.picture_as_pdf_outlined),
            label: const Text('مشاركة PDF الفاتورة'),
            style: OutlinedButton.styleFrom(
                minimumSize: const Size.fromHeight(50)),
          ),
          const SizedBox(height: 12),
          if (inv['can_record_payment'] == true)
            GradientButton(
              label: _paying
                  ? 'جاري تسجيل الدفعة…'
                  : inv['recognition_pending'] == true
                      ? 'تسجيل أول دفعة وترحيل الفاتورة'
                      : 'تسجيل دفعة',
              icon: Icons.payments_outlined,
              loading: _paying,
              onPressed: _paying ? null : _recordPayment,
            )
          else
            const SectionCard(
              icon: Icons.info_outline,
              title: 'لا يمكن تسجيل دفعة على هذه الفاتورة',
              subtitle:
                  'الفاتورة مدفوعة بالكامل أو ملغاة، أو ما زالت مسودة تحتاج الإرسال أولًا.',
              child: SizedBox.shrink(),
            ),
          const SizedBox(height: 14),
          if (inv['customer_id'] != null) ...[
            ModuleCard(
              icon: Icons.person_outline,
              title: 'ملف العميل',
              subtitle: (inv['customer_name'] ?? '').toString(),
              onTap: () => context.push('/customers/${inv['customer_id']}'),
            ),
            const SizedBox(height: 10),
          ],
          ModuleCard(
            icon: Icons.receipt_long_outlined,
            title: 'كل الفواتير',
            subtitle: 'قائمة فواتير الشركة وفلاترها',
            onTap: () => context.go('/invoices'),
          ),
                  ],
      ),
    );
  }
}
