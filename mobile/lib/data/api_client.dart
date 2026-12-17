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

class ApiException implements Exception {
  final int status;
  final String message;
  final dynamic body;
  ApiException(this.status, this.message, {this.body});
  @override
  String toString() => 'ApiException($status): $message';
}

typedef TokenReader = String? Function();
typedef ActiveCompanyReader = int? Function();
typedef UnauthorizedHook = void Function();

class ApiClient {
  final Dio _dio;
  final TokenReader _readToken;
  final ActiveCompanyReader _readCompanyId;
  final UnauthorizedHook _onUnauthorized;

  ApiClient({
    required TokenReader readToken,
    required ActiveCompanyReader readCompanyId,
    required UnauthorizedHook onUnauthorized,
  })  : _readToken = readToken,
        _readCompanyId = readCompanyId,
        _onUnauthorized = onUnauthorized,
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
  }) async {
    final form = FormData.fromMap({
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
