// MARSOUD-MOBILE-APPROVALS-REPORTS-01 — manager approvals +
// basic reports API (batch 4). Backed by /api/v1/approvals and
// /api/v1/reports/* (company-isolated, can_access gated per type/
// section server-side, same web services as the browser: leave,
// late-permission, advances, cash/item custody, purchase orders;
// reports/income/aging/cashflow-forecast services). Every
// decision carries confirm:true and is only called after the
// explicit confirmation dialog in the UI; rejection also carries
// the documented reason the server requires.
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';

class ApprovalsReportsRepository {
  final ApiClient _api;
  ApprovalsReportsRepository(this._api);

  Future<Map<String, dynamic>> approvals({
    String type = 'all',
    String state = 'pending',
    String? q,
    int limit = 50,
    int offset = 0,
  }) async {
    final v = await _api.getCached('approvals', '/api/v1/approvals', query: {
      'type': type,
      'state': state,
      'limit': limit,
      'offset': offset,
      if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
    });
    return v as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> approval(String type, int id) async =>
      (await _api.get('/api/v1/approvals/$type/$id'))
          as Map<String, dynamic>;

  /// Approve or reject one pending request. [reason] is mandatory
  /// on reject (server refuses without it). Advance approvals may
  /// carry [months]/[paymentMethodId]; cash-custody approvals an
  /// optional approved [amount] override + payment method; item
  /// custody the handover condition — all mirroring the web forms.
  Future<Map<String, dynamic>> decide(
    String type,
    int id, {
    required String decision,
    String? reason,
    int? months,
    int? paymentMethodId,
    double? amount,
    String? conditionAtHandover,
  }) async {
    // MARSOUD-MOBILE-OFFLINE-01 — manager approvals (financial
    // and HR decisions) are NEVER queued offline.
    final v = await _api.postOnlineOnly(
        '/api/v1/approvals/$type/$id/decision',
        body: {
          'decision': decision,
          if (reason != null && reason.trim().isNotEmpty)
            'reason': reason.trim(),
          if (months != null) 'months': months,
          if (paymentMethodId != null)
            'payment_method_id': paymentMethodId,
          if (amount != null) 'amount': amount,
          if (conditionAtHandover != null &&
              conditionAtHandover.trim().isNotEmpty)
            'condition_at_handover': conditionAtHandover.trim(),
          // Explicit confirmation guard: the UI only reaches
          // this call after the user confirms the summary.
          'confirm': true,
        });
    return v as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> reportsSummary({
    String period = 'month',
    String? from,
    String? to,
  }) async {
    final v = await _api.get('/api/v1/reports/summary', query: {
      'period': period,
      if (from != null) 'from': from,
      if (to != null) 'to': to,
    });
    return v as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> reportItems(
    String section, {
    String period = 'month',
    String? kind,
    String? from,
    String? to,
    int limit = 50,
    int offset = 0,
  }) async {
    final v =
        await _api.get('/api/v1/reports/$section/items', query: {
      'period': period,
      'limit': limit,
      'offset': offset,
      if (kind != null && kind.isNotEmpty) 'kind': kind,
      if (from != null) 'from': from,
      if (to != null) 'to': to,
    });
    return v as Map<String, dynamic>;
  }
}

final approvalsReportsRepoProvider =
    Provider<ApprovalsReportsRepository>(
  (ref) => ApprovalsReportsRepository(ref.watch(apiClientProvider)),
);
