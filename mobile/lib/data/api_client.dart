// MARSOUD-MOBILE-FLUTTER — Dio-based bearer HTTP client.
//
// One instance app-wide, injected everywhere via Riverpod. Handles:
//   - Base URL from Env.apiBaseUrl.
//   - Authorization: Bearer <token> injected from AuthState.
//   - ?company_id=N injected from the current active company.
//   - 401 → clears token + navigates back to /login (via callback).
//   - Uniform error shape: throws ApiException with .status + .message.
import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';

import '../app/env.dart';
import 'offline.dart';

class ApiException implements Exception {
  final int status;
  final String message;
  final dynamic body;
  ApiException(this.status, this.message, {this.body});

  /// MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, items 1+4+24) —
  /// the ONLY text a screen may show for this error: clear Arabic,
  /// never "ApiException(404): task not found" or a raw status code
  /// like EXPIRED. Server messages already in Arabic pass through;
  /// known English ones are translated; the rest fall back to a
  /// friendly sentence per HTTP status.
  String get userMessage => arabicApiMessage(status, message);

  @override
  String toString() => userMessage;
}

/// Known English server messages → Arabic (extend as they appear).
const _apiMessageAr = <String, String>{
  'task not found': 'المهمة غير موجودة أو لم تعد متاحة لك.',
  'lead not found': 'العميل المحتمل غير موجود أو لم يعد متاحًا لك.',
  'customer not found': 'العميل غير موجود أو لم يعد متاحًا لك.',
  'invoice not found': 'الفاتورة غير موجودة أو لم تعد متاحة لك.',
  'contract not found': 'العقد غير موجود أو لم يعد متاحًا لك.',
  'project not found': 'المشروع غير موجود أو لم يعد متاحًا لك.',
  'not found': 'العنصر المطلوب غير موجود أو لم يعد متاحًا.',
  'internal error': 'حدث خطأ في الخادم. حاول مرة أخرى بعد قليل.',
  'forbidden': 'ليست لديك صلاحية لهذا الإجراء.',
  'permission denied': 'ليست لديك صلاحية لهذا الإجراء.',
  'unauthorized': 'انتهت جلستك. سجّل الدخول مرة أخرى.',
  'invalid credentials': 'بيانات الدخول غير صحيحة.',
  'email verification required': 'يلزم تأكيد بريدك الإلكتروني أولًا.',
  'terms acceptance required': 'يلزم الموافقة على الشروط أولًا.',
  'plan selection required': 'يلزم اختيار باقة أولًا.',
  'offline_action_forbidden': 'هذا الإجراء يحتاج اتصالًا بالإنترنت.',
  'no_employee_record':
      'لا يوجد سجل موظف لحسابك في الشركة الحالية، فلا تظهر تقارير يومية. بدّل الشركة من الأعلى أو اطلب من إدارة الشركة إنشاء سجل موظف لك.',
  'already_submitted': 'هذا التقرير أُرسل بالفعل ولا يمكن تعديله.',
  'validation failed': 'بعض البيانات غير صحيحة. راجع الحقول وحاول مرة أخرى.',
  'already exists': 'هذا العنصر موجود بالفعل.',
  'rate limit exceeded': 'طلبات كثيرة في وقت قصير. انتظر قليلًا وحاول مرة أخرى.',
  'too many requests': 'طلبات كثيرة في وقت قصير. انتظر قليلًا وحاول مرة أخرى.',
};

bool _hasArabic(String s) => RegExp(r'[\u0600-\u06FF]').hasMatch(s);

/// Translate a server/status error into clear Arabic for display.
String arabicApiMessage(int status, String raw) {
  final msg = raw.trim();
  // Proposal/agent status codes must never leak raw (item 24).
  final upper = msg.toUpperCase();
  if (upper.contains('EXPIRED')) {
    return 'انتهت صلاحية هذا الاقتراح. اطلب اقتراحًا جديدًا.';
  }
  if (upper.contains('NOT PENDING') || upper.contains('NOT_PENDING')) {
    return 'هذا الاقتراح لم يعد بانتظار التأكيد.';
  }
  final known = _apiMessageAr[msg.toLowerCase()];
  if (known != null) return known;
  if (msg.isNotEmpty && _hasArabic(msg)) return msg;
  switch (status) {
    case 0:
      return 'تعذّر الاتصال بالإنترنت. تحقق من الاتصال وحاول مرة أخرى.';
    case 400:
    case 422:
      return 'بعض البيانات غير صحيحة. راجع الحقول وحاول مرة أخرى.';
    case 401:
      return 'انتهت جلستك. سجّل الدخول مرة أخرى.';
    case 403:
      return 'ليست لديك صلاحية لهذا الإجراء.';
    case 404:
      return 'العنصر المطلوب غير موجود أو لم يعد متاحًا.';
    case 409:
      return 'تعارض مع الحالة الحالية. حدّث الصفحة وحاول مرة أخرى.';
    case 429:
      return 'طلبات كثيرة في وقت قصير. انتظر قليلًا وحاول مرة أخرى.';
    default:
      if (status >= 500) {
        return 'حدث خطأ في الخادم. حاول مرة أخرى بعد قليل.';
      }
      return 'حدث خطأ غير متوقع. حاول مرة أخرى.';
  }
}

/// Any caught error → clear Arabic text for SnackBars/dialogs.
/// Screens must use this instead of '$e' / e.toString().
String arabicErrorMessage(Object error) {
  if (error is ApiException) return error.userMessage;
  final s = error.toString();
  if (_hasArabic(s) && !s.contains('Exception')) return s;
  return 'حدث خطأ غير متوقع. حاول مرة أخرى.';
}

typedef TokenReader = String? Function();
typedef ActiveCompanyReader = int? Function();
typedef UnauthorizedHook = void Function();
// MARSOUD-MOBILE-OFFLINE-01 — offline status reporting hooks.
typedef OfflineHook = void Function(
    {String? surfaceAr, DateTime? savedAt});
typedef OnlineHook = void Function();

class ApiClient {
  final Dio _dio;
  final TokenReader _readToken;
  final ActiveCompanyReader _readCompanyId;
  final ActiveCompanyReader? _readUserId;
  final UnauthorizedHook _onUnauthorized;
  final OfflineHook? _onOffline;
  final OnlineHook? _onOnline;

  ApiClient({
    required TokenReader readToken,
    required ActiveCompanyReader readCompanyId,
    required UnauthorizedHook onUnauthorized,
    ActiveCompanyReader? readUserId,
    OfflineHook? onOffline,
    OnlineHook? onOnline,
  })  : _readToken = readToken,
        _readCompanyId = readCompanyId,
        _readUserId = readUserId,
        _onUnauthorized = onUnauthorized,
        _onOffline = onOffline,
        _onOnline = onOnline,
        _dio = Dio(BaseOptions(
          baseUrl: Env.apiBaseUrl,
          connectTimeout: const Duration(seconds: 12),
          receiveTimeout: const Duration(seconds: 25),
          sendTimeout: const Duration(seconds: 20),
          contentType: 'application/json',
          responseType: ResponseType.json,
        )) {
    _dio.interceptors.add(_AuthInterceptor(
      readToken: _readToken,
      readCompanyId: _readCompanyId,
    ));
    if (kDebugMode) {
      // MARSOUD-MOBILE-SHIP-READY-01 (audit finding H8) — was
      // `requestBody: true` unconditionally, which dumped the
      // plaintext password to stdout on every /auth/login call.
      // Any dev running `flutter run` (or screen-sharing a debug
      // session) saw their password in the terminal. Custom
      // interceptor now redacts `password` / `token` / any
      // Authorization header before logging.
      _dio.interceptors.add(_RedactingLogInterceptor());
    }
  }

  Future<dynamic> get(String path, {Map<String, dynamic>? query}) async {
    return _run(() => _dio.get(path, queryParameters: query));
  }

  /// MARSOUD-MOBILE-OFFLINE-01 — current identity for offline
  /// cache/queue isolation (null when logged out).
  int? get userId => _readUserId?.call();
  int? get companyId => _readCompanyId();

  /// MARSOUD-MOBILE-OFFLINE-01 — read with local fallback.
  ///
  /// On success the real response is cached under
  /// user+company+surface+query and returned with
  /// `_offline: {cached: false, saved_at: now}`. On a NETWORK
  /// failure only (status 0) the last cached response for the
  /// same user+company+surface+query is returned with
  /// `_offline: {cached: true, saved_at: <when it was fetched>}`
  /// and the offline banner is raised. HTTP errors (401/403/404…)
  /// are NEVER masked by cache — a revoked permission or dead
  /// session must not resurrect stale data.
  Future<Map<String, dynamic>> getCached(
    String surface,
    String path, {
    Map<String, dynamic>? query,
    int? cacheCompanyId,
  }) async {
    final uid = userId;
    // A cross-company row (e.g. a task owned by another company
    // the user belongs to) must cache under its owning company,
    // never under whichever company happens to be active.
    final cid = cacheCompanyId ?? companyId;
    final signature = OfflineCache.signatureFor(query);
    try {
      final v = await get(path, query: query);
      _onOnline?.call();
      if (v is! Map<String, dynamic>) {
        return <String, dynamic>{'data': v};
      }
      if (uid != null && cid != null) {
        await OfflineCache.save(
          userId: uid,
          companyId: cid,
          surface: surface,
          signature: signature,
          data: v,
        );
      }
      return {
        ...v,
        '_offline': {
          'cached': false,
          'saved_at': DateTime.now().toIso8601String(),
        },
      };
    } on ApiException catch (e) {
      if (e.status != 0) rethrow;
      if (uid != null && cid != null) {
        final hit = await OfflineCache.read(
          userId: uid,
          companyId: cid,
          surface: surface,
          signature: signature,
        );
        if (hit != null) {
          _onOffline?.call(
            surfaceAr: offlineSurfaceLabelAr(surface),
            savedAt: hit.$2,
          );
          return {
            ...hit.$1,
            '_offline': {
              'cached': true,
              'saved_at': hit.$2.toIso8601String(),
            },
          };
        }
      }
      _onOffline?.call();
      rethrow;
    }
  }

  /// MARSOUD-MOBILE-UX18-01 (item 1) — stale-while-revalidate
  /// first paint: last cached copy for this exact
  /// user+company+surface+query, shown instantly while the
  /// network refresh runs behind it. Same isolation key as
  /// getCached; HTTP errors still never resurrect stale data.
  Future<Map<String, dynamic>?> peekCache(
    String surface, {
    Map<String, dynamic>? query,
    int? cacheCompanyId,
  }) async {
    final uid = userId;
    final cid = cacheCompanyId ?? companyId;
    if (uid == null || cid == null) return null;
    final hit = await OfflineCache.read(
      userId: uid,
      companyId: cid,
      surface: surface,
      signature: OfflineCache.signatureFor(query),
    );
    return hit?.$1;
  }

  /// MARSOUD-MOBILE-OFFLINE-01 — write that must NEVER run or
  /// queue offline (payments, external sends, contract
  /// acceptance/delivery, manager approvals, agent proposals).
  /// A network failure becomes a clear Arabic refusal instead of
  /// a vague connection error, and nothing is stored anywhere.
  Future<dynamic> postOnlineOnly(
    String path, {
    Object? body,
    Map<String, dynamic>? query,
    Duration? receiveTimeout,
  }) async {
    try {
      final v = await post(path,
          body: body, query: query, receiveTimeout: receiveTimeout);
      _onOnline?.call();
      return v;
    } on ApiException catch (e) {
      if (e.status == 0) {
        _onOffline?.call();
        throw ApiException(0, kOfflineForbiddenAr);
      }
      rethrow;
    }
  }

  /// MARSOUD-MOBILE-OFFLINE-01 — low-risk write that may queue
  /// offline (task status / task comment / WhatsApp internal
  /// note ONLY; [OfflineQueue.enqueue] refuses any other type).
  /// Online it behaves exactly like the normal endpoint. On a
  /// network failure the action is queued with an idempotency
  /// key and a `{'queued': true, 'message': …}` map is returned
  /// so the screen can say so honestly instead of claiming the
  /// action already happened.
  Future<Map<String, dynamic>> postQueueable(
    String path, {
    required String queueType,
    required Map<String, dynamic> queuePayload,
    Object? body,
    Map<String, dynamic>? query,
    int? queueCompanyId,
  }) async {
    try {
      final v = await post(path, body: body, query: query);
      _onOnline?.call();
      return v as Map<String, dynamic>;
    } on ApiException catch (e) {
      final uid = userId;
      final cid = queueCompanyId ?? companyId;
      if (e.status != 0 || uid == null || cid == null) rethrow;
      try {
        await OfflineQueue.enqueue(
          userId: uid,
          companyId: cid,
          type: queueType,
          payload: queuePayload,
        );
      } catch (_) {
        throw ApiException(
            0,
            'طابور عدم الاتصال ممتلئ. اتصل بالإنترنت لإرسال '
            'الإجراءات المحفوظة أولًا.');
      }
      _onOffline?.call();
      return {'queued': true, 'message': kOfflineQueuedAr};
    }
  }

  Future<dynamic> post(String path,
      {Object? body,
      Map<String, dynamic>? query,
      Duration? receiveTimeout}) async {
    // MARSOUD-MOBILE-AGENTS-01 — agent chat turns run tools
    // server-side; allow a longer receive timeout per call.
    return _run(() => _dio.post(path,
        data: body,
        queryParameters: query,
        options: receiveTimeout == null
            ? null
            : Options(receiveTimeout: receiveTimeout)));
  }

  /// MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) — multipart file
  /// upload. `field` is the form field name (backend reads it via
  /// `request.files.get(field)`), `filePath` is the local absolute
  /// path from file_picker/image_picker, `filename` overrides the
  /// browser-side name if provided.  Content-Type is switched to
  /// `multipart/form-data` for this request only.
  Future<dynamic> postFile(
    String path, {
    required String field,
    required String filePath,
    String? filename,
    Map<String, dynamic>? query,
    Map<String, String>? fields,
  }) async {
    final form = FormData.fromMap({
      ...?fields,
      field: await MultipartFile.fromFile(filePath, filename: filename),
    });
    return _run(() => _dio.post(
          path,
          data: form,
          queryParameters: query,
          options: Options(contentType: 'multipart/form-data'),
        ));
  }

  // MARSOUD-MOBILE-TKT-05 (2026-08-18) — DELETE with an optional
  // body. Used by the push-token revoke-by-token endpoint.
  Future<dynamic> put(String path, {Object? body}) async {
    return _run(() => _dio.put(path, data: body));
  }

  /// MARSOUD-MOBILE-UX18-01 (item 18) — PUT that must never
  /// queue offline (draft-invoice edit), same refusal as
  /// [postOnlineOnly].
  Future<dynamic> putOnlineOnly(String path,
      {Object? body}) async {
    try {
      final v = await put(path, body: body);
      _onOnline?.call();
      return v;
    } on ApiException catch (e) {
      if (e.status == 0) {
        _onOffline?.call();
        throw ApiException(0, kOfflineForbiddenAr);
      }
      rethrow;
    }
  }

  /// MARSOUD-MOBILE-UX18-01 (item 9) — PATCH for meeting edit.
  Future<dynamic> patch(String path, {Object? body}) async {
    return _run(() => _dio.patch(path, data: body));
  }

  Future<dynamic> delete(String path,
      {Object? body, Map<String, dynamic>? query}) async {
    return _run(() =>
        _dio.delete(path, data: body, queryParameters: query));
  }

  Future<Response<T>> raw<T>(String path, {ResponseType? responseType,
      Options? options, Map<String, dynamic>? query}) async {
    final r = await _dio.get<T>(path,
        queryParameters: query,
        options: (options ?? Options()).copyWith(responseType: responseType));
    return r;
  }

  Future<dynamic> _run(Future<Response> Function() fn) async {
    try {
      final r = await fn();
      return r.data;
    } on DioException catch (e) {
      final status = e.response?.statusCode ?? 0;
      final body = e.response?.data;
      final message = _errorMessage(body) ?? _networkMessage(e);
      // 401 = the bearer is dead or wasn't sent → force logout so the
      // router bounces to /login.
      if (status == 401) {
        _onUnauthorized();
      }
      // 403 for an onboarding gate is the "you logged in fine, then the
      // very next call hit an unresolvable gate" trap — nuke the session
      // too so the user is asked to log in again (which will re-emit
      // the specific 403 with a friendly humanized message).
      if (status == 403 &&
          (message == 'email verification required' ||
              message == 'terms acceptance required' ||
              message == 'plan selection required')) {
        _onUnauthorized();
      }
      throw ApiException(status, message, body: body);
    }
  }

  String? _errorMessage(dynamic body) {
    if (body is Map) {
      final err = body['error'] ?? body['message'];
      if (err is String && err.isNotEmpty) return err;
    }
    return null;
  }

  String _networkMessage(DioException e) {
    switch (e.type) {
      case DioExceptionType.connectionTimeout:
      case DioExceptionType.receiveTimeout:
      case DioExceptionType.sendTimeout:
        return 'انتهت مهلة الاتصال';
      case DioExceptionType.connectionError:
        return 'تعذّر الاتصال بالخادم';
      case DioExceptionType.cancel:
        return 'تم إلغاء الطلب';
      case DioExceptionType.badResponse:
        return 'خطأ من الخادم (${e.response?.statusCode})';
      case DioExceptionType.badCertificate:
        return 'شهادة SSL غير موثوقة';
      case DioExceptionType.unknown:
        return e.message ?? 'خطأ غير معروف';
      default:
        return e.message ?? 'خطأ غير معروف';
    }
  }
}

/// MARSOUD-MOBILE-SHIP-READY-01 (audit finding H8) — replaces Dio's
/// stock LogInterceptor. Redacts `password`, `token`, and any
/// `Authorization` header before printing so a screen-shared debug
/// session never leaks creds.
class _RedactingLogInterceptor extends Interceptor {
  static const _secretKeys = {
    'password', 'new_password', 'old_password', 'current_password',
    'token', 'access_token', 'refresh_token', 'api_key', 'secret',
    'authorization',
  };

  Object? _redact(Object? body) {
    if (body is Map) {
      return body.map((k, v) {
        final key = k.toString();
        if (_secretKeys.contains(key.toLowerCase())) {
          return MapEntry(key, '***');
        }
        return MapEntry(key, _redact(v));
      });
    }
    if (body is List) return body.map(_redact).toList();
    return body;
  }

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) {
    if (kDebugMode) {
      final redacted = _redact(options.data);
      debugPrint('[api] ${options.method} ${options.uri} body=$redacted');
    }
    super.onRequest(options, handler);
  }

  @override
  void onError(DioException err, ErrorInterceptorHandler handler) {
    if (kDebugMode) {
      debugPrint('[api] ✗ ${err.requestOptions.method} '
          '${err.requestOptions.uri} → ${err.response?.statusCode} ${err.message}');
    }
    super.onError(err, handler);
  }
}


class _AuthInterceptor extends Interceptor {
  final TokenReader readToken;
  final ActiveCompanyReader readCompanyId;
  _AuthInterceptor({required this.readToken, required this.readCompanyId});

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) {
    final tok = readToken();
    if (tok != null && tok.isNotEmpty) {
      options.headers['Authorization'] = 'Bearer $tok';
    }
    final cid = readCompanyId();
    // Only attach company_id when the caller hasn't overridden it AND
    // it's not one of the auth endpoints (login doesn't take one yet).
    if (cid != null &&
        !options.queryParameters.containsKey('company_id') &&
        !options.path.startsWith('/api/v1/auth/')) {
      options.queryParameters['company_id'] = cid;
    }
    super.onRequest(options, handler);
  }
}
