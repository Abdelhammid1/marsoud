// MARSOUD-MOBILE-TKT-01 (2026-08-18) — HTTP layer for the three
// mobile-only endpoints: Leads / Meetings / Schedules. Mirrors
// the shape of `MyAccountRepository` — raw Map/List returns;
// screens interpret.
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';

class MobileExtrasRepository {
  final ApiClient _api;
  MobileExtrasRepository(this._api);

  // ─── Leads ────────────────────────────────────────────────
  Future<Map<String, dynamic>> leads(
      {String? status, String? q, int limit = 50, int offset = 0}) {
    // MARSOUD-MOBILE-OFFLINE-01 — cached read; the status filter
    // goes through query so it joins the cache signature (a
    // filtered list never serves as the unfiltered one offline).
    return _api.getCached('leads', '/api/v1/my/leads', query: {
      if (status != null && status.isNotEmpty) 'status': status,
      if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
      'limit': limit,
      'offset': offset,
    });
  }

  Future<Map<String, dynamic>> leadStages() =>
      _api.getCached('lead_stages', '/api/v1/my/leads/stages');

  Future<Map<String, dynamic>> leadDetail(int leadId) =>
      _api.getCached('lead_$leadId', '/api/v1/my/leads/$leadId');

  Future<Map<String, dynamic>> changeLeadStatus(int leadId, {
    required String newStatus,
    String? note,
    String? lostReason,
  }) async =>
      (await _api.post('/api/v1/my/leads/$leadId/status', body: {
        'new_status': newStatus,
        if (note != null) 'note': note,
        if (lostReason != null) 'lost_reason': lostReason,
      })) as Map<String, dynamic>;

  // MARSOUD-MOBILE-LEAD-CREATE-01 (2026-09-03) — sales reps can
  // add a new prospect straight from the phone. Server maps this
  // to the same web-side "leads.new" pipeline (per-company
  // number, creation LeadStatusEvent, auto primary Contact) so
  // the lead is indistinguishable from one added on desktop.
  Future<Map<String, dynamic>> createLead({
    required String clientName,
    required String phone,
    required String serviceNeeded,
    String? email,
    String? notes,
    String? requestDescription,
    String? salesActionRequired,
    int? assignedToId,
    double? expectedValue,
    String? leadType,
    String? source,
    String? whatsappUsername,
    List<String>? systemsNeeded,
    String? industry,
    String? ideaStage,
    String? meetingNotes,
    int? campaignId,
    bool dupOk = false,
    String? nextMeeting,
  }) async =>
      (await _api.post('/api/v1/my/leads', body: {
        'client_name': clientName,
        'phone': phone,
        'service_needed': serviceNeeded,
        if (email != null && email.isNotEmpty) 'email': email,
        if (notes != null && notes.isNotEmpty) 'notes': notes,
        if (requestDescription != null && requestDescription.isNotEmpty)
          'request_description': requestDescription,
        if (salesActionRequired != null && salesActionRequired.isNotEmpty)
          'sales_action_required': salesActionRequired,
        if (assignedToId != null) 'assigned_to_id': assignedToId,
        if (expectedValue != null) 'expected_value': expectedValue,
        if (leadType != null && leadType.isNotEmpty)
          'lead_type': leadType,
        if (source != null && source.isNotEmpty) 'source': source,
        if (whatsappUsername != null && whatsappUsername.isNotEmpty)
          'whatsapp_username': whatsappUsername,
        if (systemsNeeded != null && systemsNeeded.isNotEmpty)
          'systems_needed': systemsNeeded,
        if (industry != null && industry.isNotEmpty)
          'industry': industry,
        if (ideaStage != null && ideaStage.isNotEmpty)
          'idea_stage': ideaStage,
        if (meetingNotes != null && meetingNotes.isNotEmpty)
          'meeting_notes': meetingNotes,
        if (campaignId != null) 'campaign_id': campaignId,
        if (dupOk) 'dup_ok': true,
        if (nextMeeting != null && nextMeeting.isNotEmpty)
          'next_meeting': nextMeeting,
      })) as Map<String, dynamic>;

  Future<Map<String, dynamic>> addLeadActivity(int leadId, {
    required String type,
    String? subject,
    String? body,
    String? activityDate,
    String? followUpDate,
    String? outcome,
  }) async =>
      (await _api.post('/api/v1/my/leads/$leadId/activities', body: {
        'type': type,
        if (subject != null) 'subject': subject,
        if (body != null) 'body': body,
        if (outcome != null && outcome.isNotEmpty)
          'outcome': outcome,
        if (activityDate != null) 'activity_date': activityDate,
        if (followUpDate != null) 'follow_up_date': followUpDate,
      })) as Map<String, dynamic>;

  /// MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) — attach a
  /// photo/PDF/doc to an existing activity. Reuses the backend's
  /// generic Document store; caller can attach multiple files by
  /// calling once per file.
  Future<Map<String, dynamic>> uploadActivityAttachment(
    int leadId,
    int activityId, {
    required String filePath,
    String? filename,
  }) async =>
      (await _api.postFile(
        '/api/v1/my/leads/$leadId/activities/$activityId/attachments',
        field: 'file',
        filePath: filePath,
        filename: filename,
      )) as Map<String, dynamic>;

  // MARSOUD-MOBILE-TRIAL-FIXES-01 (items 9+12) — web lead-page
  // actions parity.
  // ب2/ب3: options/actions are safe SWR surfaces; options
  // change rarely and are invalidated on lead writes.
  Future<Map<String, dynamic>> leadOptions() =>
      _api.getCached('lead_options', '/api/v1/my/leads/options');

  Future<Map<String, dynamic>> leadActions(int leadId) =>
      _api.getCached(
          'lead_actions_$leadId', '/api/v1/my/leads/$leadId/actions');

  Future<Map<String, dynamic>> leadWhatsappClick(int leadId,
          {String? waText, String? waKind}) async =>
      (await _api.post('/api/v1/my/leads/$leadId/whatsapp-click',
          body: {
            if (waText != null) 'wa_text': waText,
            if (waKind != null) 'wa_kind': waKind,
          })) as Map<String, dynamic>;

  Future<Map<String, dynamic>> leadFollowup(int leadId,
          {int? days, String? date}) async =>
      (await _api.post('/api/v1/my/leads/$leadId/followup', body: {
        if (days != null) 'days': days,
        if (date != null) 'follow_up_date': date,
      })) as Map<String, dynamic>;

  Future<Map<String, dynamic>> updateLead(
          int leadId, Map<String, dynamic> body) async =>
      (await _api.put('/api/v1/my/leads/$leadId', body: body))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> deleteLead(int leadId) async =>
      (await _api.delete('/api/v1/my/leads/$leadId',
          body: {'confirm': true})) as Map<String, dynamic>;

  Future<Map<String, dynamic>> addLeadComment(
          int leadId, String content) async =>
      (await _api.post('/api/v1/my/leads/$leadId/comments',
          body: {'content': content})) as Map<String, dynamic>;

  Future<Map<String, dynamic>> addLeadContact(
          int leadId, Map<String, dynamic> body) async =>
      (await _api.post('/api/v1/my/leads/$leadId/contacts',
          body: body)) as Map<String, dynamic>;

  Future<Map<String, dynamic>> deleteLeadContact(
          int leadId, int contactId) async =>
      (await _api.delete(
          '/api/v1/my/leads/$leadId/contacts/$contactId'))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> convertLead(
          int leadId, Map<String, dynamic> body) async =>
      (await _api.postOnlineOnly('/api/v1/my/leads/$leadId/convert',
          body: {...body, 'confirm': true}))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> uploadLeadFile(
    int leadId,
    String kind, {
    required String filePath,
    String? filename,
    String? status,
    String? amount,
    String? note,
  }) async =>
      (await _api.postFile(
        '/api/v1/my/leads/$leadId/files/$kind',
        field: 'file',
        filePath: filePath,
        filename: filename,
        fields: {
          if (status != null && status.isNotEmpty) 'status': status,
          if (amount != null && amount.trim().isNotEmpty)
            'amount': amount.trim(),
          if (note != null && note.trim().isNotEmpty)
            'note': note.trim(),
        },
      )) as Map<String, dynamic>;

  Future<Map<String, dynamic>> updateLeadFile(
          int leadId, int docId, Map<String, dynamic> body) async =>
      (await _api.put('/api/v1/my/leads/$leadId/files/$docId',
          body: body)) as Map<String, dynamic>;

  Future<Map<String, dynamic>> scheduleLeadWhatsappFollowup(
          int leadId, Map<String, dynamic> body) async =>
      (await _api.postOnlineOnly(
        '/api/v1/my/leads/$leadId/whatsapp-followups',
        body: {...body, 'confirm': true},
      )) as Map<String, dynamic>;

  Future<Map<String, dynamic>> cancelLeadWhatsappFollowup(
          int leadId, int followupId) async =>
      (await _api.postOnlineOnly(
        '/api/v1/my/leads/$leadId/whatsapp-followups/$followupId/cancel',
        body: {'confirm': true},
      )) as Map<String, dynamic>;

  Future<Map<String, dynamic>> linkLeadCustomer(
          int leadId, int? customerId) async =>
      (await _api.post('/api/v1/my/leads/$leadId/link-customer',
          body: {'customer_id': customerId}))
          as Map<String, dynamic>;

  // ─── Meetings ─────────────────────────────────────────────
  Future<Map<String, dynamic>> meetings({int days = 30}) =>
      _api.getCached('home_meetings', '/api/v1/my/meetings',
          query: {'days': days});

  Future<Map<String, dynamic>> createMeeting({
    required String title,
    required String startsAt,
    String? endsAt,
    String? location,
    String? notes,
    int? leadId,
  }) async =>
      (await _api.post('/api/v1/my/meetings', body: {
        'title': title,
        'starts_at': startsAt,
        if (endsAt != null) 'ends_at': endsAt,
        if (location != null) 'location': location,
        if (notes != null) 'notes': notes,
        if (leadId != null) 'lead_id': leadId,
      })) as Map<String, dynamic>;

  // MARSOUD-MOBILE-UX18-01 (item 9) — live meeting cards.
  Future<Map<String, dynamic>> updateMeeting(
    int meetingId, {
    required String title,
    required String startsAt,
    String? location,
    String? description,
  }) async =>
      (await _api.patch('/api/v1/my/meetings/$meetingId', body: {
        'title': title,
        'starts_at': startsAt,
        'location': location ?? '',
        'description': description ?? '',
      })) as Map<String, dynamic>;

  Future<Map<String, dynamic>> cancelMeeting(int meetingId) async =>
      (await _api.post('/api/v1/my/meetings/$meetingId/cancel',
          body: {'confirm': true})) as Map<String, dynamic>;

  // ─── Schedules ────────────────────────────────────────────
  Future<Map<String, dynamic>> schedules() =>
      _api.getCached('schedule', '/api/v1/my/schedules');

  Future<Map<String, dynamic>> scheduleDetail(int scheduleId) =>
      _api.getCached(
          'schedule_$scheduleId', '/api/v1/my/schedules/$scheduleId');

  // MARSOUD-MOBILE-UX18-01 (item 9) — pause/resume a schedule.
  Future<Map<String, dynamic>> toggleSchedule(int scheduleId) async =>
      (await _api.post('/api/v1/my/schedules/$scheduleId/toggle',
          body: {'confirm': true})) as Map<String, dynamic>;
}

final mobileExtrasRepoProvider =
    Provider<MobileExtrasRepository>((ref) {
  return MobileExtrasRepository(ref.watch(apiClientProvider));
});
