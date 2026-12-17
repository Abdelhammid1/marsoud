// MARSOUD-MOBILE-AGENTS-01 — the three distinct Marsoud agents
// (batch 5): فهيم أفندي the accountant, عبدالغفور البرعي the
// analyst, ابن الشركة the guide. Backed by /api/v1/agents*
// (company-isolated, can_access gated per agent server-side,
// same web agent machinery: conversations, token quota, pending
// write proposals with daily cap). A proposed financial/external
// action is NEVER executed by chat: executeProposal is only
// called after the explicit confirmation dialog and always
// carries confirm:true — the server refuses without it.
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';

class AgentsRepository {
  final ApiClient _api;
  AgentsRepository(this._api);

  Future<Map<String, dynamic>> agents() async =>
      (await _api.get('/api/v1/agents')) as Map<String, dynamic>;

  Future<Map<String, dynamic>> conversations(String key) async =>
      (await _api.get('/api/v1/agents/$key/conversations'))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> newConversation(String key) async =>
      (await _api.post('/api/v1/agents/$key/conversations'))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> conversation(
          String key, String conversationId) async =>
      (await _api.get(
              '/api/v1/agents/$key/conversations/$conversationId'))
          as Map<String, dynamic>;

  /// Send one chat turn. Agent turns run tools server-side and
  /// can take a while, so this call gets a longer receive
  /// timeout than ordinary API reads.
  Future<Map<String, dynamic>> chat(
    String key,
    String message, {
    String? conversationId,
    String? currentPath,
  }) async {
    // MARSOUD-MOBILE-OFFLINE-01 — agent chat and proposal
    // execution are NEVER queued offline.
    final v = await _api.postOnlineOnly(
      '/api/v1/agents/$key/chat',
      body: {
        'message': message,
        if (conversationId != null)
          'conversation_id': conversationId,
        if (currentPath != null && currentPath.isNotEmpty)
          'current_path': currentPath,
      },
      receiveTimeout: const Duration(seconds: 120),
    );
    return v as Map<String, dynamic>;
  }

  /// Execute a pending proposal — only after the user confirms
  /// the summary dialog. Server also requires agent.write and
  /// enforces the daily write cap + 24h expiry.
  Future<Map<String, dynamic>> executeProposal(
      String key, String proposalId) async {
    final v = await _api.postOnlineOnly(
      '/api/v1/agents/$key/proposals/$proposalId/execute',
      body: {'confirm': true},
    );
    return v as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> cancelProposal(
      String key, String proposalId) async {
    final v = await _api.post(
        '/api/v1/agents/$key/proposals/$proposalId/cancel');
    return v as Map<String, dynamic>;
  }

  /// Hide/restore the floating «ابن الشركة» button — same
  /// per-user server preference as web.
  Future<Map<String, dynamic>> guideFabPreference(
      bool hidden) async {
    final v = await _api.post('/api/v1/agents/guide/fab-preference',
        body: {'hidden': hidden});
    return v as Map<String, dynamic>;
  }
}

final agentsRepoProvider = Provider<AgentsRepository>(
  (ref) => AgentsRepository(ref.watch(apiClientProvider)),
);
