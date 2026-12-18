// MARSOUD-MOBILE-FOUNDATION-CRM-01 — customers (CRM) read API.
// Leads already live in MobileExtrasRepository; this adds the
// company customers surface backed by /api/v1/customers.
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';

class CrmRepository {
  final ApiClient _api;
  CrmRepository(this._api);

  // MARSOUD-MOBILE-OFFLINE-01 — cached reads (user+company
  // isolated, 24h, network-failure fallback only).
  Future<Map<String, dynamic>> customers(
      {String? q, int limit = 50, int offset = 0}) {
    return _api.getCached('customers', '/api/v1/customers', query: {
      'limit': limit,
      'offset': offset,
      if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
    });
  }

  Future<Map<String, dynamic>> customer(int id) =>
      _api.getCached('customer_$id', '/api/v1/customers/$id');

  // MARSOUD-MOBILE-TRIAL-FIXES-01 (items 16+23) — create/edit/delete
  // with the same web permissions server-side; delete is
  // confirm-guarded and deactivates when history exists.
  Future<Map<String, dynamic>> customerOptions() async =>
      (await _api.get('/api/v1/customers/options'))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> createCustomer(
          Map<String, dynamic> body) async =>
      (await _api.postOnlineOnly('/api/v1/customers', body: body))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> updateCustomer(
          int id, Map<String, dynamic> body) async =>
      (await _api.put('/api/v1/customers/$id', body: body))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> deleteCustomer(int id) async =>
      (await _api.delete('/api/v1/customers/$id',
          body: {'confirm': true})) as Map<String, dynamic>;
}

final crmRepoProvider = Provider<CrmRepository>(
  (ref) => CrmRepository(ref.watch(apiClientProvider)),
);
