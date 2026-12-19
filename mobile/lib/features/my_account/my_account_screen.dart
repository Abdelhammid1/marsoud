// MARSOUD-MOBILE-FLUTTER — /home. Pixel-matches portal_emp/account.html.
//
// MARSOUD-PROFILE-UX-01 (2026-12-19) — reorganised per the approved
// preview (ux-preview-2026-12-19/04-profile-before-after.png):
//   1. «حسابي» + visible company switcher pill
//   2. Account header card (name, title • company, contract • tenure)
//   3. Quick actions: حضور / إجازة / سلفة / قسيمة راتب
//   4. Four equal tabs: بياناتي / الحضور / طلباتي / راتبي (no clipping)
//   5. Grouped data (التواصل / الشغل والراتب), raw codes behind
//      «تفاصيل إضافية», salary readable with currency
//   6. طلباتي = leave balance + advances; راتبي = payslips;
//      then password / privacy / biometric under «الأمان والحساب»
// Tabs scroll to their section anchor.
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import 'package:url_launcher/url_launcher.dart';

import '../../app/theme.dart';
import '../../app/env.dart';
import '../../data/api_client.dart';
import '../../data/biometric_service.dart';
import '../../data/auth_state.dart';
import '../../data/my_account_repository.dart';
import '../../data/pdf_share.dart';
import '../../utils/format.dart';
import '../../widgets/gradient_button.dart';

final _accountProvider = FutureProvider.autoDispose<Map<String, dynamic>>(
    (ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.myDay);
  return ref.watch(myAccountRepoProvider).account();
});

class MyAccountScreen extends ConsumerStatefulWidget {
  const MyAccountScreen({super.key});

  @override
  ConsumerState<MyAccountScreen> createState() => _MyAccountScreenState();
}

class _MyAccountScreenState extends ConsumerState<MyAccountScreen> {
  // Anchor keys for the tab strip.
  final _kMydata = GlobalKey();
  final _kAttendance = GlobalKey();
  final _kRequests = GlobalKey();
  final _kPayslips = GlobalKey();
  int _tab = 0;

  void _goTab(int i, GlobalKey key) {
    setState(() => _tab = i);
    _scrollTo(key);
  }

  void _scrollTo(GlobalKey key) {
    final ctx = key.currentContext;
    if (ctx == null) return;
    Scrollable.ensureVisible(
      ctx,
      duration: const Duration(milliseconds: 320),
      curve: Curves.easeInOut,
      alignment: 0.05,
    );
  }

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_accountProvider);
    return async.when(
      loading: () =>
          const Center(child: CircularProgressIndicator()),
      error: (e, _) => _ErrorView(
        message: e is ApiException ? _friendly(e) : arabicErrorMessage(e),
        onRetry: () => ref.invalidate(_accountProvider),
      ),
      data: (data) {
        final emp = data['employee'] as Map<String, dynamic>;
        final tenure = data['tenure_label'] as String? ?? '—';
        final leave = data['leave'] as Map<String, dynamic>? ?? {};
        final types = (leave['types'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final balances = (leave['balances'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final leaveRequests = (leave['requests'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final advance = data['advance'] as Map<String, dynamic>?;
        final activeAdv = advance?['active'] as Map<String, dynamic>?;
        final advReqs = (advance?['requests'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final slips = (data['payslips'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final todayCi = data['today_checkin'] as Map<String, dynamic>?;
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async => ref.invalidate(_accountProvider),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
            children: [
              const _AccountTitleRow(),
              const SizedBox(height: 12),
              _IdentityRow(emp: emp, tenure: tenure),
              const SizedBox(height: 12),
              _QuickActions(
                onPayslip: () => _goTab(3, _kPayslips),
              ),
              const SizedBox(height: 12),
              _TabsCard(
                selected: _tab,
                onTab: (i) => _goTab(
                  i,
                  [_kMydata, _kAttendance, _kRequests, _kPayslips][i],
                ),
              ),
              const SizedBox(height: 16),
              _SectionCard(
                key: _kMydata,
                icon: Icons.assignment_outlined,
                title: 'بياناتي',
                subtitle:
                    'تعديل الاسم/الجوال/الإيميل من إدارة الموارد البشرية',
                child: _MyDataGrid(emp: emp, tenure: tenure),
              ),
              const SizedBox(height: 12),
              _SectionCard(
                key: _kAttendance,
                icon: Icons.schedule_outlined,
                title: 'الحضور والانصراف',
                child: _AttendanceInlineCard(todayCi: todayCi),
              ),
              const SizedBox(height: 12),
              _SectionCard(
                key: _kRequests,
                icon: Icons.beach_access_outlined,
                title: 'طلباتي — رصيد الإجازات',
                trailingText:
                    'السنة الحالية: ${types.length} نوع متاح',
                child: _LeaveBody(
                  types: types,
                  balances: balances,
                  requests: leaveRequests,
                ),
              ),
              const SizedBox(height: 12),
              _SectionCard(
                icon: Icons.payments_outlined,
                title: 'طلباتي — السلف',
                child: _AdvancesBody(
                  advance: activeAdv,
                  requests: advReqs,
                ),
              ),
              const SizedBox(height: 12),
              _SectionCard(
                key: _kPayslips,
                icon: Icons.account_balance_wallet_outlined,
                title: 'راتبي — قسائم الرواتب',
                child: _PayslipsTable(slips: slips),
              ),
              const SizedBox(height: 12),
              _SectionCard(
                icon: Icons.lock_outline,
                title: 'الأمان والحساب — تغيير كلمة السر',
                subtitle:
                    'أدخل كلمة السر القديمة أولاً، ثم الجديدة مرتين للتأكيد. كلمة السر لازم تكون 6 أحرف على الأقل.',
                child: const _PasswordForm(),
              ),
              const SizedBox(height: 12),
              // MARSOUD-ACCOUNT-DELETION-01 (2026-09-11) — Privacy
              // policy + delete-my-account links. Required for App
              // Store / Play Store compliance (Apple guideline 5.1.1
              // (v) + Google Play User Data policy). Both open the
              // matching web pages in the OS browser; deletion
              // happens on the same backend the app authenticates
              // against so the account really goes away.
              _SectionCard(
                icon: Icons.lock_outline,
                title: 'الخصوصية والحساب',
                subtitle:
                    'روابط إلزامية للامتثال لسياسات المتاجر — سياسة الخصوصية + حذف الحساب نهائياً.',
                child: const _PrivacyAndDeleteLinks(),
              ),
              const SizedBox(height: 12),
              // MARSOUD-MOBILE-BIOMETRIC-01 (2026-09-17) — Face ID /
              // Fingerprint gate. Section is entirely hidden on
              // devices with no biometric hardware AND no device
              // credential, so we don't offer a setting the user
              // can't actually turn on.
              const _BiometricSection(),
                          ],
          ),
        );
      },
    );
  }

  String _friendly(ApiException e) {
    if (e.message == 'no_employee_record') {
      return 'حسابك ليس مرتبطاً بسجل موارد بشرية في هذه الشركة — تواصل مع الإدارة.';
    }
    return e.userMessage;
  }
}

// ═════ Section card wrapper — matches `.card p-6 mb-4` ═════════════
class _SectionCard extends StatelessWidget {
  final IconData? icon;
  final String title;
  final String? subtitle;
  final String? trailingText;
  final Widget child;
  const _SectionCard({
    super.key,
    this.icon,
    required this.title,
    this.subtitle,
    this.trailingText,
    required this.child,
  });
  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: BrandColors.slate200),
      ),
      padding: const EdgeInsets.fromLTRB(18, 18, 18, 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (icon != null) ...[
                Icon(icon!, size: 18, color: BrandColors.emerald700),
                const SizedBox(width: 8),
              ],
              Expanded(
                child: Text(
                  title,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w800,
                    fontSize: 15,
                  ),
                ),
              ),
              if (trailingText != null)
                Text(
                  trailingText!,
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 11,
                  ),
                ),
            ],
          ),
          if (subtitle != null) ...[
            const SizedBox(height: 4),
            Text(
              subtitle!,
              style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 12,
                height: 1.5,
              ),
            ),
          ],
          const SizedBox(height: 14),
          child,
        ],
      ),
    );
  }
}

// ═════ «حسابي» + company switcher pill (MARSOUD-PROFILE-UX-01) ════
class _AccountTitleRow extends ConsumerWidget {
  const _AccountTitleRow();
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final session = ref.watch(authProvider).valueOrNull;
    final company = session?.activeCompany;
    return Row(
      children: [
        const Text(
          'حسابي',
          style: TextStyle(
            color: BrandColors.navy900,
            fontSize: 20,
            fontWeight: FontWeight.w800,
          ),
        ),
        const Spacer(),
        if (company != null)
          Material(
            color: BrandColors.slate50,
            borderRadius: BorderRadius.circular(999),
            child: InkWell(
              borderRadius: BorderRadius.circular(999),
              onTap: session!.companies.length > 1
                  ? () => _pickCompanyHere(context, ref, session)
                  : null,
              child: Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(color: BrandColors.slate200),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      company.name,
                      style: const TextStyle(
                        color: BrandColors.slate700,
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    if (session.companies.length > 1) ...[
                      const SizedBox(width: 6),
                      const Icon(Icons.swap_horiz,
                          size: 16, color: BrandColors.emerald700),
                    ],
                  ],
                ),
              ),
            ),
          ),
      ],
    );
  }
}

Future<void> _pickCompanyHere(
    BuildContext context, WidgetRef ref, AuthSession session) async {
  await showModalBottomSheet<void>(
    context: context,
    backgroundColor: Colors.white,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => Consumer(
      builder: (ctx, ref, _) {
        final live = ref.watch(authProvider).valueOrNull ?? session;
        return SafeArea(
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Padding(
                  padding: EdgeInsets.fromLTRB(20, 12, 20, 4),
                  child: Row(
                    children: [
                      Icon(Icons.business, color: BrandColors.navy900),
                      SizedBox(width: 10),
                      Text('اختر الشركة',
                          style: TextStyle(
                            color: BrandColors.navy900,
                            fontWeight: FontWeight.w800,
                            fontSize: 16,
                          )),
                    ],
                  ),
                ),
                const Padding(
                  padding: EdgeInsets.fromLTRB(20, 0, 20, 8),
                  child: Text(
                    'النجمة تعني شركتك الافتراضية: تفتح عليها عند '
                    'الدخول، ولو بدّلت لشركة تانية وقفلت هترجع '
                    'لآخر شركة كنت فيها.',
                    style: TextStyle(
                      color: BrandColors.slate500,
                      fontSize: 12,
                      height: 1.5,
                    ),
                  ),
                ),
                const Divider(height: 1),
                for (final c in live.companies)
                  ListTile(
                    leading: Icon(
                      c.id == live.activeCompanyId
                          ? Icons.check_circle
                          : Icons.circle_outlined,
                      color: c.id == live.activeCompanyId
                          ? BrandColors.emerald600
                          : BrandColors.slate400,
                    ),
                    title: Text(c.name,
                        style: const TextStyle(
                          color: BrandColors.navy900,
                          fontWeight: FontWeight.w700,
                        )),
                    subtitle: Text(
                        c.id == live.defaultCompanyId
                            ? '${c.roleLabelAr ?? ''} • شركتك الافتراضية'
                            : (c.roleLabelAr ?? ''),
                        style: const TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 11,
                        )),
                    trailing: IconButton(
                      icon: Icon(
                        c.id == live.defaultCompanyId
                            ? Icons.star
                            : Icons.star_border,
                        color: c.id == live.defaultCompanyId
                            ? const Color(0xFFF59E0B)
                            : BrandColors.slate400,
                      ),
                      tooltip: c.id == live.defaultCompanyId
                          ? 'هي شركتك الافتراضية — اضغط للإلغاء'
                          : 'اجعلها شركتي الافتراضية',
                      onPressed: () async {
                        final isDefault = c.id == live.defaultCompanyId;
                        final ok = await ref
                            .read(authProvider.notifier)
                            .setDefaultCompany(isDefault ? null : c.id);
                        if (!ctx.mounted) return;
                        ScaffoldMessenger.of(ctx).showSnackBar(
                          SnackBar(
                            content: Text(ok
                                ? (isDefault
                                    ? 'تم إلغاء الشركة الافتراضية'
                                    : '«${c.name}» بقت شركتك الافتراضية، تفتح عليها عند الدخول')
                                : 'تعذّر الحفظ الآن، جرّب تاني'),
                          ),
                        );
                      },
                    ),
                    onTap: () async {
                      Navigator.of(ctx).pop();
                      if (c.id == live.activeCompanyId) return;
                      await ref
                          .read(authProvider.notifier)
                          .switchCompany(c.id);
                      ref.invalidate(_accountProvider);
                    },
                  ),
              ],
            ),
          ),
        );
      },
    ),
  );
}

// ═════ Account header card (MARSOUD-PROFILE-UX-01) ═════════════════
class _IdentityRow extends ConsumerWidget {
  final Map<String, dynamic> emp;
  final String tenure;
  const _IdentityRow({required this.emp, required this.tenure});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final name = (emp['name'] as String?) ?? '—';
    final initial = name.isNotEmpty ? name.characters.first : '?';
    final jobTitle = emp['job_title'] as String? ?? '—';
    final company =
        ref.watch(authProvider).valueOrNull?.activeCompany?.name;
    final contract = enumLabelAr(emp['contract_type'], '');
    final line2 = [
      if (contract.isNotEmpty) contract,
      if (tenure != '—') 'منذ $tenure',
    ].join(' • ');
    return Container(
      decoration: BoxDecoration(
        color: BrandColors.emerald50,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: BrandColors.emerald100),
      ),
      padding: const EdgeInsets.symmetric(vertical: 18, horizontal: 18),
      child: Row(
        children: [
          Container(
            width: 64,
            height: 64,
            decoration: BoxDecoration(
              color: BrandColors.emerald600,
              borderRadius: BorderRadius.circular(32),
            ),
            alignment: Alignment.center,
            child: Text(
              initial,
              style: const TextStyle(
                color: Colors.white,
                fontSize: 28,
                fontWeight: FontWeight.w800,
              ),
            ),
          ),
          const SizedBox(width: 14),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  name,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontSize: 17,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(height: 3),
                Text(
                  company == null ? jobTitle : '$jobTitle • $company',
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 12.5,
                  ),
                ),
                if (line2.isNotEmpty) ...[
                  const SizedBox(height: 3),
                  Text(
                    line2,
                    style: const TextStyle(
                      color: BrandColors.emerald700,
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

// ═════ Quick actions (MARSOUD-PROFILE-UX-01) ═══════════════════════
class _QuickActions extends StatelessWidget {
  final VoidCallback onPayslip;
  const _QuickActions({required this.onPayslip});
  @override
  Widget build(BuildContext context) {
    final actions = <(IconData, String, VoidCallback)>[
      (Icons.fact_check_outlined, 'حضور', () => context.go('/attendance')),
      (Icons.beach_access_outlined, 'إجازة', () => context.go('/requests')),
      (Icons.add_circle_outline, 'سلفة', () => context.go('/requests')),
      (Icons.receipt_long_outlined, 'قسيمة راتب', onPayslip),
    ];
    return Row(
      children: [
        for (var i = 0; i < actions.length; i++) ...[
          if (i > 0) const SizedBox(width: 10),
          Expanded(
            child: Material(
              color: Colors.white,
              borderRadius: BorderRadius.circular(14),
              child: InkWell(
                borderRadius: BorderRadius.circular(14),
                onTap: actions[i].$3,
                child: Container(
                  padding: const EdgeInsets.symmetric(vertical: 14),
                  decoration: BoxDecoration(
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(color: BrandColors.slate200),
                  ),
                  child: Column(
                    children: [
                      Icon(actions[i].$1,
                          size: 24, color: BrandColors.emerald700),
                      const SizedBox(height: 7),
                      Text(
                        actions[i].$2,
                        maxLines: 1,
                        style: const TextStyle(
                          color: BrandColors.navy900,
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }
}

// ═════ Four equal tabs — no clipping (MARSOUD-PROFILE-UX-01) ═══════
class _TabsCard extends StatelessWidget {
  final int selected;
  final ValueChanged<int> onTab;
  const _TabsCard({required this.selected, required this.onTab});
  @override
  Widget build(BuildContext context) {
    const labels = ['بياناتي', 'الحضور', 'طلباتي', 'راتبي'];
    return Row(
      children: [
        for (var i = 0; i < labels.length; i++) ...[
          if (i > 0) const SizedBox(width: 8),
          Expanded(
            child: Material(
              color: i == selected
                  ? BrandColors.emerald100
                  : BrandColors.slate50,
              borderRadius: BorderRadius.circular(12),
              child: InkWell(
                borderRadius: BorderRadius.circular(12),
                onTap: () => onTab(i),
                child: Container(
                  padding: const EdgeInsets.symmetric(vertical: 12),
                  alignment: Alignment.center,
                  child: Text(
                    labels[i],
                    maxLines: 1,
                    style: TextStyle(
                      color: i == selected
                          ? BrandColors.emerald700
                          : BrandColors.slate700,
                      fontWeight: FontWeight.w800,
                      fontSize: 13,
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }
}

// ═════ بياناتي grouped rows (MARSOUD-PROFILE-UX-01) ════════════════
class _MyDataGrid extends StatelessWidget {
  final Map<String, dynamic> emp;
  final String tenure;
  const _MyDataGrid({required this.emp, required this.tenure});
  @override
  Widget build(BuildContext context) {
    final cur = emp['currency'];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const _GroupTitle('التواصل'),
        _InfoRow('الجوال', textOr(emp['phone'], '—'), ltr: true),
        const Divider(height: 1, color: BrandColors.slate100),
        _InfoRow('البريد', textOr(emp['email'], '—'),
            ltr: true, oneLine: true),
        const SizedBox(height: 16),
        const _GroupTitle('الشغل والراتب'),
        _InfoRow('تاريخ التعيين', dateAr(emp['start_date'])),
        const Divider(height: 1, color: BrandColors.slate100),
        _InfoRow('الراتب الأساسي', moneyAr(emp['basic_salary'], cur),
            highlight: true),
        const Divider(height: 1, color: BrandColors.slate100),
        _InfoRow('البدلات', moneyAr(emp['allowances'], cur)),
        const SizedBox(height: 6),
        Theme(
          data: Theme.of(context)
              .copyWith(dividerColor: Colors.transparent),
          child: ExpansionTile(
            tilePadding: EdgeInsets.zero,
            childrenPadding: EdgeInsets.zero,
            title: const Text(
              'تفاصيل إضافية',
              style: TextStyle(
                color: BrandColors.slate500,
                fontSize: 13,
                fontWeight: FontWeight.w700,
              ),
            ),
            children: [
              _InfoRow('الاسم الكامل', textOr(emp['name'], '—')),
              const Divider(height: 1, color: BrandColors.slate100),
              _InfoRow('المسمى الوظيفي', textOr(emp['job_title'], '—')),
              const Divider(height: 1, color: BrandColors.slate100),
              _InfoRow('نوع العقد', enumLabelAr(emp['contract_type'], '—')),
              const Divider(height: 1, color: BrandColors.slate100),
              _InfoRow('مدة الخدمة', tenure),
              const Divider(height: 1, color: BrandColors.slate100),
              _InfoRow('الرقم الوظيفي',
                  textOr(emp['employee_number'], '—'),
                  ltr: true),
            ],
          ),
        ),
      ],
    );
  }
}

class _GroupTitle extends StatelessWidget {
  final String title;
  const _GroupTitle(this.title);
  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Text(
        title,
        style: const TextStyle(
          color: BrandColors.emerald700,
          fontSize: 13,
          fontWeight: FontWeight.w800,
        ),
      ),
    );
  }
}

class _InfoRow extends StatelessWidget {
  final String k;
  final String v;
  final bool ltr;
  final bool oneLine;
  final bool highlight;
  const _InfoRow(this.k, this.v,
      {this.ltr = false, this.oneLine = false, this.highlight = false});
  @override
  Widget build(BuildContext context) {
    final value = Text(
      v,
      maxLines: oneLine ? 1 : null,
      softWrap: !oneLine,
      style: TextStyle(
        color: highlight ? BrandColors.emerald700 : BrandColors.navy900,
        fontSize: 14,
        fontWeight: FontWeight.w700,
        fontFamily: 'Rubik',
      ),
    );
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Row(
        children: [
          Text(
            k,
            style: const TextStyle(
              color: BrandColors.slate500,
              fontSize: 13,
            ),
          ),
          const SizedBox(width: 16),
          Expanded(
            child: Align(
              alignment: AlignmentDirectional.centerEnd,
              child: Directionality(
                textDirection:
                    ltr ? TextDirection.ltr : TextDirection.rtl,
                child: oneLine
                    ? FittedBox(fit: BoxFit.scaleDown, child: value)
                    : value,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ═════ رصيد الإجازات ═══════════════════════════════════════════════
class _LeaveBody extends StatelessWidget {
  final List<Map<String, dynamic>> types;
  final List<Map<String, dynamic>> balances;
  final List<Map<String, dynamic>> requests;
  const _LeaveBody({
    required this.types,
    required this.balances,
    required this.requests,
  });
  @override
  Widget build(BuildContext context) {
    if (types.isEmpty) {
      return const Text(
        'لا توجد أنواع إجازة معرّفة.',
        style: TextStyle(color: BrandColors.slate400, fontSize: 13),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Grid of leave-type mini-cards — mirrors `grid-cols-2 sm:grid-cols-3`.
        LayoutBuilder(builder: (context, c) {
          final cols = c.maxWidth >= 480 ? 3 : 2;
          final gap = 10.0;
          final w = (c.maxWidth - gap * (cols - 1)) / cols;
          return Wrap(
            spacing: gap,
            runSpacing: gap,
            children: [
              for (final t in types)
                SizedBox(
                  width: w,
                  child: _LeaveMiniCard(
                    name: t['name']?.toString() ?? '—',
                    remaining: _remainingFor(t['id']),
                  ),
                ),
            ],
          );
        }),
        if (requests.isNotEmpty) ...[
          const SizedBox(height: 16),
          const Divider(color: BrandColors.slate100),
          const SizedBox(height: 10),
          const Text(
            'طلباتي السابقة',
            style: TextStyle(
              color: BrandColors.navy900,
              fontWeight: FontWeight.w800,
              fontSize: 13,
            ),
          ),
          const SizedBox(height: 8),
          _RequestsMiniTable(requests: requests),
        ],
      ],
    );
  }

  double _remainingFor(dynamic typeId) {
    for (final b in balances) {
      if (b['leave_type_id'] == typeId) {
        return (b['remaining'] as num?)?.toDouble() ?? 0;
      }
    }
    return 0;
  }
}

class _LeaveMiniCard extends StatelessWidget {
  final String name;
  final double remaining;
  const _LeaveMiniCard({required this.name, required this.remaining});
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            name,
            style: const TextStyle(
              color: BrandColors.slate500,
              fontSize: 11,
            ),
            overflow: TextOverflow.ellipsis,
          ),
          const SizedBox(height: 6),
          Text.rich(
            TextSpan(children: [
              TextSpan(
                text: remaining.toStringAsFixed(1),
                style: const TextStyle(
                  color: BrandColors.navy900,
                  fontSize: 18,
                  fontWeight: FontWeight.w800,
                  fontFamily: 'Rubik',
                ),
              ),
              const TextSpan(
                text: ' يوم',
                style: TextStyle(
                  color: BrandColors.slate500,
                  fontSize: 11,
                ),
              ),
            ]),
          ),
        ],
      ),
    );
  }
}

class _RequestsMiniTable extends StatelessWidget {
  final List<Map<String, dynamic>> requests;
  const _RequestsMiniTable({required this.requests});
  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        for (final r in requests.take(6))
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Row(
              children: [
                Expanded(
                  flex: 3,
                  child: Text(
                    (r['leave_type_name'] ?? '—').toString(),
                    style: const TextStyle(
                        fontSize: 12,
                        color: BrandColors.navy900,
                        fontWeight: FontWeight.w600),
                  ),
                ),
                Expanded(
                  flex: 3,
                  child: Directionality(
                    textDirection: TextDirection.ltr,
                    child: Text(
                      '${dateAr(r['start_date'])} → ${dateAr(r['end_date'])}',
                      style: const TextStyle(
                        fontSize: 11,
                        color: BrandColors.slate500,
                        fontFamily: 'Rubik',
                      ),
                    ),
                  ),
                ),
                _StatusBadge(status: r['status']),
              ],
            ),
          ),
      ],
    );
  }
}

class _StatusBadge extends StatelessWidget {
  final dynamic status;
  const _StatusBadge({required this.status});
  @override
  Widget build(BuildContext context) {
    final val = status is Map ? status['value'] : status?.toString();
    // Match badge classes in base.html:120-127.
    late Color bg, fg;
    late String label;
    switch (val) {
      case 'PENDING':
        bg = BrandColors.blue100;
        fg = BrandColors.blue700;
        label = 'قيد المراجعة';
        break;
      case 'APPROVED':
        bg = BrandColors.emerald100;
        fg = BrandColors.emerald700;
        label = 'معتمدة';
        break;
      case 'REJECTED':
        bg = BrandColors.slate100;
        fg = BrandColors.slate500;
        label = 'مرفوضة';
        break;
      default:
        bg = BrandColors.slate100;
        fg = BrandColors.slate700;
        label = enumLabelAr(val, '—');
    }
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        label,
        style: TextStyle(
          color: fg,
          fontWeight: FontWeight.w700,
          fontSize: 10,
        ),
      ),
    );
  }
}

// ═════ الحضور والانصراف (inline summary card, matches web) ═════════
class _AttendanceInlineCard extends StatelessWidget {
  final Map<String, dynamic>? todayCi;
  const _AttendanceInlineCard({required this.todayCi});
  @override
  Widget build(BuildContext context) {
    final inT = _time(todayCi?['check_in_time']);
    final outT = _time(todayCi?['check_out_time']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
                child: _InOutTile(label: 'حضور اليوم', value: inT)),
            const SizedBox(width: 10),
            Expanded(
                child: _InOutTile(label: 'انصراف اليوم', value: outT)),
          ],
        ),
        const SizedBox(height: 12),
        GradientButton(
          label: 'الذهاب لصفحة الحضور',
          icon: Icons.fingerprint,
          onPressed: () => context.go('/attendance'),
        ),
      ],
    );
  }

  static String _time(dynamic iso) {
    if (iso is! String || iso.length < 16) return '—';
    return iso.substring(11, 16);
  }
}

class _InOutTile extends StatelessWidget {
  final String label;
  final String value;
  const _InOutTile({required this.label, required this.value});
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label,
              style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 11,
              )),
          const SizedBox(height: 4),
          Directionality(
            textDirection: TextDirection.ltr,
            child: Text(
              value,
              style: const TextStyle(
                color: BrandColors.navy900,
                fontFamily: 'Rubik',
                fontSize: 18,
                fontWeight: FontWeight.w800,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ═════ السلف — 4-metric grid or empty state ════════════════════════
class _AdvancesBody extends StatelessWidget {
  final Map<String, dynamic>? advance;
  final List<Map<String, dynamic>> requests;
  const _AdvancesBody({required this.advance, required this.requests});
  @override
  Widget build(BuildContext context) {
    if (advance == null) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: BrandColors.amber50.withValues(alpha: 0.5),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: const Color(0xFFFDE68A)),
            ),
            child: const Row(
              children: [
                Text('', style: TextStyle(fontSize: 18)),
                SizedBox(width: 10),
                // MARSOUD-MOBILE-SHIP-READY-01 (M2) — was
                // "قريباً" but /requests already has a live
                // advance-request form. Point users there so the
                // two screens agree.
                Expanded(
                  child: Text(
                    'لا توجد سلفة نشطة. يمكنك تقديم طلب سلفة من شاشة "الطلبات" في القائمة.',
                    style: TextStyle(
                      color: BrandColors.amber700,
                      fontSize: 12,
                      height: 1.6,
                    ),
                  ),
                ),
              ],
            ),
          ),
          if (requests.isNotEmpty) ...[
            const SizedBox(height: 14),
            _AdvanceRequestsTable(requests: requests),
          ],
        ],
      );
    }
    final amount = (advance!['amount'] as num?)?.toDouble() ?? 0;
    final remaining = (advance!['remaining'] as num?)?.toDouble() ?? 0;
    final paid = (advance!['paid_amount'] as num?)?.toDouble() ?? 0;
    final next = (advance!['next_installment'] as num?)?.toDouble() ?? 0;
    final months = advance!['months'] as int?;
    final disb = advance!['disbursed_on'] as String?;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        LayoutBuilder(builder: (context, c) {
          final cols = c.maxWidth >= 480 ? 4 : 2;
          final gap = 10.0;
          final w = (c.maxWidth - gap * (cols - 1)) / cols;
          return Wrap(
            spacing: gap,
            runSpacing: gap,
            children: [
              SizedBox(
                  width: w,
                  child: _MetricBox(
                    label: 'الرصيد المتبقي',
                    value: moneyAr(remaining, advance!['currency'], alwaysDecimals: true),
                    tone: _MetricTone.warn,
                  )),
              SizedBox(
                  width: w,
                  child: _MetricBox(
                    label: 'القسط الشهر القادم',
                    value: moneyAr(next, advance!['currency'], alwaysDecimals: true),
                  )),
              SizedBox(
                  width: w,
                  child: _MetricBox(
                    label: 'إجمالي السلفة',
                    value: moneyAr(amount, advance!['currency'], alwaysDecimals: true),
                  )),
              SizedBox(
                  width: w,
                  child: _MetricBox(
                    label: 'المسدد حتى الآن',
                    value: moneyAr(paid, advance!['currency'], alwaysDecimals: true),
                  )),
            ],
          );
        }),
        const SizedBox(height: 10),
        Text(
          'صُرفت ${relativeDateAr(disb)} — مقسّطة على '
          '${months ?? '?'} ${months == 1 ? 'شهر' : 'شهور'}. لا يمكن '
          'طلب سلفة جديدة قبل سداد الحالية.',
          style: const TextStyle(
            color: BrandColors.slate500,
            fontSize: 11,
            height: 1.65,
          ),
        ),
      ],
    );
  }
}

enum _MetricTone { neutral, warn }

class _MetricBox extends StatelessWidget {
  final String label;
  final String value;
  final _MetricTone tone;
  const _MetricBox({
    required this.label,
    required this.value,
    this.tone = _MetricTone.neutral,
  });
  @override
  Widget build(BuildContext context) {
    final isWarn = tone == _MetricTone.warn;
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isWarn ? BrandColors.amber50 : BrandColors.slate50,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: isWarn ? const Color(0xFFFDE68A) : BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            label,
            style: TextStyle(
              color: isWarn ? BrandColors.amber700 : BrandColors.slate500,
              fontSize: 11,
            ),
            overflow: TextOverflow.ellipsis,
          ),
          const SizedBox(height: 5),
          // MARSOUD-MOBILE-TRIAL-20261219 — see custody tile.
          FittedBox(
            fit: BoxFit.scaleDown,
            alignment: AlignmentDirectional.centerStart,
            child: Text(
              value,
              maxLines: 1,
              softWrap: false,
              style: const TextStyle(
                color: BrandColors.navy900,
                fontSize: 17,
                fontWeight: FontWeight.w800,
                fontFamily: 'Rubik',
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _AdvanceRequestsTable extends StatelessWidget {
  final List<Map<String, dynamic>> requests;
  const _AdvanceRequestsTable({required this.requests});
  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text(
          'طلباتي السابقة',
          style: TextStyle(
            color: BrandColors.navy900,
            fontWeight: FontWeight.w800,
            fontSize: 13,
          ),
        ),
        const SizedBox(height: 8),
        for (final r in requests.take(6))
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Row(
              children: [
                Text(
                  moneyAr(r['amount'], r['currency'],
                      alwaysDecimals: true),
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w700,
                    fontFamily: 'Rubik',
                    fontSize: 13,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Text(
                    textOr(r['reason'], '—'),
                    style: const TextStyle(
                      color: BrandColors.slate500,
                      fontSize: 12,
                    ),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                _StatusBadge(status: r['status']),
              ],
            ),
          ),
      ],
    );
  }
}

// ═════ Payslips table ══════════════════════════════════════════════
class _PayslipsTable extends ConsumerWidget {
  final List<Map<String, dynamic>> slips;
  const _PayslipsTable({required this.slips});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (slips.isEmpty) {
      return const Text(
        'لا توجد قسائم بعد.',
        style: TextStyle(color: BrandColors.slate400, fontSize: 13),
      );
    }
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: DataTable(
        columnSpacing: 22,
        headingRowHeight: 36,
        dataRowMinHeight: 42,
        dataRowMaxHeight: 46,
        headingTextStyle: const TextStyle(
          color: BrandColors.slate700,
          fontWeight: FontWeight.w700,
          fontSize: 12,
        ),
        dataTextStyle: const TextStyle(
          color: BrandColors.navy900,
          fontSize: 12,
          fontFamily: 'Rubik',
        ),
        columns: [
          DataColumn(label: Text('الفترة')),
          DataColumn(label: Text('الأساسي'), numeric: true),
          DataColumn(label: Text('البدلات'), numeric: true),
          DataColumn(label: Text('الإضافات'), numeric: true),
          DataColumn(label: Text('الخصومات'), numeric: true),
          DataColumn(label: Text('الصافي'), numeric: true),
          // Item 18 — payslip PDF share.
          DataColumn(label: Text('PDF')),
        ],
        rows: [
          for (final s in slips.take(12))
            DataRow(cells: [
              DataCell(Text(
                  '${s['period_year']}-${(s['period_month'] as num?)?.toInt().toString().padLeft(2, '0') ?? '--'}')),
              DataCell(Text(numberAr(s['basic']))),
              DataCell(Text(numberAr(s['allowances']))),
              DataCell(Text(
                '+${numberAr(_add(s))}',
                style: const TextStyle(color: BrandColors.emerald700),
              )),
              DataCell(Text(
                '-${numberAr(_ded(s))}',
                style: const TextStyle(color: Color(0xFFBE123C)),
              )),
              DataCell(Text(
                numberAr(s['net']),
                style: const TextStyle(fontWeight: FontWeight.w800),
              )),
              DataCell(IconButton(
                tooltip: 'مشاركة قسيمة PDF',
                icon: const Icon(Icons.picture_as_pdf_outlined,
                    color: BrandColors.emerald700),
                onPressed: () async {
                  final ok = await confirmSharePdf(context,
                      title: 'مشاركة قسيمة الراتب',
                      summary:
                          'هنجهّز PDF قسيمة '
                          '${s['period_year']}/${s['period_month']} '
                          'ونفتح مشاركة الجهاز. لن يُرسل شيء '
                          'تلقائيًا — إنت تختار لمن تبعته.');
                  if (!ok || !context.mounted) return;
                  await sharePdfFromApi(
                    context,
                    ref.read(apiClientProvider),
                    path: '/api/v1/my/payslip/${s['id']}',
                    filename:
                        'payslip-${s['period_year']}-${s['period_month']}.pdf',
                    shareText: 'قسيمة راتب من مرصود',
                  );
                },
              )),
            ]),
        ],
      ),
    );
  }

  static double _add(Map<String, dynamic> s) =>
      ((s['bonus'] as num?)?.toDouble() ?? 0) +
      ((s['overtime'] as num?)?.toDouble() ?? 0);
  static double _ded(Map<String, dynamic> s) =>
      ((s['deductions'] as num?)?.toDouble() ?? 0) +
      ((s['absence_deduction'] as num?)?.toDouble() ?? 0) +
      ((s['late_deduction'] as num?)?.toDouble() ?? 0) +
      ((s['advance_deduction'] as num?)?.toDouble() ?? 0);
}

// ═════ Password form ═══════════════════════════════════════════════
class _PasswordForm extends ConsumerStatefulWidget {
  const _PasswordForm();
  @override
  ConsumerState<_PasswordForm> createState() => _PasswordFormState();
}

class _PasswordFormState extends ConsumerState<_PasswordForm> {
  final _old = TextEditingController();
  final _new = TextEditingController();
  final _confirm = TextEditingController();
  bool _submitting = false;

  @override
  void dispose() {
    _old.dispose();
    _new.dispose();
    _confirm.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_new.text != _confirm.text) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('كلمة السر الجديدة وتأكيدها غير متطابقين.'),
      ));
      return;
    }
    setState(() => _submitting = true);
    try {
      await ref.read(myAccountRepoProvider).changePassword(
            oldPassword: _old.text,
            newPassword: _new.text,
          );
      if (!mounted) return;
      _old.clear();
      _new.clear();
      _confirm.clear();
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('تم تغيير كلمة السر بنجاح.'),
      ));
    } on ApiException catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(e.userMessage),
      ));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        TextField(
          controller: _old,
          obscureText: true,
          decoration: const InputDecoration(labelText: 'كلمة السر القديمة'),
        ),
        const SizedBox(height: 10),
        TextField(
          controller: _new,
          obscureText: true,
          decoration: const InputDecoration(labelText: 'كلمة السر الجديدة'),
        ),
        const SizedBox(height: 10),
        TextField(
          controller: _confirm,
          obscureText: true,
          decoration:
              const InputDecoration(labelText: 'تأكيد كلمة السر الجديدة'),
        ),
        const SizedBox(height: 14),
        Align(
          alignment: Alignment.centerLeft,
          child: SizedBox(
            width: 220,
            child: GradientButton(
              label: 'تغيير كلمة السر',
              icon: Icons.save,
              loading: _submitting,
              onPressed: _submitting ? null : _submit,
            ),
          ),
        ),
      ],
    );
  }
}

class _ErrorView extends StatelessWidget {
  final String message;
  final VoidCallback onRetry;
  const _ErrorView({required this.message, required this.onRetry});
  @override
  Widget build(BuildContext context) {
    return Center(
      child: Container(
        margin: const EdgeInsets.all(24),
        padding: const EdgeInsets.all(24),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(16),
          border: Border.all(color: BrandColors.slate200),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.error_outline,
                color: BrandColors.red500, size: 44),
            const SizedBox(height: 12),
            Text(
              message,
              textAlign: TextAlign.center,
              style: const TextStyle(
                color: BrandColors.slate700,
                fontSize: 14,
              ),
            ),
            const SizedBox(height: 16),
            ElevatedButton(
              onPressed: onRetry,
              child: const Text('إعادة المحاولة'),
            ),
          ],
        ),
      ),
    );
  }
}


// MARSOUD-ACCOUNT-DELETION-01 (2026-09-11) — Privacy + delete-my-
// account links required by App Store guideline 5.1.1(v) and Google
// Play User Data policy. Each tile launches the corresponding web
// page in the OS browser via url_launcher; deletion actually happens
// on the same Flask backend so the account really goes away.
class _PrivacyAndDeleteLinks extends StatelessWidget {
  const _PrivacyAndDeleteLinks();

  Future<void> _open(BuildContext context, String path) async {
    final base = Env.webBaseUrl.replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('لا يوجد رابط ويب مضبوط للتطبيق — تواصل مع الدعم.'),
      ));
      return;
    }
    final uri = Uri.parse('$base$path');
    final ok = await launchUrl(uri, mode: LaunchMode.externalApplication);
    if (!ok && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text('تعذّر فتح الرابط: $uri'),
      ));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _LinkTile(
          icon: Icons.lock_outline,
          iconColor: BrandColors.emerald700,
          title: 'سياسة الخصوصية',
          subtitle: 'كيف نستخدم بياناتك ونحميها.',
          onTap: () => _open(context, '/privacy'),
        ),
        const SizedBox(height: 8),
        _LinkTile(
          icon: Icons.delete_outline,
          iconColor: Colors.red.shade600,
          title: 'حذف حسابي نهائياً',
          subtitle:
              'حذف الحساب + كل بياناتك المرتبطة به. الإجراء لا يمكن التراجع عنه.',
          onTap: () => _open(context, '/account/delete'),
        ),
      ],
    );
  }
}


class _LinkTile extends StatelessWidget {
  const _LinkTile({
    required this.icon,
    required this.iconColor,
    required this.title,
    required this.subtitle,
    required this.onTap,
  });
  final IconData icon;
  final Color iconColor;
  final String title;
  final String subtitle;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(10),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
        decoration: BoxDecoration(
          color: Colors.white,
          border: Border.all(color: BrandColors.slate200),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Row(
          children: [
            Container(
              width: 36,
              height: 36,
              decoration: BoxDecoration(
                color: iconColor.withValues(alpha: 0.10),
                borderRadius: BorderRadius.circular(8),
              ),
              child: Icon(icon, color: iconColor, size: 20),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title,
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: BrandColors.navy900,
                      )),
                  const SizedBox(height: 2),
                  Text(subtitle,
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: BrandColors.slate500,
                        height: 1.5,
                      )),
                ],
              ),
            ),
            const Icon(Icons.chevron_left,
                color: BrandColors.slate400, size: 20),
          ],
        ),
      ),
    );
  }
}


// MARSOUD-MOBILE-BIOMETRIC-01 (2026-09-17) — Face ID / Fingerprint
// toggle inside حسابي. Hidden on devices with no biometric or
// device-credential lock (nothing to prompt through).  Turning ON
// runs the OS auth prompt as a proof-of-life; turning OFF also
// prompts, so a "leave the phone unlocked on the desk" attacker
// can't disable the gate without touching the sensor.
class _BiometricSection extends ConsumerStatefulWidget {
  const _BiometricSection();
  @override
  ConsumerState<_BiometricSection> createState() =>
      _BiometricSectionState();
}

class _BiometricSectionState extends ConsumerState<_BiometricSection> {
  bool? _supported;
  bool _enabled = false;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final bio = ref.read(biometricServiceProvider);
    final s = await bio.isDeviceSupported();
    final e = await bio.isEnabled();
    if (!mounted) return;
    setState(() { _supported = s; _enabled = e; });
  }

  Future<void> _toggle(bool next) async {
    if (_busy) return;
    setState(() => _busy = true);
    final messenger = ScaffoldMessenger.of(context);
    final bio = ref.read(biometricServiceProvider);
    // Run the OS prompt as proof-of-life either way (turn on or off).
    final result = await bio.authenticate(
      reason: next
          ? 'أكّد هويتك لتفعيل قفل التطبيق بالبصمة'
          : 'أكّد هويتك لإيقاف قفل التطبيق بالبصمة',
    );
    if (!result.ok) {
      if (!mounted) return;
      setState(() => _busy = false);
      messenger.showSnackBar(SnackBar(
        content: Text(
            '${result.message ?? 'تعذّر التحقق.'} لم يتم تغيير الإعداد.'),
        duration: const Duration(seconds: 6),
      ));
      return;
    }
    await bio.setEnabled(next);
    if (!mounted) return;
    setState(() { _enabled = next; _busy = false; });
    messenger.showSnackBar(SnackBar(
      content: Text(next
          ? 'تم تفعيل قفل التطبيق بالبصمة.'
          : 'تم إيقاف قفل التطبيق بالبصمة.'),
    ));
  }

  @override
  Widget build(BuildContext context) {
    if (_supported == null) {
      return const SizedBox.shrink();
    }
    if (_supported == false) {
      return const SizedBox.shrink();
    }
    return _SectionCard(
      icon: Icons.lock_outline,
      title: 'قفل التطبيق بالبصمة / Face ID',
      subtitle:
          'لما يبقى مفعّل، هيتطلب منك تأكيد هويتك في كل مرة تفتح التطبيق.',
      child: Row(
        children: [
          const Icon(Icons.fingerprint,
              color: BrandColors.emerald700, size: 22),
          const SizedBox(width: 10),
          const Expanded(
            child: Text(
              'تفعيل القفل',
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w700,
                color: BrandColors.navy900,
              ),
            ),
          ),
          if (_busy)
            const SizedBox(
              width: 20, height: 20,
              child: CircularProgressIndicator(strokeWidth: 2),
            )
          else
            Switch.adaptive(
              value: _enabled,
              onChanged: _toggle,
              activeThumbColor: BrandColors.emerald600,
            ),
        ],
      ),
    );
  }
}
