// MARSOUD-MOBILE-OFFLINE-01 (Abdelhamid 2026-12-17) — batch 6
// (final): basic offline for the Marsoud mobile app.
//
// READ CACHE: the last REAL response of the main read surfaces
// (home summaries, tasks, leads, customers, invoices, contracts,
// WhatsApp conversations — lists and details) is stored locally
// with shared_preferences (already a dependency; no new package),
// keyed by user + company so one company's data can never surface
// under another company or another user. Entries expire after
// 24 hours. The cache is served ONLY on a network failure
// (ApiException status 0) — never on 401/403/404, so a revoked
// permission or a dead session cannot resurrect stale data. All
// offline data is wiped on logout and on company switch
// (AuthNotifier), and the UI always labels it «آخر تحديث» with an
// offline badge (OfflineBanner in the home shell).
//
// ACTION QUEUE: only low-risk, retry-safe actions may queue —
// task status change, task comment, WhatsApp internal note. Each
// carries a client idempotency key; the server
// (POST /api/v1/offline/actions) executes the first delivery
// through the same services/permissions as online and returns the
// recorded result on retries without re-executing. Payments,
// WhatsApp sends/templates/draft approval, contract
// acceptance/delivery, manager approvals and agent proposal
// execution are NEVER queued: repositories refuse them with
// [kOfflineForbiddenAr] when there is no connection.
import 'dart:convert';
import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api_client.dart';

/// Clear refusal for actions that must never run or queue
/// offline (payments, external sends, contract acceptance,
/// financial approvals, agent proposal execution).
const kOfflineForbiddenAr =
    'تعذّر الاتصال. هذا الإجراء لا يُنفَّذ دون اتصال ولا يُحفظ '
    'في الطابور — اتصل بالإنترنت أولًا، وتأكد من حالته قبل '
    'إعادته.';

/// Shown when a low-risk action was safely queued offline.
const kOfflineQueuedAr =
    'لا يوجد اتصال الآن. حُفظ الإجراء في طابور عدم الاتصال '
    'وسيُرسل تلقائيًا عند عودة الاتصال.';

/// Arabic label per cached surface, for the «آخر تحديث» stamp.
String offlineSurfaceLabelAr(String surface) {
  if (surface.startsWith('task_')) return 'تفاصيل المهمة';
  if (surface.startsWith('lead_')) return 'تفاصيل العميل المحتمل';
  if (surface.startsWith('customer_')) return 'تفاصيل العميل';
  if (surface.startsWith('invoice_')) return 'تفاصيل الفاتورة';
  if (surface.startsWith('contract_')) return 'تفاصيل العقد';
  if (surface.startsWith('whatsapp_')) return 'المحادثة';
  switch (surface) {
    case 'home_tasks':
    case 'tasks':
      return 'المهام';
    case 'home_leads':
    case 'leads':
      return 'العملاء المحتملون';
    case 'home_meetings':
      return 'اجتماعاتي';
    case 'customers':
      return 'العملاء';
    case 'invoices':
      return 'الفواتير';
    case 'contracts':
      return 'العقود';
    case 'whatsapp':
      return 'محادثات واتساب';
    case 'my_day':
    case 'home':
      return 'يومي';
    case 'notifications':
      return 'الإشعارات';
    case 'approvals':
      return 'الموافقات';
    case 'projects':
      return 'المشاريع';
    case 'support':
      return 'الدعم الفني';
    case 'archive':
      return 'الأرشيف';
    case 'daily_reports':
      return 'التقارير اليومية';
    case 'requests':
      return 'طلباتي';
    case 'custody':
      return 'العهد النقدية';
    case 'items':
      return 'العهد العينية';
    case 'files':
      return 'ملفاتي';
    case 'activity':
      return 'سجل النشاط';
    case 'attendance':
      return 'الحضور';
    case 'schedule':
      return 'جدولي';
    case 'agents':
      return 'وكلاء مرصود';
    case 'capabilities':
      return 'صلاحياتي';
    default:
      return 'البيانات';
  }
}

// ─── Offline status (drives the banner) ─────────────────────────
class OfflineStatus {
  final bool offline;
  final DateTime? lastUpdatedAt;
  final String? lastSurfaceAr;
  final int pendingActions;
  final String? lastQueueError;

  const OfflineStatus({
    this.offline = false,
    this.lastUpdatedAt,
    this.lastSurfaceAr,
    this.pendingActions = 0,
    this.lastQueueError,
  });

  OfflineStatus copyWith({
    bool? offline,
    DateTime? lastUpdatedAt,
    String? lastSurfaceAr,
    int? pendingActions,
    String? lastQueueError,
    bool clearQueueError = false,
  }) =>
      OfflineStatus(
        offline: offline ?? this.offline,
        lastUpdatedAt: lastUpdatedAt ?? this.lastUpdatedAt,
        lastSurfaceAr: lastSurfaceAr ?? this.lastSurfaceAr,
        pendingActions: pendingActions ?? this.pendingActions,
        lastQueueError:
            clearQueueError ? null : (lastQueueError ?? this.lastQueueError),
      );
}

class OfflineStatusNotifier extends StateNotifier<OfflineStatus> {
  OfflineStatusNotifier() : super(const OfflineStatus());

  void markOnline() {
    if (state.offline) state = state.copyWith(offline: false);
  }

  void markOffline({String? surfaceAr, DateTime? savedAt}) {
    state = state.copyWith(
      offline: true,
      lastSurfaceAr: surfaceAr,
      lastUpdatedAt: savedAt,
    );
  }

  void setPending(int count) {
    if (state.pendingActions != count) {
      state = state.copyWith(pendingActions: count);
    }
  }

  void setQueueError(String? message) {
    state = message == null
        ? state.copyWith(clearQueueError: true)
        : state.copyWith(lastQueueError: message);
  }

  void reset() => state = const OfflineStatus();
}

final offlineStatusProvider =
    StateNotifierProvider<OfflineStatusNotifier, OfflineStatus>(
        (ref) => OfflineStatusNotifier());

// ─── Read cache ─────────────────────────────────────────────────
class OfflineCache {
  static const Duration ttl = Duration(hours: 24);
  static const int maxEntryBytes = 1024 * 1024;
  static const String _prefix = 'marsoud.offline.v1.';

  /// Isolation is in the key itself: user + company + surface +
  /// query signature. A different company/user simply has no
  /// entry to read, even before the wipe on switch/logout.
  static String _key(
          int userId, int companyId, String surface, String signature) =>
      '$_prefix'
      'u$userId.c$companyId.$surface.$signature';

  /// MARSOUD-MOBILE-REALTIME-01 (ب2) — hash signature: the old
  /// sanitize-to-underscore made distinct Arabic searches collide
  /// («أحمد» and «محمد» both became underscores). FNV-1a 64 over
  /// the raw query keeps every distinct query distinct and the
  /// key short/preference-safe.
  static String signatureFor(Map<String, dynamic>? query) {
    if (query == null || query.isEmpty) return 'base';
    final keys = query.keys.toList()..sort();
    final raw = keys.map((k) => '$k=${query[k]}').join('&');
    var hash = 0xcbf29ce484222325;
    for (final byte in raw.codeUnits) {
      hash ^= byte & 0xff;
      hash = (hash * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF;
      hash ^= (byte >> 8) & 0xff;
      hash = (hash * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF;
    }
    return 'h${hash.toRadixString(16)}_${raw.length}';
  }

  /// MARSOUD-MOBILE-REALTIME-01 (ب2) — drop cached reads for
  /// [surfaces] (list + `<surface>_<id>` details) of one
  /// user+company after a successful write, so an offline
  /// return never resurrects pre-write data for up to 24h.
  static Future<void> invalidateSurfaces({
    required int userId,
    required int companyId,
    required Iterable<String> surfaces,
  }) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final base = '${_prefix}u$userId.c$companyId.';
      for (final key in prefs.getKeys().toList()) {
        if (!key.startsWith(base)) continue;
        final rest = key.substring(base.length);
        const singular = {
          'tasks': 'task',
          'leads': 'lead',
          'customers': 'customer',
          'invoices': 'invoice',
          'contracts': 'contract',
        };
        for (final surface in surfaces) {
          if (rest.startsWith('$surface.') ||
              rest.startsWith('${surface}_') ||
              (singular[surface] != null &&
                  rest.startsWith('${singular[surface]}_'))) {
            await prefs.remove(key);
            break;
          }
        }
      }
    } catch (_) {
      // Best-effort; surface bump still refetches online.
    }
  }

  static Future<void> save({
    required int userId,
    required int companyId,
    required String surface,
    required String signature,
    required Map<String, dynamic> data,
  }) async {
    try {
      final encoded = json.encode({
        'saved_at': DateTime.now().toUtc().toIso8601String(),
        'data': data,
      });
      if (encoded.length > maxEntryBytes) return;
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(
          _key(userId, companyId, surface, signature), encoded);
    } catch (_) {
      // Cache is best-effort; a failed write never breaks a read.
    }
  }

  /// Returns (data, savedAt) or null when missing/expired.
  /// Expired entries are deleted, never served.
  static Future<(Map<String, dynamic>, DateTime)?> read({
    required int userId,
    required int companyId,
    required String surface,
    required String signature,
  }) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final key = _key(userId, companyId, surface, signature);
      final raw = prefs.getString(key);
      if (raw == null) return null;
      final decoded = json.decode(raw) as Map<String, dynamic>;
      final savedAt = DateTime.parse(decoded['saved_at'] as String).toLocal();
      if (DateTime.now().difference(savedAt) > ttl) {
        await prefs.remove(key);
        return null;
      }
      return (decoded['data'] as Map<String, dynamic>, savedAt);
    } catch (_) {
      return null;
    }
  }

  /// Wipe every cached read AND every queued action, for every
  /// user/company on this device. Called on logout and on
  /// company switch so nothing from the previous context can
  /// appear in the next one.
  static Future<void> clearAll() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      for (final key in prefs.getKeys().toList()) {
        if (key.startsWith(_prefix) || key.startsWith(OfflineQueue._prefix)) {
          await prefs.remove(key);
        }
      }
    } catch (_) {
      // Best-effort; key isolation still protects reads.
    }
  }
}

// ─── Low-risk action queue ──────────────────────────────────────
class OfflineQueue {
  static const String _prefix = 'marsoud.offline_queue.v1.';
  static const int maxPending = 50;

  /// The ONLY queueable types. Anything else (payment,
  /// whatsapp_send, contract_accept, approval_decision,
  /// agent_proposal…) is refused here and again server-side.
  static const Set<String> allowedTypes = {
    'task_status',
    'task_comment',
    'whatsapp_note',
  };

  static bool _flushing = false;

  static String _key(int userId, int companyId) => '$_prefix'
      'u$userId.c$companyId';

  static Future<List<Map<String, dynamic>>> _load(
      int userId, int companyId) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_key(userId, companyId));
      if (raw == null) return [];
      return (json.decode(raw) as List).cast<Map<String, dynamic>>();
    } catch (_) {
      return [];
    }
  }

  static Future<void> _store(
      int userId, int companyId, List<Map<String, dynamic>> actions) async {
    final prefs = await SharedPreferences.getInstance();
    if (actions.isEmpty) {
      await prefs.remove(_key(userId, companyId));
    } else {
      await prefs.setString(_key(userId, companyId), json.encode(actions));
    }
  }

  static Future<int> pendingCount(int userId, int companyId) async =>
      (await _load(userId, companyId)).length;

  static String _newKey() {
    final rand = Random.secure();
    final suffix =
        List.generate(12, (_) => rand.nextInt(36).toRadixString(36)).join();
    return 'mob-${DateTime.now().microsecondsSinceEpoch}-$suffix';
  }

  /// Queue one low-risk action. Throws [ArgumentError] for any
  /// type outside [allowedTypes] — dangerous actions can never
  /// enter the queue, even by a future coding mistake.
  static Future<void> enqueue({
    required int userId,
    required int companyId,
    required String type,
    required Map<String, dynamic> payload,
  }) async {
    if (!allowedTypes.contains(type)) {
      throw ArgumentError('offline action type not allowed: $type');
    }
    final actions = await _load(userId, companyId);
    if (type == 'task_status') {
      // Latest status for the same task wins; replaying an older
      // queued status after a newer one would be wrong.
      actions.removeWhere((a) =>
          a['type'] == 'task_status' &&
          a['payload']?['task_id'] == payload['task_id']);
    }
    if (actions.length >= maxPending) {
      throw StateError('offline queue is full');
    }
    actions.add({
      'idempotency_key': _newKey(),
      'type': type,
      'payload': payload,
      'queued_at': DateTime.now().toUtc().toIso8601String(),
    });
    await _store(userId, companyId, actions);
  }

  /// Send queued actions in order. Stops at the first network
  /// failure (still offline — keep the rest). A permanent server
  /// refusal (4xx: permission lost, target gone, validation)
  /// drops that one action and reports it, so a dead action can
  /// never block the queue forever. Returns
  /// (sent, dropped, firstDropError).
  static Future<(int, int, String?)> flush(
      ApiClient api, int userId, int companyId) async {
    if (_flushing) return (0, 0, null);
    _flushing = true;
    var sent = 0;
    var dropped = 0;
    String? firstError;
    try {
      final actions = await _load(userId, companyId);
      while (actions.isNotEmpty) {
        final action = actions.first;
        try {
          await api.post(
            '/api/v1/offline/actions',
            // The queue is stored per owning company; replay must
            // target that company explicitly, not whichever one
            // is active when connectivity returns.
            query: {'company_id': companyId},
            body: {
              'type': action['type'],
              'idempotency_key': action['idempotency_key'],
              ...(action['payload'] as Map<String, dynamic>),
            },
          );
          actions.removeAt(0);
          sent++;
          await _store(userId, companyId, actions);
        } on ApiException catch (e) {
          if (e.status == 0) break; // still offline; retry later
          actions.removeAt(0);
          dropped++;
          firstError ??= e.userMessage;
          await _store(userId, companyId, actions);
        }
      }
    } finally {
      _flushing = false;
    }
    return (sent, dropped, firstError);
  }
}
