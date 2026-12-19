// MARSOUD-MOBILE-FLUTTER — auth session (token + user + companies).
//
// Loaded from secure storage at boot. Written on login, cleared on
// logout. Riverpod broadcasts changes so the router redirect guard and
// the API client pick them up automatically.
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api_client.dart';
import 'offline.dart';
import 'realtime.dart';

class MarsoudUser {
  final int id;
  final String name;
  final String email;
  const MarsoudUser({required this.id, required this.name, required this.email});
  factory MarsoudUser.fromJson(Map<String, dynamic> j) => MarsoudUser(
        id: (j['id'] as num?)?.toInt() ?? 0,
        name: (j['name'] ?? '').toString(),
        email: (j['email'] ?? '').toString(),
      );
  Map<String, dynamic> toJson() =>
      {'id': id, 'name': name, 'email': email};
}

class MarsoudCompany {
  final int id;
  final String name;
  /// One of: owner, admin, hr_manager, sales_manager, sales_rep,
  /// project_manager, accountant, team_member, viewer, employee, client,
  /// ceo. Same source of truth as the web sidebar.
  final String role;
  // MARSOUD-MOBILE-UX18-01 (item 12) — Arabic role label from
  // the backend; old cached sessions fall back in the UI.
  final String? roleLabelAr;
  /// MARSOUD-MOBILE-COMPANY-LOGO-01 (2026-09-17) — absolute URL of
  /// the tenant's own logo, or null when they haven't uploaded one.
  /// Populated by the backend from company.logo_url (external CDN)
  /// or company.logo_path + SITE_URL (uploaded). Old cached sessions
  /// without the field decode to null gracefully.
  final String? logoUrl;
  const MarsoudCompany({
    required this.id,
    required this.name,
    required this.role,
    this.roleLabelAr,
    this.logoUrl,
  });
  factory MarsoudCompany.fromJson(Map<String, dynamic> j) => MarsoudCompany(
        id: (j['id'] as num?)?.toInt() ?? 0,
        name: (j['name'] ?? '').toString(),
        role: (j['role'] ?? 'employee').toString(),
        roleLabelAr: j['role_label_ar']?.toString(),
        logoUrl: (j['logo_url']?.toString().isNotEmpty ?? false)
            ? j['logo_url'].toString()
            : null,
      );
  Map<String, dynamic> toJson() => {
        'id': id,
        'name': name,
        'role': role,
        if (roleLabelAr != null) 'role_label_ar': roleLabelAr,
        if (logoUrl != null) 'logo_url': logoUrl,
      };
}

class AuthSession {
  final String token;
  final MarsoudUser user;
  final List<MarsoudCompany> companies;
  final int? activeCompanyId;

  const AuthSession({
    required this.token,
    required this.user,
    required this.companies,
    required this.activeCompanyId,
  });

  MarsoudCompany? get activeCompany {
    if (activeCompanyId == null) return null;
    for (final c in companies) {
      if (c.id == activeCompanyId) return c;
    }
    return companies.isNotEmpty ? companies.first : null;
  }

  String get activeRole => activeCompany?.role ?? 'employee';

  AuthSession copyWith({int? activeCompanyId}) => AuthSession(
        token: token,
        user: user,
        companies: companies,
        activeCompanyId: activeCompanyId ?? this.activeCompanyId,
      );
}

// ─── Riverpod plumbing ────────────────────────────────────────────
final _storage =
    const FlutterSecureStorage(aOptions: AndroidOptions(encryptedSharedPreferences: true));

const _kTokenKey = 'marsoud.token';
const _kUserKey = 'marsoud.user';
const _kCompaniesKey = 'marsoud.companies';
const _kActiveCidKey = 'marsoud.active_cid';

/// MARSOUD-MOBILE-LOGIN-STORAGE-01 (2026-12-19) — session storage
/// must never block a successful login. On the owner's Realme
/// (Android 15) the fresh ai.manasety.marsoud install reached the
/// server, got HTTP 200 + a minted token on every attempt, then
/// showed «تعذّر الاتصال» — the failure was local, after the
/// response: EncryptedSharedPreferences throws on some devices
/// (keystore/master-key creation), and three parallel first writes
/// race that creation. So: writes are sequential, and any secure-
/// storage failure falls back to app-private SharedPreferences
/// instead of failing the login. Reads check secure first, then
/// the fallback. The session always lands in memory either way.
class _SessionStore {
  static String _fb(String key) => 'marsoud.fallback.$key';

  static Future<String?> read(String key) async {
    try {
      final v = await _storage.read(key: key);
      if (v != null && v.isNotEmpty) return v;
    } catch (_) {
      // fall through to the fallback copy
    }
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_fb(key));
  }

  static Future<void> write(String key, String value) async {
    try {
      await _storage.write(key: key, value: value);
      final prefs = await SharedPreferences.getInstance();
      await prefs.remove(_fb(key));
    } catch (_) {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_fb(key), value);
    }
  }

  static Future<void> delete(String key) async {
    try {
      await _storage.delete(key: key);
    } catch (_) {
      // best-effort; the fallback copy is removed below regardless
    }
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_fb(key));
  }
}

/// Broadcasts the current session — null when logged out.
class AuthNotifier extends StateNotifier<AsyncValue<AuthSession?>> {
  AuthNotifier() : super(const AsyncValue.loading()) {
    _restore();
  }

  Future<void> _restore() async {
    try {
      final reads = await Future.wait([
        _SessionStore.read(_kTokenKey),
        _SessionStore.read(_kUserKey),
        _SessionStore.read(_kCompaniesKey),
      ]);
      final tok = reads[0];
      if (tok == null || tok.isEmpty) {
        state = const AsyncValue.data(null);
        return;
      }
      final userJson = reads[1];
      final companiesJson = reads[2];
      final prefs = await SharedPreferences.getInstance();
      final cid = prefs.getInt(_kActiveCidKey);
      final user = MarsoudUser.fromJson(json.decode(userJson ?? '{}'));
      final companies = ((json.decode(companiesJson ?? '[]') as List)
              .cast<Map<String, dynamic>>())
          .map(MarsoudCompany.fromJson)
          .toList();
      state = AsyncValue.data(AuthSession(
        token: tok,
        user: user,
        companies: companies,
        activeCompanyId: cid ?? (companies.isNotEmpty ? companies.first.id : null),
      ));
    } catch (_) {
      // A broken local store means "logged out", never a dead app:
      // the login screen stays reachable and a fresh login rewrites
      // the session (MARSOUD-MOBILE-LOGIN-STORAGE-01).
      state = const AsyncValue.data(null);
    }
  }

  Future<void> setSession(AuthSession s) async {
    // MARSOUD-MOBILE-OFFLINE-01 — a different user logging in on
    // this device must never see the previous user's cached reads
    // or queued actions. (Key isolation already prevents reads;
    // this wipes the data itself.)
    final previous = state.valueOrNull;
    if (previous != null && previous.user.id != s.user.id) {
      await OfflineCache.clearAll();
    }
    // Sequential, not parallel: parallel first writes race
    // EncryptedSharedPreferences master-key creation on some
    // devices (MARSOUD-MOBILE-LOGIN-STORAGE-01).
    await _SessionStore.write(_kTokenKey, s.token);
    await _SessionStore.write(_kUserKey, json.encode(s.user.toJson()));
    await _SessionStore.write(_kCompaniesKey,
        json.encode(s.companies.map((c) => c.toJson()).toList()));
    final prefs = await SharedPreferences.getInstance();
    if (s.activeCompanyId != null) {
      await prefs.setInt(_kActiveCidKey, s.activeCompanyId!);
    }
    state = AsyncValue.data(s);
  }

  Future<void> switchCompany(int cid) async {
    final cur = state.valueOrNull;
    if (cur == null) return;
    // MARSOUD-MOBILE-OFFLINE-01 — switching company wipes all
    // offline cache + queued actions: nothing from the previous
    // company may appear, or be sent, under the new one.
    if (cur.activeCompanyId != cid) {
      await OfflineCache.clearAll();
    }
    final ns = cur.copyWith(activeCompanyId: cid);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setInt(_kActiveCidKey, cid);
    state = AsyncValue.data(ns);
  }

  Future<void> clear() async {
    // MARSOUD-MOBILE-OFFLINE-01 — logout (including forced 401
    // logout) wipes cached reads and queued actions.
    await OfflineCache.clearAll();
    await _SessionStore.delete(_kTokenKey);
    await _SessionStore.delete(_kUserKey);
    await _SessionStore.delete(_kCompaniesKey);
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_kActiveCidKey);
    state = const AsyncValue.data(null);
  }
}

final authProvider =
    StateNotifierProvider<AuthNotifier, AsyncValue<AuthSession?>>(
        (ref) => AuthNotifier());

/// The one ApiClient the app uses. Reads token + company_id lazily from
/// the auth provider, so login/logout/switch flow doesn't need a rebuild.
final apiClientProvider = Provider<ApiClient>((ref) {
  late final ApiClient client;
  Future<void> refreshPending() async {
    final session = ref.read(authProvider).valueOrNull;
    if (session == null || session.activeCompanyId == null) {
      ref.read(offlineStatusProvider.notifier).setPending(0);
      return;
    }
    final count = await OfflineQueue.pendingCount(
        session.user.id, session.activeCompanyId!);
    ref.read(offlineStatusProvider.notifier).setPending(count);
  }

  client = ApiClient(
    readToken: () => ref.read(authProvider).valueOrNull?.token,
    readCompanyId: () => ref.read(authProvider).valueOrNull?.activeCompanyId,
    readUserId: () => ref.read(authProvider).valueOrNull?.user.id,
    onUnauthorized: () {
      // 401 → nuke session and let the router bounce to /login.
      ref.read(authProvider.notifier).clear();
      ref.read(offlineStatusProvider.notifier).reset();
    },
    // MARSOUD-MOBILE-OFFLINE-01 — any successful online call
    // clears the offline badge and flushes the low-risk queue
    // (server idempotency makes the flush retry-safe).
    onOnline: () {
      ref.read(offlineStatusProvider.notifier).markOnline();
      final session = ref.read(authProvider).valueOrNull;
      if (session == null || session.activeCompanyId == null) return;
      OfflineQueue.flush(
              client, session.user.id, session.activeCompanyId!)
          .then((result) async {
        final notifier = ref.read(offlineStatusProvider.notifier);
        if (result.$2 > 0) {
          notifier.setQueueError(
              'تعذّر إرسال ${result.$2} إجراء محفوظ: '
              '${result.$3 ?? ''}');
        } else if (result.$1 > 0) {
          notifier.setQueueError(null);
        }
        await refreshPending();
      });
    },
    // MARSOUD-MOBILE-REALTIME-01 (أ1/ب2) — every successful
    // write invalidates its surfaces centrally and drops the
    // pre-write cache, so lists/يومي/بادجات reflect it at once
    // and an offline return never resurrects stale data.
    onWrite: (path) {
      final surfaces = surfacesForWritePath(path);
      ref.read(surfaceProvider.notifier).bump(surfaces);
      client.invalidateCache(surfaces);
    },
    onOffline: ({String? surfaceAr, DateTime? savedAt}) {
      ref
          .read(offlineStatusProvider.notifier)
          .markOffline(surfaceAr: surfaceAr, savedAt: savedAt);
      refreshPending();
    },
  );
  return client;
});
