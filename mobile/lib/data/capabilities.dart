// MARSOUD-MOBILE-FOUNDATION-CRM-01 — server-decided visibility.
// /api/v1/me returns permissions, subscription and an access map
// computed by the same can_access() used on web (role + plan +
// overrides). Flutter never guesses plan access from role alone;
// when the call has not landed yet we fall back to showing only
// the always-safe destinations (home / more).
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_state.dart';
import 'realtime.dart';

class MobileCapabilities {
  final String role;
  final Set<String> permissions;
  final Map<String, bool> access;
  final String? planNameAr;
  // MARSOUD-MOBILE-UX18-01 (item 14) — waiting counts for
  // «المزيد» badges (approvals / notifications / whatsapp).
  final Map<String, int> badges;
  const MobileCapabilities({
    required this.role,
    required this.permissions,
    required this.access,
    this.planNameAr,
    this.badges = const {},
  });
  bool can(String key) => access[key] ?? false;
  int badge(String key) => badges[key] ?? 0;
  bool has(String permission) => permissions.contains(permission);
}

final capabilitiesProvider =
    FutureProvider.autoDispose<MobileCapabilities>((ref) async {
  // أ1: live with short grace; badges surface bump (resume /
  // push / changes poll) refetches counts instead of freezing
  // them at login for the whole session.
  ref.keepAliveFor(const Duration(minutes: 5));
  watchSurface(ref, Surface.badges);
  final session = ref.watch(authProvider).valueOrNull;
  final api = ref.watch(apiClientProvider);
  // MARSOUD-MOBILE-OFFLINE-01 — cached (user+company isolated,
  // 24h) so opening the app offline keeps the same tabs; the
  // server still enforces access on every real call.
  final data = await api.getCached('capabilities', '/api/v1/me');
  final accessRaw = (data['access'] as Map?) ?? const {};
  return MobileCapabilities(
    role: (data['role'] ?? session?.activeRole ?? 'employee').toString(),
    permissions: ((data['permissions'] as List?) ?? const [])
        .map((e) => e.toString())
        .toSet(),
    access: {
      for (final e in accessRaw.entries)
        e.key.toString(): (e.value as Map?)?['allowed'] == true,
    },
    planNameAr:
        ((data['subscription'] as Map?)?['plan_name_ar'])?.toString(),
    badges: {
      for (final e in ((data['badges'] as Map?) ?? const {}).entries)
        e.key.toString(): (e.value as num?)?.toInt() ?? 0,
    },
  );
});
