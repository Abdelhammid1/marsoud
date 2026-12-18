// MARSOUD-MOBILE-CONTRACTS-01 — contracts API (batch 3).
// Backed by /api/v1/contracts (company-isolated, can_access
// gated server-side, same contracts services as web: dashboard,
// responsibility, delivery gate, client reply, acceptance ->
// payment due + draft invoice, acceptance minutes). Every
// external/financial action carries confirm:true and is only
// called after the explicit confirmation dialog in the UI;
// overriding the natural flow (acceptance before delivery or
// with unmet acceptance items, delivery past the gate) also
// carries a documented guard_reason — the server refuses
// undocumented overrides.
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';

class ContractsRepository {
  final ApiClient _api;
  ContractsRepository(this._api);

  Future<Map<String, dynamic>> contracts({
    String filter = 'all',
    String? q,
    int limit = 50,
    int offset = 0,
  }) async {
    final v = await _api.getCached('contracts', '/api/v1/contracts', query: {
      'filter': filter,
      'limit': limit,
      'offset': offset,
      if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
    });
    return v;
  }

  Future<Map<String, dynamic>> contract(int id) =>
      _api.getCached('contract_$id', '/api/v1/contracts/$id');

  /// Record the client's reply on a sprint: accepted / issues
  /// (defects) / change_request. Acceptance makes linked
  /// payments due and generates their draft invoices server-side.
  Future<Map<String, dynamic>> reply(
    int contractId,
    int sprintId, {
    required String replyType,
    String? issuesText,
    int fixDays = 0,
    String? guardReason,
  }) async {
    // MARSOUD-MOBILE-OFFLINE-01 — client-reply recording
    // (acceptance makes payments due) is NEVER queued offline.
    final v = await _api.postOnlineOnly(
        '/api/v1/contracts/$contractId/sprints/$sprintId/reply',
        body: {
          'reply_type': replyType,
          if (issuesText != null && issuesText.trim().isNotEmpty)
            'issues_text': issuesText.trim(),
          if (fixDays > 0) 'fix_days': fixDays,
          if (guardReason != null && guardReason.trim().isNotEmpty)
            'guard_reason': guardReason.trim(),
          // Explicit confirmation guard: the UI only reaches
          // this call after the user confirms the summary.
          'confirm': true,
        });
    return v as Map<String, dynamic>;
  }

  /// Deliver a sprint to the client (opens the review window).
  /// The server delivery gate refuses unfinished tasks/unmet
  /// acceptance items unless force + documented reason.
  Future<Map<String, dynamic>> deliver(
    int contractId,
    int sprintId, {
    bool force = false,
    String? guardReason,
  }) async {
    // MARSOUD-MOBILE-OFFLINE-01 — sprint delivery is NEVER
    // queued offline.
    final v = await _api.postOnlineOnly(
        '/api/v1/contracts/$contractId/sprints/$sprintId/deliver',
        body: {
          if (force) 'force': true,
          if (guardReason != null && guardReason.trim().isNotEmpty)
            'guard_reason': guardReason.trim(),
          'confirm': true,
        });
    return v as Map<String, dynamic>;
  }

  /// Item 19: toggle an acceptance item and save it.
  Future<Map<String, dynamic>> toggleAcceptance(
          int contractId, int itemId, bool isMet) async =>
      (await _api.postOnlineOnly(
          '/api/v1/contracts/$contractId/acceptance/$itemId/toggle',
          body: {'is_met': isMet})) as Map<String, dynamic>;
}

final contractsRepoProvider = Provider<ContractsRepository>(
  (ref) => ContractsRepository(ref.watch(apiClientProvider)),
);
