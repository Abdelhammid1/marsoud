// MARSOUD-MOBILE-FLUTTER — سجل نشاطي (mirrors portal_emp/activity.html).
//
// Read-only, own actions + sessions, last 90 days — API enforces the
// user_id override so the query string can't widen the scope.
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';

final _activityProvider = FutureProvider.autoDispose<Map<String, dynamic>>(
    (ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.activity);
  return ref.watch(myAccountRepoProvider).activity();
});

class ActivityScreen extends ConsumerWidget {
  const ActivityScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(_activityProvider);
    return async.when(
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_activityProvider),
        ),
      ),
      data: (data) {
        final actions = (data['activities'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final sessions = (data['sessions'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async => ref.invalidate(_activityProvider),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
            children: [
              SectionCard(
                icon: Icons.history_outlined,
                title: 'آخر أعمالي',
                subtitle: 'آخر 500 حركة على حسابك خلال 90 يوم.',
                child: actions.isEmpty
                    ? const EmptyState(
                        icon: Icons.timeline,
                        message: 'لا أنشطة مسجّلة بعد. إجراءاتك داخل مرصود هتظهر هنا مرتبة بالأحدث.',
                      )
                    : Column(
                        children: [
                          for (final a in actions.take(60))
                            _ActionRow(a: a),
                        ],
                      ),
              ),
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.lock_outline,
                title: 'جلسات الدخول',
                subtitle: 'آخر 200 جلسة، مع الجهاز والـ IP وقت الدخول.',
                child: sessions.isEmpty
                    ? const EmptyState(
                        icon: Icons.login,
                        message: 'لا جلسات مسجّلة بعد. تسجيلات دخولك هتظهر هنا لمتابعة أمان حسابك.',
                      )
                    : Column(
                        children: [
                          for (final s in sessions.take(30))
                            _SessionRow(s: s),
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

class _ActionRow extends StatelessWidget {
  final Map<String, dynamic> a;
  const _ActionRow({required this.a});
  @override
  Widget build(BuildContext context) {
    final at = relativeDateTimeAr(a['created_at']);
    return Container(
      margin: const EdgeInsets.only(bottom: 6),
      padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 10),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        children: [
          Container(
            width: 32,
            height: 32,
            decoration: BoxDecoration(
              color: BrandColors.emerald50,
              borderRadius: BorderRadius.circular(8),
            ),
            alignment: Alignment.center,
            child: Icon(
              _iconFor(a['action_type']?.toString() ?? ''),
              size: 18, color: BrandColors.emerald700,
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${enumLabelAr(a['action_type'], 'إجراء')} · ${enumLabelAr(a['entity_type'], 'عنصر')}',
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w700,
                    fontSize: 12,
                  ),
                  overflow: TextOverflow.ellipsis,
                ),
                if (hasText(a['entity_label']))
                  Text(
                    textOr(a['entity_label']),
                    style: const TextStyle(
                      color: BrandColors.slate500,
                      fontSize: 11,
                    ),
                    overflow: TextOverflow.ellipsis,
                  ),
              ],
            ),
          ),
          Text(
            _short(at),
            style: const TextStyle(
              color: BrandColors.slate400,
              fontSize: 10,
              fontFamily: 'Rubik',
            ),
          ),
        ],
      ),
    );
  }

  static IconData _iconFor(String action) {
    // MARSOUD-MOBILE-SHIP-READY-01 (L9) — was contains()-based; a
    // compound action like "CREATE_DELETE" matched multiple
    // branches in the order they were written. Anchor on the exact
    // action string or a stable prefix so future backend labels
    // don't collide silently.
    final a = action.toUpperCase();
    if (a == 'CREATE' || a.startsWith('CREATE_')) return Icons.add_circle_outline;
    if (a == 'UPDATE' || a.startsWith('UPDATE_')
        || a == 'EDIT' || a.startsWith('EDIT_')) {
      return Icons.edit_outlined;
    }
    if (a == 'DELETE' || a.startsWith('DELETE_')) return Icons.delete_outline;
    if (a == 'LOGIN' || a.startsWith('LOGIN_')) return Icons.login;
    if (a == 'LOGOUT' || a.startsWith('LOGOUT_')) return Icons.logout;
    if (a == 'APPROVE' || a.startsWith('APPROVE_')) return Icons.check_circle_outline;
    if (a == 'REJECT' || a.startsWith('REJECT_')) return Icons.block_outlined;
    return Icons.circle_outlined;
  }

  static String _short(String iso) {
    if (iso.length < 16) return iso;
    return '${iso.substring(5, 10)} ${iso.substring(11, 16)}';
  }
}

class _SessionRow extends StatelessWidget {
  final Map<String, dynamic> s;
  const _SessionRow({required this.s});
  @override
  Widget build(BuildContext context) {
    final login = (s['login_at'] as String?) ?? '';
    final logout = (s['logout_at'] as String?);
    final ip = s['ip']?.toString();
    return Container(
      margin: const EdgeInsets.only(bottom: 6),
      padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 10),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        children: [
          Icon(
            logout == null ? Icons.circle : Icons.check_circle,
            color: logout == null ? BrandColors.emerald500 : BrandColors.slate400,
            size: 12,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Directionality(
                  textDirection: TextDirection.ltr,
                  child: Text(
                    _short(login),
                    style: const TextStyle(
                      color: BrandColors.navy900,
                      fontWeight: FontWeight.w700,
                      fontSize: 12,
                      fontFamily: 'Rubik',
                    ),
                  ),
                ),
                if (ip != null)
                  Text(
                    'IP: $ip',
                    style: const TextStyle(
                      color: BrandColors.slate500,
                      fontSize: 11,
                      fontFamily: 'Rubik',
                    ),
                  ),
              ],
            ),
          ),
          if (logout == null)
            const _NowChip()
          else
            Text(
              _short(logout),
              style: const TextStyle(
                color: BrandColors.slate400,
                fontSize: 10,
                fontFamily: 'Rubik',
              ),
            ),
        ],
      ),
    );
  }

  static String _short(String iso) {
    if (iso.length < 16) return iso;
    return '${iso.substring(5, 10)} ${iso.substring(11, 16)}';
  }
}

class _NowChip extends StatelessWidget {
  const _NowChip();
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: BrandColors.emerald100,
        borderRadius: BorderRadius.circular(999),
      ),
      child: const Text(
        'نشطة',
        style: TextStyle(
          color: BrandColors.emerald700,
          fontSize: 10,
          fontWeight: FontWeight.w800,
        ),
      ),
    );
  }
}
