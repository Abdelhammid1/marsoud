// MARSOUD-MOBILE-FOUNDATION-CRM-01 — customers (CRM) read API.
// Leads already live in MobileExtrasRepository; this adds the
// company customers surface backed by /api/v1/customers.
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';

class CrmRepository {
  final ApiClient _api;
  CrmRepository(this._api);

  Future<Map<String, dynamic>> customers({String? q, int limit = 50}) {
    return _api.get('/api/v1/customers', query: {
      'limit': limit,
      if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
    }).then((v) => v as Map<String, dynamic>);
  }

  Future<Map<String, dynamic>> customer(int id) async =>
      (await _api.get('/api/v1/customers/$id')) as Map<String, dynamic>;
}

final crmRepoProvider = Provider<CrmRepository>(
  (ref) => CrmRepository(ref.watch(apiClientProvider)),
);
