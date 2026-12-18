// MARSOUD-MOBILE-FOUNDATION-CRM-01 — company surfaces foundation.
//
// CRM is visible and real in this batch: leads (existing) +
// customers (new /api/v1/customers). Invoices + collection are
// real since MARSOUD-MOBILE-INVOICES-01 (features/invoices/).
// WhatsApp is real since MARSOUD-MOBILE-WHATSAPP-01
// (features/whatsapp/). Contracts are real since
// MARSOUD-MOBILE-CONTRACTS-01 (features/contracts/).
// Approvals + basic reports are real since
// MARSOUD-MOBILE-APPROVALS-REPORTS-01 (features/approvals/,
// features/reports/).
// «المزيد» lists every Marsoud module; each card opens a live
// screen or its guided module screen — never a dead card.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/capabilities.dart';
import '../../data/crm_repository.dart';
import '../../data/form_drafts.dart';
import '../../data/mobile_extras_repository.dart';
import '../../data/realtime.dart';
import '../../data/realtime_surfaces.dart';
import '../../utils/format.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

Widget _page(List<Widget> children) => ListView(
      padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
      children: children,
    );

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

Widget _gap() => const SizedBox(height: 10);

// ─── CRM hub ─────────────────────────────────────────────────────
final _crmCounts = FutureProvider.autoDispose<Map<String, int>>((ref) async {
  ref.keepAliveFor();
  watchSurface(ref, Surface.crm);
  // ب3 — one counters request; safe fallback to two parallel
  // limit=1 reads on an older server (never 50 leads to count).
  try {
    final m = await ref.watch(crmRepoProvider).crmCounts();
    return {
      'leads': (m['leads'] as num?)?.toInt() ?? -1,
      'customers': (m['customers'] as num?)?.toInt() ?? -1,
    };
  } catch (_) {
    final results = await Future.wait([
      ref
          .watch(mobileExtrasRepoProvider)
          .leads(limit: 1)
          .then((m) => (m['total'] as num?)?.toInt() ?? -1)
          .catchError((_) => -1),
      ref
          .watch(crmRepoProvider)
          .customers(limit: 1)
          .then((m) => (m['total'] as num?)?.toInt() ?? -1)
          .catchError((_) => -1),
    ]);
    return {'leads': results[0], 'customers': results[1]};
  }
});

final _customerOptionsProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>(
        (ref) => ref.watch(crmRepoProvider).customerOptions());

class CrmScreen extends ConsumerWidget {
  const CrmScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final counts = ref.watch(_crmCounts).valueOrNull ?? const {};
    String n(String k) =>
        (counts[k] ?? -1) < 0 ? 'افتح للعرض' : '${counts[k]}';
    return _page([
      _title('إدارة علاقات العملاء CRM',
          'العملاء المحتملون والعملاء الفعليون في مكان واحد، مربوطين بمهامك ومشاريعك.'),
      ModuleCard(
        icon: Icons.track_changes_outlined,
        title: 'العملاء المحتملون',
        subtitle: 'مراحل ومتابعات وأنشطة — ${n('leads')}',
        onTap: () => context.go('/leads'),
      ),
      _gap(),
      ModuleCard(
        icon: Icons.people_outline,
        title: 'العملاء',
        subtitle: 'بيانات التواصل والأرصدة — ${n('customers')}',
        onTap: () => context.go('/customers'),
      ),
      _gap(),
      ModuleCard(
        icon: Icons.chat_bubble_outline,
        title: 'محادثات واتساب',
        subtitle: 'صندوق محادثات الشركة وربطه بالعميل',
        onTap: () => context.go('/whatsapp'),
      ),
      _gap(),
      ModuleCard(
        icon: Icons.calendar_month_outlined,
        title: 'اجتماعاتي ومتابعاتي',
        subtitle: 'مواعيد العملاء والمتابعات القادمة',
        onTap: () => context.go('/meetings'),
      ),

    ]);
  }
}

// ─── Customers ───────────────────────────────────────────────────
// MARSOUD-MOBILE-REALTIME-SCREENS-01 (أ5/ب2/ب4) — local state
// like invoices: instant cached paint, lazy builder, and
// create/edit/delete merge into the list underneath with no
// POST-then-GET round trip.
class CustomersScreen extends ConsumerStatefulWidget {
  const CustomersScreen({super.key});
  @override
  ConsumerState<CustomersScreen> createState() => _CustomersState();
}

class _CustomersState extends ConsumerState<CustomersScreen> {
  String _q = '';
  bool _loading = true;
  bool _hasData = false;
  Object? _error;
  List<Map<String, dynamic>> _rows = const [];
  int _total = 0;
  bool _loadingMore = false;
  DateTime? _savedAt;
  bool _cached = false;
  void Function()? _unlisten;

  @override
  void initState() {
    super.initState();
    _unlisten = SurfaceBus.instance.listen(Surfaces.customers, () {
      if (!mounted) return;
      final detail =
          SurfaceBus.instance.lastDetail(Surfaces.customers);
      final deletedId = detail?['deleted_customer_id'];
      final customer =
          (detail?['customer'] as Map?)?.cast<String, dynamic>();
      if (deletedId != null) {
        setState(() {
          _rows = _rows.where((r) => r['id'] != deletedId).toList();
          if (_total > 0) _total -= 1;
        });
      } else if (customer != null && _hasData) {
        setState(() {
          final i = _rows.indexWhere((r) => r['id'] == customer['id']);
          if (i >= 0) {
            _rows = [..._rows]..[i] = {..._rows[i], ...customer};
          } else if (_q.isEmpty) {
            _rows = [customer, ..._rows];
            _total += 1;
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
      final cached = await ref.read(apiClientProvider).peekCache(
            'customers',
            query: {
              'limit': 50,
              'offset': 0,
              if (_q.trim().isNotEmpty) 'q': _q.trim(),
            },
          );
      if (cached != null && mounted && !_hasData) {
        final stamp = cacheStampOf(cached);
        setState(() {
          _rows = ((cached['customers'] as List?) ?? const [])
              .cast<Map<String, dynamic>>();
          _total = (cached['total'] as num?)?.toInt() ?? _rows.length;
          _hasData = true;
          _savedAt = stamp.$1;
          _cached = stamp.$2;
        });
      }
    }
    if (!mounted) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final m = await ref.read(crmRepoProvider).customers(q: _q);
      if (!mounted) return;
      final stamp = cacheStampOf(m);
      setState(() {
        _rows = ((m['customers'] as List?) ?? const [])
            .cast<Map<String, dynamic>>();
        _total = (m['total'] as num?)?.toInt() ?? _rows.length;
        _hasData = true;
        _loading = false;
        _savedAt = stamp.$1;
        _cached = stamp.$2;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  Future<void> _loadMore() async {
    if (_loadingMore) return;
    setState(() => _loadingMore = true);
    try {
      final r = await ref
          .read(crmRepoProvider)
          .customers(q: _q, offset: _rows.length);
      if (!mounted) return;
      setState(() => _rows = [
            ..._rows,
            ...((r['customers'] as List?) ?? const [])
                .cast<Map<String, dynamic>>(),
          ]);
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

  Future<void> _newCustomer() async {
    // The form returns the saved customer; the surface bump
    // merges it into this list — no refetch.
    await _openCustomerForm(context);
  }

  @override
  Widget build(BuildContext context) {
    final header = <Widget>[
      RefreshingBar(visible: _loading && _hasData),
      LastUpdatedStamp(savedAt: _savedAt, cached: _cached),
      _title('العملاء', 'عملاء شركتك الفعليون وأرصدتهم الحالية.'),
      InstantSearchField(
        hint: 'ابحث بالاسم أو الهاتف أو البريد',
        onSearch: (v) {
          _q = v;
          _load();
        },
      ),
      const SizedBox(height: 12),
      FilledButton.icon(
        onPressed: _newCustomer,
        icon: const Icon(Icons.person_add_alt_1),
        label: const Text('عميل جديد'),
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
        key: const PageStorageKey('customers-list'),
        physics: const AlwaysScrollableScrollPhysics(),
        keyboardDismissBehavior:
            ScrollViewKeyboardDismissBehavior.onDrag,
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
              title: 'العملاء غير متاحين لحسابك الآن',
              subtitle: _error is ApiException &&
                      (_error as ApiException).status == 403
                  ? 'صلاحيتك أو باقة شركتك لا تشمل عرض العملاء. اطلب تفعيلها من مدير الشركة.'
                  : 'تعذّر تحميل العملاء.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  ModuleCard(
                    icon: Icons.track_changes_outlined,
                    title: 'العملاء المحتملون',
                    subtitle: 'تابع الليدز والمتابعات المتاحة لك',
                    onTap: () => context.go('/leads'),
                  ),
                  RetryButton(onRetry: _load),
                ],
              ),
            ))
          else if (_rows.isEmpty)
            stateSliver(_q.isNotEmpty
                ? SectionCard(
                    child: EmptyState(
                      icon: Icons.search_off_outlined,
                      message: 'لا نتائج لبحثك «$_q» في العملاء.',
                      actionLabel: 'مسح البحث',
                      actionIcon: Icons.close,
                      onAction: () {
                        _q = '';
                        _load();
                      },
                    ),
                  )
                : SectionCard(
                    icon: Icons.people_outline,
                    title: 'لا يوجد عملاء بعد',
                    subtitle:
                        'أضف أول عميل من هنا، أو حوّل عميلًا محتملًا ربحته إلى عميل فعلي.',
                    child: FilledButton.icon(
                      onPressed: _newCustomer,
                      icon: const Icon(Icons.person_add_alt_1),
                      label: const Text('إضافة أول عميل'),
                    ),
                  ))
          else ...[
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(14, 0, 14, 0),
              sliver: SliverList.builder(
                itemCount: _rows.length,
                itemBuilder: (context, i) => Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: _CustomerCard(customer: _rows[i]),
                ),
              ),
            ),
            stateSliver(LoadMoreFooter(
              shown: _rows.length,
              total: _total,
              loading: _loadingMore,
              onLoadMore: _loadMore,
            )),
          ],
        ],
      ),
    );
  }
}

final _customerProvider = FutureProvider.autoDispose
    .family<Map<String, dynamic>, int>(
        (ref, id) => ref.watch(crmRepoProvider).customer(id));

class CustomerDetailScreen extends ConsumerWidget {
  final int customerId;
  const CustomerDetailScreen({super.key, required this.customerId});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(_customerProvider(customerId));
    return async.when(
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => _page([
        _title('العميل', arabicErrorMessage(e)),
        ModuleCard(
          icon: Icons.people_outline,
          title: 'رجوع إلى العملاء',
          subtitle: 'كل عملاء الشركة',
          onTap: () => context.go('/customers'),
        ),
        RetryButton(
            onRetry: () =>
                ref.invalidate(_customerProvider(customerId))),
      ]),
      data: (m) {
        final c = (m['customer'] as Map?)?.cast<String, dynamic>() ??
            const <String, dynamic>{};
        final phone = textOr(c['phone'], '');
        final email = textOr(c['email'], '');
        final waUser = textOr(c['whatsapp_username'], '');
        final balance = (c['balance'] as num?)?.toDouble() ?? 0;
        final active = c['is_active'] != false;

        Future<void> open(String url) async {
          final uri = Uri.tryParse(url);
          if (uri != null) {
            await launchUrl(uri, mode: LaunchMode.externalApplication);
          }
        }

        Future<void> edit() async {
          // Merged via the customers surface bump; the detail
          // provider is invalidated only as a silent refresh
          // behind the already-updated list.
          final saved = await _openCustomerForm(context, initial: c);
          if (saved != null) {
            ref.invalidate(_customerProvider(customerId));
          }
        }

        Future<void> deleteCustomer() async {
          final ok = await showDialog<bool>(
            context: context,
            builder: (ctx) => AlertDialog(
              scrollable: true,
              title: const Text('حذف العميل'),
              content: Text(
                'حذف «${textOr(c['name'], 'هذا العميل')}»؟\n'
                'إذا كان له فواتير أو رصيد سيُعطَّل بدل الحذف النهائي '
                'حفاظًا على القيود المحاسبية.',
                style: const TextStyle(height: 1.7),
              ),
              actions: [
                TextButton(
                  onPressed: () => Navigator.pop(ctx, false),
                  child: const Text('إلغاء'),
                ),
                FilledButton(
                  onPressed: () => Navigator.pop(ctx, true),
                  style: FilledButton.styleFrom(
                      backgroundColor: BrandColors.red700),
                  child: const Text('تأكيد الحذف'),
                ),
              ],
            ),
          );
          if (ok != true || !context.mounted) return;
          try {
            final r =
                await ref.read(crmRepoProvider).deleteCustomer(customerId);
            if (!context.mounted) return;
            ScaffoldMessenger.of(context).showSnackBar(SnackBar(
              content: Text(textOr(r['message'], 'تم حذف العميل.')),
            ));
            context.go('/customers');
          } catch (e) {
            if (!context.mounted) return;
            ScaffoldMessenger.of(context).showSnackBar(SnackBar(
              content: Text(arabicErrorMessage(e)),
              backgroundColor: Colors.red.shade600,
            ));
          }
        }

        Widget infoRow(IconData icon, String label, Object? value) =>
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 7),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Container(
                    padding: const EdgeInsets.all(8),
                    decoration: BoxDecoration(
                      color: BrandColors.emerald50,
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: Icon(icon,
                        size: 17, color: BrandColors.emerald700),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(label,
                            style: const TextStyle(
                                color: BrandColors.slate500,
                                fontSize: 11.5,
                                fontWeight: FontWeight.w700)),
                        const SizedBox(height: 2),
                        Text(textOr(value),
                            style: const TextStyle(
                                color: BrandColors.navy900,
                                fontSize: 13.5,
                                fontWeight: FontWeight.w700,
                                height: 1.5)),
                      ],
                    ),
                  ),
                ],
              ),
            );

        Widget action(IconData icon, String label, VoidCallback? onTap) =>
            Expanded(
              child: OutlinedButton.icon(
                onPressed: onTap,
                icon: Icon(icon, size: 18),
                label: Text(label),
              ),
            );

        return _page([
          Container(
            padding: const EdgeInsets.all(18),
            decoration: BoxDecoration(
              gradient: const LinearGradient(
                begin: Alignment.topRight,
                end: Alignment.bottomLeft,
                colors: [BrandColors.navy900, BrandColors.emerald700],
              ),
              borderRadius: BorderRadius.circular(22),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    CircleAvatar(
                      radius: 27,
                      backgroundColor:
                          Colors.white.withValues(alpha: 0.16),
                      child: Text(
                        textOr(c['name'], '؟').characters.first,
                        style: const TextStyle(
                            color: Colors.white,
                            fontSize: 22,
                            fontWeight: FontWeight.w800),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(textOr(c['name'], 'عميل'),
                              style: const TextStyle(
                                  color: Colors.white,
                                  fontSize: 20,
                                  fontWeight: FontWeight.w800)),
                          const SizedBox(height: 3),
                          Text(
                            active ? 'عميل نشط' : 'عميل معطّل',
                            style: TextStyle(
                                color: Colors.white
                                    .withValues(alpha: 0.82),
                                fontSize: 12.5),
                          ),
                        ],
                      ),
                    ),
                    IconButton(
                      tooltip: 'تعديل العميل',
                      onPressed: edit,
                      icon: const Icon(Icons.edit_outlined,
                          color: Colors.white),
                    ),
                    IconButton(
                      tooltip: 'حذف العميل',
                      onPressed: deleteCustomer,
                      icon: const Icon(Icons.delete_outline,
                          color: Colors.white),
                    ),
                  ],
                ),
                const SizedBox(height: 18),
                Text('الرصيد الحالي',
                    style: TextStyle(
                        color: Colors.white.withValues(alpha: 0.78),
                        fontSize: 12,
                        fontWeight: FontWeight.w700)),
                const SizedBox(height: 3),
                Text(moneyAr(balance, c['currency'],
                        alwaysDecimals: true),
                    style: const TextStyle(
                        color: Colors.white,
                        fontSize: 24,
                        fontWeight: FontWeight.w800)),
                Text(
                  balance > 0.005
                      ? 'مبلغ مستحق على العميل'
                      : balance < -0.005
                          ? 'رصيد دائن لصالح العميل'
                          : 'لا يوجد رصيد مستحق',
                  style: TextStyle(
                      color: Colors.white.withValues(alpha: 0.82),
                      fontSize: 12),
                ),
              ],
            ),
          ),
          const SizedBox(height: 14),
          Row(
            children: [
              action(Icons.call_outlined, 'اتصال',
                  phone.isEmpty ? null : () => open('tel:$phone')),
              const SizedBox(width: 8),
              action(
                Icons.chat_bubble_outline,
                'واتساب',
                (waUser.isEmpty && phone.isEmpty)
                    ? null
                    : () => open(waUser.isNotEmpty
                        ? 'https://wa.me/$waUser'
                        : 'https://wa.me/${phone.replaceAll(RegExp(r'[^0-9]'), '')}'),
              ),
              const SizedBox(width: 8),
              action(Icons.email_outlined, 'بريد',
                  email.isEmpty ? null : () => open('mailto:$email')),
            ],
          ),
          const SizedBox(height: 14),
          SectionCard(
            icon: Icons.contact_page_outlined,
            title: 'بيانات العميل',
            child: Column(
              children: [
                infoRow(Icons.person_outline, 'جهة الاتصال',
                    c['contact_person']),
                infoRow(Icons.phone_outlined, 'الهاتف', phone),
                infoRow(Icons.email_outlined, 'البريد الإلكتروني',
                    email),
                infoRow(Icons.chat_bubble_outline, 'واتساب',
                    waUser.isEmpty ? null : '@$waUser'),
                infoRow(Icons.location_on_outlined, 'العنوان',
                    c['address']),
                infoRow(Icons.badge_outlined, 'الرقم الضريبي',
                    c['tax_number']),
                if ((c['sales_rep'] as Map?)?['name'] != null)
                  infoRow(Icons.support_agent_outlined, 'مسؤول المبيعات',
                      (c['sales_rep'] as Map)['name']),
              ],
            ),
          ),
          const SizedBox(height: 14),
          FilledButton.icon(
            onPressed: () =>
                context.push('/invoices/new?customer_id=${c['id']}'),
            icon: const Icon(Icons.receipt_long_outlined),
            label: const Text('إنشاء فاتورة لهذا العميل'),
          ),
          const SizedBox(height: 10),
          ModuleCard(
            icon: Icons.receipt_long_outlined,
            title: 'فواتير العميل',
            subtitle: 'فواتيره وحالة تحصيلها وترحيلها',
            onTap: () =>
                context.push('/invoices?customer_id=${c['id']}'),
          ),
          _gap(),
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: edit,
                  icon: const Icon(Icons.edit_outlined),
                  label: const Text('تعديل البيانات'),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: deleteCustomer,
                  style: OutlinedButton.styleFrom(
                      foregroundColor: BrandColors.red700),
                  icon: const Icon(Icons.delete_outline),
                  label: const Text('حذف العميل'),
                ),
              ),
            ],
          ),
        ]);
      },
    );
  }
}

class _CustomerCard extends StatelessWidget {
  final Map<String, dynamic> customer;
  const _CustomerCard({required this.customer});

  @override
  Widget build(BuildContext context) {
    final c = customer;
    final balance = (c['balance'] as num?)?.toDouble() ?? 0;
    final active = c['is_active'] != false;
    final details = <String>[
      if (hasText(c['contact_person'])) textOr(c['contact_person']),
      if (hasText(c['phone'])) textOr(c['phone']),
      if (hasText(c['email'])) textOr(c['email']),
    ];
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(18),
      child: InkWell(
        onTap: () => context.push('/customers/${c['id']}'),
        borderRadius: BorderRadius.circular(18),
        child: Container(
          padding: const EdgeInsets.all(15),
          decoration: BoxDecoration(
            border: Border.all(color: BrandColors.slate200),
            borderRadius: BorderRadius.circular(18),
          ),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                width: 48,
                height: 48,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  gradient: const LinearGradient(colors: [
                    BrandColors.navy900,
                    BrandColors.emerald600,
                  ]),
                  borderRadius: BorderRadius.circular(15),
                ),
                child: Text(
                  textOr(c['name'], '؟').characters.first,
                  style: const TextStyle(
                      color: Colors.white,
                      fontSize: 19,
                      fontWeight: FontWeight.w800),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Text(textOr(c['name'], 'عميل'),
                            style: const TextStyle(
                                color: BrandColors.navy900,
                                fontSize: 15,
                                fontWeight: FontWeight.w800)),
                        if (!active)
                          Container(
                            padding: const EdgeInsets.symmetric(
                                horizontal: 7, vertical: 2),
                            decoration: BoxDecoration(
                              color: BrandColors.red50,
                              borderRadius: BorderRadius.circular(999),
                            ),
                            child: const Text('معطّل',
                                style: TextStyle(
                                    color: BrandColors.red700,
                                    fontSize: 10.5,
                                    fontWeight: FontWeight.w800)),
                          ),
                      ],
                    ),
                    if (details.isNotEmpty) ...[
                      const SizedBox(height: 4),
                      Text(details.join(' · '),
                          style: const TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 12,
                              height: 1.5)),
                    ],
                    const SizedBox(height: 8),
                    Text(
                      balance.abs() <= 0.005
                          ? 'لا يوجد رصيد مستحق'
                          : 'الرصيد: ${moneyAr(balance, c['currency'], alwaysDecimals: true)}',
                      style: TextStyle(
                          color: balance > 0.005
                              ? BrandColors.amber700
                              : BrandColors.emerald700,
                          fontSize: 12.5,
                          fontWeight: FontWeight.w800),
                    ),
                  ],
                ),
              ),
              const Icon(Icons.chevron_left,
                  color: BrandColors.slate400),
            ],
          ),
        ),
      ),
    );
  }
}

Future<Map<String, dynamic>?> _openCustomerForm(BuildContext context,
    {Map<String, dynamic>? initial}) {
  return showModalBottomSheet<Map<String, dynamic>>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (ctx) => Padding(
      padding:
          EdgeInsets.only(bottom: MediaQuery.of(ctx).viewInsets.bottom),
      child: _CustomerFormSheet(initial: initial),
    ),
  );
}

class _CustomerFormSheet extends ConsumerStatefulWidget {
  final Map<String, dynamic>? initial;
  const _CustomerFormSheet({this.initial});

  @override
  ConsumerState<_CustomerFormSheet> createState() =>
      _CustomerFormSheetState();
}

class _CustomerFormSheetState
    extends ConsumerState<_CustomerFormSheet> {
  late final _name =
      TextEditingController(text: textOr(widget.initial?['name'], ''));
  late final _contact = TextEditingController(
      text: textOr(widget.initial?['contact_person'], ''));
  late final _phone =
      TextEditingController(text: textOr(widget.initial?['phone'], ''));
  late final _email =
      TextEditingController(text: textOr(widget.initial?['email'], ''));
  late final _wa = TextEditingController(
      text: textOr(widget.initial?['whatsapp_username'], ''));
  late final _address = TextEditingController(
      text: textOr(widget.initial?['address'], ''));
  late final _tax = TextEditingController(
      text: textOr(widget.initial?['tax_number'], ''));
  late final _commission = TextEditingController(
      text: widget.initial?['commission_rate']?.toString() ?? '');
  final _openingBalance = TextEditingController();
  late bool _active = widget.initial?['is_active'] != false;
  late int? _salesRepId =
      (widget.initial?['sales_rep_id'] as num?)?.toInt();
  bool _saving = false;
  // ب6 — draft for a NEW customer (edit persists on save).
  final _autosaver = DraftAutosaver();
  Map<String, dynamic>? _pendingDraft;

  bool get _editing => widget.initial?['id'] != null;

  (int?, int?) get _ids {
    final session = ref.read(authProvider).valueOrNull;
    return (session?.user.id, session?.activeCompanyId);
  }

  Map<String, dynamic> _draftFields() => {
        'name': _name.text,
        'contact_person': _contact.text,
        'phone': _phone.text,
        'email': _email.text,
        'whatsapp_username': _wa.text,
        'address': _address.text,
        'tax_number': _tax.text,
        'commission_rate': _commission.text,
      };

  void _touchDraft() {
    if (_editing) return;
    _autosaver.schedule(() async {
      final (uid, cid) = _ids;
      await FormDrafts.save(
          userId: uid,
          companyId: cid,
          entity: 'customer_new',
          fields: _draftFields());
    });
  }

  Future<void> _clearDraft() async {
    if (_editing) return;
    final (uid, cid) = _ids;
    await FormDrafts.clear(
        userId: uid, companyId: cid, entity: 'customer_new');
  }

  @override
  void initState() {
    super.initState();
    if (!_editing) {
      WidgetsBinding.instance.addPostFrameCallback((_) async {
        final (uid, cid) = _ids;
        final draft = await FormDrafts.load(
            userId: uid, companyId: cid, entity: 'customer_new');
        if (draft != null && mounted) {
          setState(() => _pendingDraft = draft);
        }
      });
    }
  }

  @override
  void dispose() {
    _autosaver.dispose();
    for (final c in [
      _name,
      _contact,
      _phone,
      _email,
      _wa,
      _address,
      _tax,
      _commission,
      _openingBalance,
    ]) {
      c.dispose();
    }
    super.dispose();
  }

  Widget _field(TextEditingController c, String label,
          {TextInputType? keyboard, int lines = 1}) =>
      Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: TextField(
          controller: c,
          keyboardType: keyboard,
          minLines: lines,
          maxLines: lines == 1 ? 1 : lines + 2,
          textInputAction:
              lines == 1 ? TextInputAction.next : TextInputAction.newline,
          onChanged: (_) => _touchDraft(),
          decoration: InputDecoration(labelText: label),
        ),
      );

  Future<void> _save() async {
    if (_name.text.trim().isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('اسم العميل مطلوب.')),
      );
      return;
    }
    final opening =
        parseArabicNumber(_openingBalance.text.trim()) ?? 0;
    if (!_editing && opening.abs() > 0.001) {
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          scrollable: true,
          title: const Text('تأكيد الرصيد الافتتاحي'),
          content: Text(
            'سيُسجَّل رصيد افتتاحي قدره '
            '${moneyAr(opening, widget.initial?['currency'])} '
            'على العميل ويؤثر في القيود المحاسبية. هل تؤكد؟',
            style: const TextStyle(height: 1.7),
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('رجوع')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('تأكيد')),
          ],
        ),
      );
      if (ok != true) return;
    }
    setState(() => _saving = true);
    final body = <String, dynamic>{
      'name': _name.text.trim(),
      'contact_person': _contact.text.trim(),
      'phone': _phone.text.trim(),
      'email': _email.text.trim(),
      'whatsapp_username': _wa.text.trim(),
      'address': _address.text.trim(),
      'tax_number': _tax.text.trim(),
      'sales_rep_id': _salesRepId,
      'commission_rate':
          parseArabicNumber(_commission.text.trim()),
      if (_editing) 'is_active': _active,
      if (!_editing && opening.abs() > 0.001)
        'opening_balance': opening,
    };
    try {
      final r = _editing
          ? await ref.read(crmRepoProvider).updateCustomer(
              (widget.initial!['id'] as num).toInt(), body)
          : await ref.read(crmRepoProvider).createCustomer(body);
      await _clearDraft();
      if (!mounted) return;
      // أ5 — return the saved customer so the list/detail merge
      // it locally instead of refetching.
      Navigator.pop(
          context,
          (r['customer'] as Map?)?.cast<String, dynamic>() ??
              <String, dynamic>{});
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(_editing
            ? 'تم حفظ تعديلات العميل.'
            : 'تمت إضافة العميل.'),
      ));
    } catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(arabicErrorMessage(e)),
        backgroundColor: Colors.red.shade600,
      ));
    }
  }

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(18, 4, 18, 24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(_editing ? 'تعديل العميل' : 'عميل جديد',
              style: const TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w800,
                  color: BrandColors.navy900)),
          const SizedBox(height: 6),
          const Text(
            'بيانات التواصل والفوترة. اسم العميل فقط هو المطلوب، '
            'والباقي يمكن إكماله لاحقًا.',
            style: TextStyle(
                color: BrandColors.slate500, height: 1.6),
          ),
          const SizedBox(height: 16),
          if (_pendingDraft != null)
            ResumeDraftBar(
              onResume: () {
                final d = _pendingDraft!;
                setState(() {
                  _pendingDraft = null;
                  _name.text = textOr(d['name'], '');
                  _contact.text = textOr(d['contact_person'], '');
                  _phone.text = textOr(d['phone'], '');
                  _email.text = textOr(d['email'], '');
                  _wa.text = textOr(d['whatsapp_username'], '');
                  _address.text = textOr(d['address'], '');
                  _tax.text = textOr(d['tax_number'], '');
                  _commission.text =
                      textOr(d['commission_rate'], '');
                });
              },
              onDiscard: () {
                setState(() => _pendingDraft = null);
                _clearDraft();
              },
            ),
          _field(_name, 'اسم العميل *'),
          _field(_contact, 'جهة الاتصال'),
          _field(_phone, 'الهاتف',
              keyboard: TextInputType.phone),
          _field(_email, 'البريد الإلكتروني',
              keyboard: TextInputType.emailAddress),
          _field(_wa, 'اسم مستخدم واتساب (بدون @)'),
          _field(_address, 'العنوان', lines: 2),
          _field(_tax, 'الرقم الضريبي'),
          Consumer(builder: (context, ref, _) {
            final options =
                ref.watch(_customerOptionsProvider).valueOrNull;
            final reps = ((options?['sales_reps'] as List?) ??
                    const [])
                .cast<Map<String, dynamic>>();
            final valid = reps.any(
                (r) => (r['id'] as num?)?.toInt() == _salesRepId);
            return Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: DropdownButtonFormField<int?>(
                isExpanded: true,
                initialValue: valid ? _salesRepId : null,
                decoration: const InputDecoration(
                    labelText: 'مندوب المبيعات (اختياري)'),
                items: [
                  const DropdownMenuItem<int?>(
                      value: null, child: Text('بدون مندوب')),
                  for (final r in reps)
                    DropdownMenuItem<int?>(
                      value: (r['id'] as num).toInt(),
                      child: Text(textOr(r['name'], 'مندوب')),
                    ),
                ],
                onChanged: (v) =>
                    setState(() => _salesRepId = v),
              ),
            );
          }),
          _field(_commission, 'نسبة عمولة المبيعات % (اختياري)',
              keyboard: const TextInputType.numberWithOptions(
                  decimal: true)),
          if (!_editing)
            _field(_openingBalance,
                'الرصيد الافتتاحي (اختياري، موجب = مستحق على العميل)',
                keyboard: const TextInputType.numberWithOptions(
                    decimal: true, signed: true)),
          if (_editing)
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('عميل نشط'),
              subtitle: const Text(
                  'إيقافه يخفيه من قوائم الاختيار دون حذف تاريخه.'),
              value: _active,
              onChanged: (v) => setState(() => _active = v),
            ),
          const SizedBox(height: 8),
          FilledButton.icon(
            onPressed: _saving ? null : _save,
            icon: _saving
                ? const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.check),
            label: Text(_editing ? 'حفظ التعديلات' : 'إضافة العميل'),
          ),
        ],
      ),
    );
  }
}

// ─── Guided module screens (honest, no fake data) ────────────────
class _ModuleInfo {
  final String title;
  final String subtitle;
  final IconData icon;
  final String status;
  final List<(String, String, IconData, String)> actions;
  const _ModuleInfo(this.title, this.subtitle, this.icon, this.status,
      this.actions);
}

const _modules = <String, _ModuleInfo>{
  'contracts': _ModuleInfo(
    'العقود وتشغيل المشاريع',
    'سبرنتات وقبول العميل ودفعات ومحاضر قبول، بحارس تأكيد قبل أي إجراء خارجي.',
    Icons.description_outlined,
    'العقود متاحة على الموبايل الآن: لوحة وسبرنتات وقبول ودفعات.',
    [
      ('العقود', 'لوحة العقود والسبرنتات والدفعات', Icons.description_outlined, '/contracts'),
      ('المشاريع', 'مشاريع الشركة ومهامها', Icons.folder_outlined, '/projects'),
      ('مهامي', 'مهامك المفتوحة اليوم', Icons.check_circle_outline, '/tasks'),
      ('العملاء', 'عملاء العقود وأرصدتهم', Icons.people_outline, '/customers'),
    ],
  ),
  'reports': _ModuleInfo(
    'التقارير',
    'مبيعات وتحصيل وذمم وتدفق نقدي وليدز ومهام بفلتر فترة.',
    Icons.bar_chart_outlined,
    'التقارير الأساسية متاحة على الموبايل الآن، وكل رقم يفتح قائمته.',
    [
      ('التقارير', 'مؤشرات الفترة وقوائمها', Icons.bar_chart_outlined, '/reports'),
      ('الموافقات', 'ما ينتظر قرار المدير', Icons.fact_check_outlined, '/approvals'),
      ('الفواتير والتحصيل', 'فواتير ودفعات وذمم', Icons.receipt_long_outlined, '/invoices'),
    ],
  ),
  'treasury': _ModuleInfo('الخزينة والمحاسبة', 'قيود وخزينة وإقفال فترة وموازنات.', Icons.account_balance_outlined,
      'المحاسبة تعمل على الويب الآن، وقراءات الموبايل في دفعة الإدارة.', [
    ('حسابي', 'عهدك وطلباتك', Icons.account_balance_wallet_outlined, '/home'),
    ('العملاء', 'ذمم العملاء', Icons.people_outline, '/customers'),
  ]),
  'inventory': _ModuleInfo('المخزون والمشتريات', 'منتجات ومخازن وأوامر شراء وفواتير موردين.', Icons.inventory_2_outlined,
      'المخزون والمشتريات يعملان على الويب الآن، وقراءات الموبايل لاحقًا.', [
    ('عهدي العينية', 'العهد المسلمة لك', Icons.inventory_2_outlined, '/items'),
    ('الدعم الفني', 'اطلب مساعدة', Icons.support_agent_outlined, '/support'),
  ]),
  'hr': _ModuleInfo('الموارد البشرية', 'موظفون وحضور وإجازات ورواتب وموافقات مدير.', Icons.badge_outlined,
      'حضورك وطلباتك متاحة الآن، وموافقات المدير متاحة على الموبايل.', [
    ('الموافقات', 'إجازة واستئذان وسلف وعهد وطلبات شراء', Icons.fact_check_outlined, '/approvals'),
    ('حسابي', 'حضور وطلبات وتقارير يومية', Icons.person_outline, '/home'),
    ('طلباتي', 'إجازة وإذن وسلفة', Icons.mail_outline, '/requests'),
    ('جدولي', 'مناوباتك القادمة', Icons.calendar_month_outlined, '/schedule'),
  ]),
  'agents': _ModuleInfo('وكلاء مرصود', 'فهيم أفندي المحاسب، عبدالغفور البرعي المحلل، وابن الشركة الدليل.', Icons.smart_toy_outlined,
      'الوكلاء الثلاثة متاحون على الموبايل الآن، كل واحد بمحادثته وصلاحيته.', [
    ('وكلاء مرصود', 'فهيم أفندي · عبدالغفور البرعي · ابن الشركة', Icons.smart_toy_outlined, '/agents'),
    ('الدعم الفني', 'مساعدة فريق مرصود', Icons.support_agent_outlined, '/support'),
  ]),
  'settings': _ModuleInfo('الإعدادات والصلاحيات', 'إعدادات الشركة والمستخدمون والأدوار والباقة وربط الوكلاء.', Icons.settings_outlined,
      'الإعدادات الكاملة على الويب الآن. حسابك وشركتك الحالية من هنا:', [
    ('حسابي', 'بياناتك وأمان حسابك', Icons.person_outline, '/home'),
    ('المزيد', 'كل وحدات مرصود', Icons.grid_view_outlined, '/more'),
  ]),
  'portal': _ModuleInfo('بوابة العميل', 'مشاريع وعقود وفواتير ودعم العميل في بوابة موحدة.', Icons.language_outlined,
      'بوابة العميل تعمل على الويب الآن، ووضع العميل على الموبايل قرار منتج مستقل.', [
    ('العملاء', 'عملاء الشركة', Icons.people_outline, '/customers'),
    ('الدعم الفني', 'تذاكر الدعم', Icons.support_agent_outlined, '/support'),
  ]),
};

class ModuleScreen extends StatelessWidget {
  final String moduleKey;
  const ModuleScreen({super.key, required this.moduleKey});
  @override
  Widget build(BuildContext context) {
    final info = _modules[moduleKey] ?? _modules['reports']!;
    return _page([
      _title(info.title, info.subtitle),
      SectionCard(
        icon: info.icon,
        title: 'الحالة الحالية بصراحة',
        subtitle: info.status,
        child: const SizedBox.shrink(),
      ),
      const SizedBox(height: 14),
      for (final a in info.actions) ...[
        ModuleCard(
          icon: a.$3,
          title: a.$1,
          subtitle: a.$2,
          onTap: () => context.go(a.$4),
        ),
        _gap(),
      ],

    ]);
  }
}

// ─── More: every Marsoud module, every card clickable ────────────
// MARSOUD-MOBILE-UX18-01 (item 14, 2026-12-18) — honest
// navigation: cards the role+plan cannot open are hidden
// (server access map), instant search filters the grid,
// waiting-count badges (approvals/notifications/whatsapp),
// two-column grid, and web-only modules carry their «على
// الويب» badge on the card itself.
class _MoreItem {
  final IconData icon;
  final String title;
  final String sub;
  final String route;
  final String? capKey; // null = always-safe personal
  final String? badgeKey;
  final bool webOnly;
  const _MoreItem(this.icon, this.title, this.sub, this.route,
      {this.capKey, this.badgeKey, this.webOnly = false});
}

const _moreGroups = <(String, List<_MoreItem>)>[
  ('إدارة علاقات العملاء CRM', [
    _MoreItem(Icons.track_changes_outlined, 'العملاء المحتملون',
        'مراحل ومتابعات وأنشطة', '/leads', capKey: 'leads'),
    _MoreItem(Icons.people_outline, 'العملاء',
        'بيانات التواصل والأرصدة', '/customers',
        capKey: 'customers'),
    _MoreItem(Icons.chat_bubble_outline, 'واتساب الأعمال',
        'محادثات وقوالب ورد ذكي', '/whatsapp',
        capKey: 'whatsapp', badgeKey: 'whatsapp'),
    _MoreItem(Icons.calendar_month_outlined, 'اجتماعاتي',
        'مواعيد ومتابعات', '/meetings'),
  ]),
  ('إدارة العمل', [
    _MoreItem(Icons.check_circle_outline, 'مهامي',
        'مهامك المفتوحة والمنجزة', '/tasks'),
    _MoreItem(Icons.folder_outlined, 'المشاريع',
        'مشاريع الشركة ومهامها', '/projects',
        capKey: 'projects'),
    _MoreItem(Icons.description_outlined, 'العقود وتشغيل المشاريع',
        'سبرنتات وقبول ودفعات', '/contracts',
        capKey: 'contracts'),
    _MoreItem(Icons.archive_outlined, 'أرشيفي',
        'مهامك المؤرشفة', '/archive'),
  ]),
  ('المالية', [
    _MoreItem(Icons.receipt_long_outlined, 'الفواتير والتحصيل',
        'فواتير ودفعات وذمم عملاء', '/invoices',
        capKey: 'invoices'),
    _MoreItem(Icons.fact_check_outlined, 'الموافقات',
        'إجازة وسلف وعهد وطلبات شراء تنتظر قرارك', '/approvals',
        capKey: 'approvals', badgeKey: 'approvals'),
    _MoreItem(Icons.bar_chart_outlined, 'التقارير',
        'مبيعات وتحصيل وذمم وتدفق وليدز ومهام', '/reports',
        capKey: 'reports'),
    _MoreItem(Icons.account_balance_outlined, 'الخزينة والمحاسبة',
        'قيود وإقفال فترة', '/module/treasury',
        capKey: 'treasury', webOnly: true),
    _MoreItem(Icons.inventory_2_outlined, 'المخزون والمشتريات',
        'منتجات وموردون وأوامر شراء', '/module/inventory',
        capKey: 'inventory', webOnly: true),
  ]),
  ('الشركة والموظفون', [
    _MoreItem(Icons.badge_outlined, 'الموارد البشرية',
        'حضور وإجازات ورواتب وموافقات', '/module/hr',
        capKey: 'hr', webOnly: true),
    _MoreItem(Icons.person_outline, 'حسابي',
        'حضور وطلبات وعهد وملفات', '/home'),
    _MoreItem(Icons.language_outlined, 'بوابة العميل',
        'مشاريع وعقود وفواتير العميل', '/module/portal',
        webOnly: true),
  ]),
  ('الذكاء والإعدادات', [
    _MoreItem(Icons.smart_toy_outlined, 'وكلاء مرصود',
        'فهيم أفندي · عبدالغفور البرعي · ابن الشركة', '/agents',
        capKey: 'agents'),
    _MoreItem(Icons.settings_outlined, 'الإعدادات والصلاحيات',
        'شركة ومستخدمون وباقة وربط وكلاء', '/module/settings',
        capKey: 'settings', webOnly: true),
    _MoreItem(Icons.notifications_none, 'الإشعارات',
        'تنبيهات مرصود', '/notifications',
        badgeKey: 'notifications'),
    _MoreItem(Icons.support_agent_outlined, 'الدعم الفني',
        'تذاكر ومساعدة فريق مرصود', '/support'),
  ]),
];

class MoreScreen extends ConsumerStatefulWidget {
  const MoreScreen({super.key});
  @override
  ConsumerState<MoreScreen> createState() => _MoreState();
}

class _MoreState extends ConsumerState<MoreScreen> {
  String _q = '';

  @override
  Widget build(BuildContext context) {
    final session = ref.watch(authProvider).valueOrNull;
    final caps = ref.watch(capabilitiesProvider).valueOrNull;
    bool visible(_MoreItem i) {
      if (i.capKey == null) return true;
      if (caps == null) return false;
      return caps.can(i.capKey!);
    }

    bool matches(_MoreItem i) =>
        _q.isEmpty || i.title.contains(_q) || i.sub.contains(_q);

    Widget head(String t) => Padding(
          padding: const EdgeInsets.fromLTRB(2, 14, 2, 10),
          child: Text(t,
              style: const TextStyle(
                color: BrandColors.navy900,
                fontSize: 15,
                fontWeight: FontWeight.w800,
              )),
        );

    final anyVisible = _moreGroups.any((g) =>
        g.$2.any((i) => visible(i) && matches(i)));

    return _page([
      _title(
        'المزيد',
        '${session?.activeCompany?.name ?? 'شركتك'}'
            '${caps?.planNameAr != null ? ' · باقة ${caps!.planNameAr}' : ''}'
            ' — وحدات مرصود المتاحة لصلاحيتك وباقتك.',
      ),
      InstantSearchField(
        hint: 'ابحث في وحدات مرصود…',
        onSearch: (v) => setState(() => _q = v),
      ),
      if (!anyVisible)
        SectionCard(
          child: EmptyState(
            icon: Icons.search_off_outlined,
            message: 'لا نتائج لبحثك «$_q» في الوحدات المتاحة لك.',
            actionLabel: 'مسح البحث',
            actionIcon: Icons.close,
            onAction: () => setState(() => _q = ''),
          ),
        ),
      for (final group in _moreGroups)
        if (group.$2.any((i) => visible(i) && matches(i))) ...[
          head(group.$1),
          GridView.count(
            crossAxisCount: 2,
            crossAxisSpacing: 10,
            mainAxisSpacing: 10,
            childAspectRatio: 1.05,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            children: [
              for (final item in group.$2)
                if (visible(item) && matches(item))
                  _MoreTile(
                    item: item,
                    badge: item.badgeKey == null
                        ? 0
                        : (ref.watch(surfaceProvider.select(
                                (s) => s.badges[item.badgeKey!])) ??
                            caps?.badge(item.badgeKey!) ??
                            0),
                    onTap: () => context.go(item.route),
                  ),
            ],
          ),
        ],
      const SizedBox(height: 16),
      const DeveloperFooter(),
    ]);
  }
}

class _MoreTile extends StatelessWidget {
  final _MoreItem item;
  final int badge;
  final VoidCallback onTap;
  const _MoreTile(
      {required this.item, required this.badge, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(16),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(16),
        child: Container(
          padding: const EdgeInsets.all(13),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: BrandColors.slate200),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(
                    width: 40,
                    height: 40,
                    decoration: BoxDecoration(
                      color: BrandColors.emerald50,
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Icon(item.icon,
                        color: BrandColors.emerald700, size: 21),
                  ),
                  const Spacer(),
                  if (badge > 0)
                    Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 8, vertical: 2),
                      decoration: BoxDecoration(
                        color: BrandColors.red500,
                        borderRadius: BorderRadius.circular(999),
                      ),
                      child: Text('$badge',
                          style: const TextStyle(
                            color: Colors.white,
                            fontSize: 11,
                            fontWeight: FontWeight.w800,
                          )),
                    ),
                  if (item.webOnly)
                    Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 8, vertical: 2),
                      decoration: BoxDecoration(
                        color: BrandColors.slate100,
                        borderRadius: BorderRadius.circular(999),
                      ),
                      child: const Text('على الويب',
                          style: TextStyle(
                            color: BrandColors.slate500,
                            fontSize: 10.5,
                            fontWeight: FontWeight.w700,
                          )),
                    ),
                ],
              ),
              const SizedBox(height: 10),
              Text(item.title,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w800,
                    fontSize: 13.5,
                    height: 1.35,
                  )),
              const SizedBox(height: 3),
              Expanded(
                child: Text(item.sub,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      color: BrandColors.slate500,
                      fontSize: 11,
                      height: 1.4,
                    )),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
