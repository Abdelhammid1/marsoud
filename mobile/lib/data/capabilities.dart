// MARSOUD-MOBILE-FOUNDATION-CRM-01 — server-decided visibility.
// /api/v1/me returns permissions, subscription and an access map
// computed by the same can_access() used on web (role + plan +
// overrides). Flutter never guesses plan access from role alone;
// when the call has not landed yet we fall back to showing only
// the always-safe destinations (home / more).
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_state.dart';

class MobileCapabilities {
  final String role;
  final Set<String> permissions;
  final Map<String, bool> access;
  final String? planNameAr;
  const MobileCapabilities({
    required this.role,
    required this.permissions,
    required this.access,
    this.planNameAr,
  });
  bool can(String key) => access[key] ?? false;
  bool has(String permission) => permissions.contains(permission);
}

final capabilitiesProvider =
    FutureProvider.autoDispose<MobileCapabilities>((ref) async {
  final session = ref.watch(authProvider).value;
  final api = ref.watch(apiClientProvider);
  final data = await api.get('/api/v1/me') as Map<String, dynamic>;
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
  );
});
