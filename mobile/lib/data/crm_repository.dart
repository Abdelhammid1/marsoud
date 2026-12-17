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
  Future<Map<String, dynamic>> customers({String? q, int limit = 50}) {
    return _api.getCached('customers', '/api/v1/customers', query: {
      'limit': limit,
      if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
    });
  }

  Future<Map<String, dynamic>> customer(int id) =>
      _api.getCached('customer_$id', '/api/v1/customers/$id');
}

final crmRepoProvider = Provider<CrmRepository>(
  (ref) => CrmRepository(ref.watch(apiClientProvider)),
);
