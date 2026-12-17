// MARSOUD-MOBILE-WHATSAPP-01 — WhatsApp inbox API (batch 2).
// Backed by /api/v1/whatsapp/conversations (company-isolated,
// can_access gated server-side, same inbox services as web:
// 24-hour window, approved templates, opt-out/test-mode guards).
// Every external send carries confirm:true and is only called
// after the explicit confirmation dialog in the UI; the server
// refuses a free-text reply outside the 24-hour window and
// suggests an approved template instead. AI drafts are never
// sent from here without a human approve/edit decision.
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';

class WhatsAppRepository {
  final ApiClient _api;
  WhatsAppRepository(this._api);

  Future<Map<String, dynamic>> conversations({
    String filter = 'all',
    String? q,
    int limit = 50,
    int offset = 0,
  }) async {
    final v = await _api.getCached(
        'whatsapp', '/api/v1/whatsapp/conversations', query: {
      'filter': filter,
      'limit': limit,
      'offset': offset,
      if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
    });
    return v;
  }

  Future<Map<String, dynamic>> conversation(int id) => _api.getCached(
      'whatsapp_$id', '/api/v1/whatsapp/conversations/$id');

  /// Free-text reply — server enforces the 24-hour window.
  Future<Map<String, dynamic>> reply(int conversationId,
      {required String body, bool force = false}) async {
    // MARSOUD-MOBILE-OFFLINE-01 — external sends are NEVER
    // queued offline; refused clearly without connection.
    final v = await _api.postOnlineOnly(
        '/api/v1/whatsapp/conversations/$conversationId/reply',
        body: {
          'body': body,
          if (force) 'force': true,
          // Explicit confirmation guard: the UI only reaches
          // this call after the user confirms the summary.
          'confirm': true,
        });
    return v as Map<String, dynamic>;
  }

  /// Approved template with variables — allowed outside the
  /// 24-hour window; the server refuses non-approved templates.
  Future<Map<String, dynamic>> sendTemplate(
    int conversationId, {
    required int templateId,
    required List<String> params,
    bool force = false,
  }) async {
    final v = await _api.postOnlineOnly(
        '/api/v1/whatsapp/conversations/$conversationId/send-template',
        body: {
          'template_id': templateId,
          'params': params,
          if (force) 'force': true,
          'confirm': true,
        });
    return v as Map<String, dynamic>;
  }

  /// Human approval of an AI draft, optionally edited first.
  Future<Map<String, dynamic>> approveDraft(
    int conversationId,
    int draftId, {
    String? editedBody,
  }) async {
    final v = await _api.postOnlineOnly(
        '/api/v1/whatsapp/conversations/$conversationId'
        '/drafts/$draftId/approve',
        body: {
          if (editedBody != null && editedBody.trim().isNotEmpty)
            'body': editedBody.trim(),
          'confirm': true,
        });
    return v as Map<String, dynamic>;
  }

  /// Ignore a draft — no external send.
  Future<Map<String, dynamic>> rejectDraft(
      int conversationId, int draftId) async {
    final v = await _api.post(
        '/api/v1/whatsapp/conversations/$conversationId'
        '/drafts/$draftId/reject',
        body: const <String, dynamic>{});
    return v as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> assign(
      int conversationId, int? assignedToId) async {
    final v = await _api.post(
        '/api/v1/whatsapp/conversations/$conversationId/assign',
        body: {'assigned_to_id': assignedToId});
    return v as Map<String, dynamic>;
  }

  /// Internal note — staff only, never reaches the customer.
  /// MARSOUD-MOBILE-OFFLINE-01 — low-risk: may queue offline
  /// with a server idempotency key; returns {'queued': true}
  /// when it was stored instead of sent.
  Future<Map<String, dynamic>> addNote(
          int conversationId, String body) =>
      _api.postQueueable(
        '/api/v1/whatsapp/conversations/$conversationId/notes',
        queueType: 'whatsapp_note',
        queuePayload: {
          'conversation_id': conversationId,
          'body': body,
        },
        body: {'body': body},
      );
}

final whatsappRepoProvider = Provider<WhatsAppRepository>(
  (ref) => WhatsAppRepository(ref.watch(apiClientProvider)),
);
