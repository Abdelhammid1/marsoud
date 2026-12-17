// MARSOUD-MOBILE-FOUNDATION-CRM-01 — company surfaces foundation.
//
// CRM is visible and real in this batch: leads (existing) +
// customers (new /api/v1/customers). WhatsApp / contracts /
// invoices get honest guided screens (no fake data) that route
// to the closest live work today, until their API batches land.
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
import '../../data/mobile_extras_repository.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';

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
  var leads = -1;
  var customers = -1;
  try {
    final m = await ref.watch(mobileExtrasRepoProvider).leads();
    leads = (m['leads'] as List?)?.length ?? 0;
  } catch (_) {}
  try {
    final m = await ref.watch(crmRepoProvider).customers(limit: 1);
    customers = (m['total'] as num?)?.toInt() ?? 0;
  } catch (_) {}
  return {'leads': leads, 'customers': customers};
});

class CrmScreen extends ConsumerWidget {
  const CrmScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final counts = ref.watch(_crmCounts).value ?? const {};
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
      const DeveloperFooter(),
    ]);
  }
}

// ─── Customers ───────────────────────────────────────────────────
final _customersProvider = FutureProvider.autoDispose
    .family<Map<String, dynamic>, String>((ref, q) {
  return ref.watch(crmRepoProvider).customers(q: q);
});

class CustomersScreen extends ConsumerStatefulWidget {
  const CustomersScreen({super.key});
  @override
  ConsumerState<CustomersScreen> createState() => _CustomersState();
}

class _CustomersState extends ConsumerState<CustomersScreen> {
  String _q = '';
  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_customersProvider(_q));
    return _page([
      _title('العملاء', 'عملاء شركتك الفعليون وأرصدتهم الحالية.'),
      TextField(
        decoration: const InputDecoration(
          hintText: 'ابحث بالاسم أو الهاتف أو البريد',
          prefixIcon: Icon(Icons.search),
        ),
        onSubmitted: (v) => setState(() => _q = v.trim()),
        textInputAction: TextInputAction.search,
      ),
      const SizedBox(height: 14),
      async.when(
        loading: () => const Padding(
          padding: EdgeInsets.symmetric(vertical: 36),
          child: Center(child: CircularProgressIndicator()),
        ),
        error: (e, _) => SectionCard(
          icon: Icons.lock_outline,
          title: 'العملاء غير متاحين لحسابك الآن',
          subtitle: e is ApiException && e.status == 403
              ? 'صلاحيتك أو باقة شركتك لا تشمل عرض العملاء. اطلب تفعيلها من مدير الشركة.'
              : 'تعذّر تحميل العملاء. اسحب للأسفل للمحاولة مرة أخرى.',
          child: ModuleCard(
            icon: Icons.track_changes_outlined,
            title: 'العملاء المحتملون',
            subtitle: 'تابع الليدز والمتابعات المتاحة لك',
            onTap: () => context.go('/leads'),
          ),
        ),
        data: (m) {
          final rows = (m['customers'] as List?)
                  ?.cast<Map<String, dynamic>>() ??
              const [];
          if (rows.isEmpty) {
            return const SectionCard(
              icon: Icons.people_outline,
              title: 'لا يوجد عملاء بعد',
              subtitle:
                  'عند تحويل عميل محتمل إلى عميل أو إضافة عميل من الويب سيظهر هنا فورًا.',
              child: SizedBox.shrink(),
            );
          }
          return Column(
            children: [
              for (final c in rows) ...[
                ModuleCard(
                  icon: Icons.person_outline,
                  title: (c['name'] ?? '').toString(),
                  subtitle: [
                    if ((c['contact_person'] ?? '').toString().isNotEmpty)
                      c['contact_person'],
                    if ((c['phone'] ?? '').toString().isNotEmpty)
                      c['phone'],
                    'الرصيد: ${(c['balance'] as num?)?.toStringAsFixed(2) ?? '0.00'}',
                  ].join(' · '),
                  onTap: () =>
                      context.push('/customers/${c['id']}'),
                ),
                _gap(),
              ],
            ],
          );
        },
      ),
    ]);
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
        _title('العميل', 'تعذّر تحميل بيانات العميل.'),
        ModuleCard(
          icon: Icons.people_outline,
          title: 'رجوع إلى العملاء',
          subtitle: 'كل عملاء الشركة',
          onTap: () => context.go('/customers'),
        ),
      ]),
      data: (m) {
        final c = (m['customer'] as Map?)?.cast<String, dynamic>() ??
            const {};
        final phone = (c['phone'] ?? '').toString();
        final email = (c['email'] ?? '').toString();
        final waUser = (c['whatsapp_username'] ?? '').toString();
        Future<void> open(String url) async {
          final uri = Uri.tryParse(url);
          if (uri != null) {
            await launchUrl(uri, mode: LaunchMode.externalApplication);
          }
        }

        Widget row(String label, Object? value) => Padding(
              padding: const EdgeInsets.symmetric(vertical: 6),
              child: Row(
                children: [
                  SizedBox(
                    width: 110,
                    child: Text(label,
                        style: const TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 12.5,
                          fontWeight: FontWeight.w700,
                        )),
                  ),
                  Expanded(
                    child: Text(
                        (value ?? '').toString().isEmpty
                            ? '—'
                            : value.toString(),
                        style: const TextStyle(
                          color: BrandColors.navy900,
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                        )),
                  ),
                ],
              ),
            );
        return _page([
          _title((c['name'] ?? 'عميل').toString(),
              'بيانات العميل ورصيده الحالي في شركتك.'),
          SectionCard(
            icon: Icons.person_outline,
            title: 'بيانات التواصل',
            child: Column(
              children: [
                row('جهة الاتصال', c['contact_person']),
                row('الهاتف', phone),
                row('البريد', email),
                row('واتساب', waUser.isEmpty ? null : '@$waUser'),
                row('العنوان', c['address']),
                row('الرقم الضريبي', c['tax_number']),
                row('الرصيد الحالي',
                    (c['balance'] as num?)?.toStringAsFixed(2)),
              ],
            ),
          ),
          const SizedBox(height: 14),
          if (phone.isNotEmpty) ...[
            ModuleCard(
              icon: Icons.call_outlined,
              title: 'اتصال بالعميل',
              subtitle: phone,
              onTap: () => open('tel:$phone'),
            ),
            _gap(),
            ModuleCard(
              icon: Icons.chat_bubble_outline,
              title: 'واتساب العميل',
              subtitle: waUser.isNotEmpty
                  ? 'يفتح محادثة @${waUser}'
                  : 'يفتح محادثة رقم العميل',
              onTap: () => open(waUser.isNotEmpty
                  ? 'https://wa.me/$waUser'
                  : 'https://wa.me/${phone.replaceAll(RegExp(r'[^0-9]'), '')}'),
            ),
            _gap(),
          ],
          if (email.isNotEmpty)
            ModuleCard(
              icon: Icons.email_outlined,
              title: 'إرسال بريد',
              subtitle: email,
              onTap: () => open('mailto:$email'),
            ),
          _gap(),
          ModuleCard(
            icon: Icons.receipt_long_outlined,
            title: 'فواتير العميل',
            subtitle: 'حالة وحدة الفواتير على الموبايل',
            onTap: () => context.go('/invoices'),
          ),
        ]);
      },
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
  'whatsapp': _ModuleInfo(
    'واتساب الأعمال',
    'محادثات عملائك مربوطة بالليد والعميل، مع قوالب ورد ذكي باعتمادك.',
    Icons.chat_bubble_outline,
    'الوحدة تعمل على الويب الآن، وصندوق الموبايل في الدفعة التالية. إلى أن يصل، تابع عملاءك من هنا:',
    [
      ('العملاء المحتملون', 'متابعات وأنشطة الليدز', Icons.track_changes_outlined, '/leads'),
      ('العملاء', 'بيانات وأرصدة عملائك', Icons.people_outline, '/customers'),
      ('الإشعارات', 'تنبيهات مرصود الحالية', Icons.notifications_none, '/notifications'),
    ],
  ),
  'contracts': _ModuleInfo(
    'العقود وتشغيل المشاريع',
    'سبرنتات وقبول العميل ودفعات ومحاضر قبول، بحارس تأكيد قبل أي إجراء خارجي.',
    Icons.description_outlined,
    'العقود تعمل على الويب الآن، وشاشات الموبايل في دفعة العقود. مهام ومشاريع العقد متاحة لك هنا:',
    [
      ('المشاريع', 'مشاريع الشركة ومهامها', Icons.folder_outlined, '/projects'),
      ('مهامي', 'مهامك المفتوحة اليوم', Icons.check_circle_outline, '/tasks'),
      ('العملاء', 'عملاء العقود وأرصدتهم', Icons.people_outline, '/customers'),
    ],
  ),
  'invoices': _ModuleInfo(
    'الفواتير والتحصيل',
    'فواتير مرسلة لا تُرحّل محاسبيًا إلا عند أول دفعة، ثم يبقى الباقي في ذمم العملاء.',
    Icons.receipt_long_outlined,
    'الفواتير تعمل على الويب الآن، وشاشات الموبايل في دفعة صاحب الشركة. أرصدة العملاء متاحة هنا:',
    [
      ('العملاء', 'أرصدة العملاء الحالية', Icons.people_outline, '/customers'),
      ('حسابي', 'عهدك وطلباتك المالية', Icons.account_balance_wallet_outlined, '/home'),
      ('الدعم الفني', 'اطلب مساعدة فريق مرصود', Icons.support_agent_outlined, '/support'),
    ],
  ),
  'reports': _ModuleInfo('التقارير', 'تقارير مالية وتشغيلية وتدفق نقدي وموازنات.', Icons.bar_chart_outlined,
      'التقارير تعمل على الويب الآن، وملخصات الموبايل في دفعة الإدارة والموافقات.', [
    ('الرئيسية', 'مؤشرات يومك الحالية', Icons.home_outlined, '/dashboard'),
    ('العملاء', 'أرصدة العملاء', Icons.people_outline, '/customers'),
  ]),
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
      'حضورك وطلباتك متاحة الآن، وموافقات المدير في دفعة الإدارة.', [
    ('حسابي', 'حضور وطلبات وتقارير يومية', Icons.person_outline, '/home'),
    ('طلباتي', 'إجازة وإذن وسلفة', Icons.mail_outline, '/requests'),
    ('جدولي', 'مناوباتك القادمة', Icons.calendar_month_outlined, '/schedule'),
  ]),
  'agents': _ModuleInfo('وكلاء مرصود', 'فهيم أفندي المحاسب، عبدالغفور البرعي المحلل، وابن الشركة الدليل.', Icons.smart_toy_outlined,
      'الوكلاء الثلاثة يعملون على الويب الآن، ومحادثة الموبايل في دفعة الوكلاء.', [
    ('الدعم الفني', 'مساعدة فريق مرصود', Icons.support_agent_outlined, '/support'),
    ('الرئيسية', 'مؤشرات يومك', Icons.home_outlined, '/dashboard'),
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
      const DeveloperFooter(),
    ]);
  }
}

// ─── More: every Marsoud module, every card clickable ────────────
class MoreScreen extends ConsumerWidget {
  const MoreScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final session = ref.watch(authProvider).value;
    final caps = ref.watch(capabilitiesProvider).value;
    Widget card(IconData icon, String title, String sub, String route,
            {String? badge}) =>
        Padding(
          padding: const EdgeInsets.only(bottom: 10),
          child: ModuleCard(
            icon: icon,
            title: title,
            subtitle: sub,
            badge: badge,
            onTap: () => context.go(route),
          ),
        );
    Widget head(String t) => Padding(
          padding: const EdgeInsets.fromLTRB(2, 14, 2, 10),
          child: Text(t,
              style: const TextStyle(
                color: BrandColors.navy900,
                fontSize: 15,
                fontWeight: FontWeight.w800,
              )),
        );
    return _page([
      _title(
        'المزيد',
        '${session?.activeCompany?.name ?? 'شركتك'}'
            '${caps?.planNameAr != null ? ' · باقة ${caps!.planNameAr}' : ''}'
            ' — كل وحدات مرصود، وتظهر حسب صلاحيتك وباقتك.',
      ),
      head('إدارة علاقات العملاء CRM'),
      card(Icons.track_changes_outlined, 'العملاء المحتملون',
          'مراحل ومتابعات وأنشطة', '/leads'),
      if (caps?.can('customers') ?? true)
        card(Icons.people_outline, 'العملاء', 'بيانات التواصل والأرصدة',
            '/customers'),
      card(Icons.chat_bubble_outline, 'واتساب الأعمال',
          'محادثات وقوالب ورد ذكي', '/whatsapp'),
      card(Icons.calendar_month_outlined, 'اجتماعاتي', 'مواعيد ومتابعات',
          '/meetings'),
      head('إدارة العمل'),
      card(Icons.check_circle_outline, 'مهامي', 'مهامك المفتوحة والمنجزة',
          '/tasks'),
      card(Icons.folder_outlined, 'المشاريع', 'مشاريع الشركة ومهامها',
          '/projects'),
      card(Icons.description_outlined, 'العقود وتشغيل المشاريع',
          'سبرنتات وقبول ودفعات', '/contracts'),
      card(Icons.archive_outlined, 'أرشيفي', 'مهامك المؤرشفة', '/archive'),
      head('المالية'),
      card(Icons.receipt_long_outlined, 'الفواتير والتحصيل',
          'فواتير ودفعات وذمم عملاء', '/invoices'),
      card(Icons.bar_chart_outlined, 'التقارير',
          'مالية وتدفق نقدي وموازنات', '/module/reports'),
      card(Icons.account_balance_outlined, 'الخزينة والمحاسبة',
          'قيود وإقفال فترة', '/module/treasury'),
      card(Icons.inventory_2_outlined, 'المخزون والمشتريات',
          'منتجات وموردون وأوامر شراء', '/module/inventory'),
      head('الشركة والموظفون'),
      card(Icons.badge_outlined, 'الموارد البشرية',
          'حضور وإجازات ورواتب وموافقات', '/module/hr'),
      card(Icons.person_outline, 'حسابي',
          'حضور وطلبات وعهد وملفات', '/home'),
      card(Icons.language_outlined, 'بوابة العميل',
          'مشاريع وعقود وفواتير العميل', '/module/portal'),
      head('الذكاء والإعدادات'),
      card(Icons.smart_toy_outlined, 'وكلاء مرصود',
          'فهيم أفندي · عبدالغفور البرعي · ابن الشركة', '/module/agents'),
      card(Icons.settings_outlined, 'الإعدادات والصلاحيات',
          'شركة ومستخدمون وباقة وربط وكلاء', '/module/settings'),
      card(Icons.notifications_none, 'الإشعارات', 'تنبيهات مرصود',
          '/notifications'),
      card(Icons.support_agent_outlined, 'الدعم الفني',
          'تذاكر ومساعدة فريق مرصود', '/support'),
      const DeveloperFooter(),
    ]);
  }
}
