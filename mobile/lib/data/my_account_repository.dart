// MARSOUD-MOBILE-FLUTTER — the /api/v1/my/* HTTP layer.
//
// Every method here returns raw Map/List — the screens interpret them.
// We intentionally don't add heavy DTOs at this stage (freezed etc.) so
// the first-cut of the app is easy to iterate on; a follow-up ticket
// (MARSOUD-MOBILE-DTOS) can generate typed models once the payloads
// have settled.
import 'package:dio/dio.dart' show CancelToken;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';

class MyAccountRepository {
  final ApiClient _api;
  MyAccountRepository(this._api);

  Future<Map<String, dynamic>> account() async =>
      _api.getCached('my_account', '/api/v1/my/account');

  Future<Map<String, dynamic>> attendance() async =>
      _api.getCached('attendance', '/api/v1/my/attendance');

  Future<Map<String, dynamic>> checkin({double? lat, double? lng}) async =>
      (await _api.post('/api/v1/my/attendance/checkin', body: {
        if (lat != null) 'lat': lat,
        if (lng != null) 'lng': lng,
      })) as Map<String, dynamic>;

  Future<Map<String, dynamic>> checkout({double? lat, double? lng}) async =>
      (await _api.post('/api/v1/my/attendance/checkout', body: {
        if (lat != null) 'lat': lat,
        if (lng != null) 'lng': lng,
      })) as Map<String, dynamic>;

  Future<void> submitLeave({
    required int leaveTypeId,
    required String startDate,
    required String endDate,
    String? reason,
  }) async {
    await _api.post('/api/v1/my/leave', body: {
      'leave_type_id': leaveTypeId,
      'start_date': startDate,
      'end_date': endDate,
      if (reason != null) 'reason': reason,
    });
  }

  Future<void> submitPermission({
    required String requestDate,
    required num hoursCount,
    String? startTime,
    String? endTime,
    String? reason,
  }) async {
    await _api.post('/api/v1/my/permission', body: {
      'request_date': requestDate,
      'hours_count': hoursCount,
      if (startTime != null) 'start_time': startTime,
      if (endTime != null) 'end_time': endTime,
      if (reason != null) 'reason': reason,
    });
  }

  Future<void> changePassword({
    required String oldPassword,
    required String newPassword,
  }) async {
    await _api.post('/api/v1/my/account/password', body: {
      'old': oldPassword,
      'new': newPassword,
    });
  }

  Future<void> submitAdvance({
    required num amount,
    String? reason,
  }) async {
    await _api.post('/api/v1/my/advance', body: {
      'amount': amount,
      if (reason != null) 'reason': reason,
    });
  }

  // ─── Daily reports ─────────────────────────────────────────────
  Future<Map<String, dynamic>> dailyReports() async =>
      _api.getCached('daily_reports', '/api/v1/my/daily-reports');

  Future<Map<String, dynamic>> dailyReport(int id) async =>
      _api.getCached('daily_report_$id', '/api/v1/my/daily-reports/$id');

  Future<Map<String, dynamic>> submitDailyReport(int id,
          {String? notes}) async =>
      (await _api.post('/api/v1/my/daily-reports/$id/submit',
          body: {
            'confirm': true,
            if (notes != null) 'employee_notes': notes,
          })) as Map<String, dynamic>;

  Future<Map<String, dynamic>> saveDailyReportNotes(
          int id, String notes) async =>
      (await _api.post('/api/v1/my/daily-reports/$id/notes',
          body: {'employee_notes': notes}))
          as Map<String, dynamic>;

  // ─── My archive ────────────────────────────────────────────────
  Future<Map<String, dynamic>> archive() async =>
      _api.getCached('archive', '/api/v1/my/archive');

  Future<Map<String, dynamic>> restoreArchived(int taskId) async =>
      (await _api.post('/api/v1/my/archive/$taskId/restore')
          as Map<String, dynamic>?) ??
      const {};

  // ─── Cash custody ──────────────────────────────────────────────
  Future<Map<String, dynamic>> custody() async =>
      _api.getCached('custody', '/api/v1/my/custody');

  Future<Map<String, dynamic>> requestCustody({
    required num amount,
    required String purpose,
    String? neededByDate,
  }) async =>
      (await _api.post('/api/v1/my/custody/request', body: {
        'amount': amount,
        'purpose': purpose,
        if (neededByDate != null) 'needed_by_date': neededByDate,
      })) as Map<String, dynamic>;

  // MARSOUD-MOBILE-UX18-01 (item 9) — settle my custody from
  // mobile: detail + lines + expense accounts, add a line
  // (confirm-guarded), attach the receipt photo.
  Future<Map<String, dynamic>> custodyDetail(int custodyId) async =>
      _api.getCached('custody_$custodyId', '/api/v1/my/custody/$custodyId');

  Future<Map<String, dynamic>> addCustodySettlementLine(
    int custodyId, {
    required num amount,
    required int expenseAccountId,
    String? receiptNote,
  }) async =>
      (await _api.post(
        '/api/v1/my/custody/$custodyId/settlement-lines',
        body: {
          'amount': amount,
          'expense_account_id': expenseAccountId,
          if (receiptNote != null && receiptNote.isNotEmpty)
            'receipt_note': receiptNote,
          'confirm': true,
        },
      )) as Map<String, dynamic>;

  Future<Map<String, dynamic>> uploadCustodyReceipt(
    int custodyId,
    int lineId, {
    required String filePath,
    required String filename,
  }) async =>
      (await _api.postFile(
        '/api/v1/my/custody/$custodyId/settlement-lines/'
        '$lineId/receipt',
        field: 'file',
        filePath: filePath,
        filename: filename,
      )) as Map<String, dynamic>;

  // ─── Item custody ──────────────────────────────────────────────
  Future<Map<String, dynamic>> items() async =>
      _api.getCached('items', '/api/v1/my/items');

  Future<void> requestItem({
    required int itemId,
    required String purpose,
  }) async {
    await _api.post('/api/v1/my/items/request', body: {
      'item_id': itemId,
      'purpose': purpose,
    });
  }

  // ─── Activity log ──────────────────────────────────────────────
  Future<Map<String, dynamic>> activity() async =>
      _api.getCached('activity', '/api/v1/my/activity');

  // ─── Files (my own uploads) ────────────────────────────────────
  Future<Map<String, dynamic>> files() async =>
      _api.getCached('files', '/api/v1/misc/files');

  // ─── Support tickets ───────────────────────────────────────────
  Future<Map<String, dynamic>> supportTickets() async =>
      _api.getCached('support', '/api/v1/misc/support/tickets');

  Future<Map<String, dynamic>> supportTicket(int id) async =>
      _api.getCached('support_$id', '/api/v1/misc/support/tickets/$id');

  Future<Map<String, dynamic>> createSupportTicket({
    required String title,
    required String description,
    String priority = 'MEDIUM',
  }) async =>
      (await _api.post('/api/v1/misc/support/tickets', body: {
        'title': title,
        'description': description,
        'priority': priority,
      })) as Map<String, dynamic>;

  Future<Map<String, dynamic>> supportComment({
    required int ticketId,
    required String content,
  }) async =>
      (await _api.post(
        '/api/v1/misc/support/tickets/$ticketId/comments',
        body: {'content': content},
      )) as Map<String, dynamic>;

  // ─── Tasks + projects (existing /api/v1/* endpoints) ──────────
  Future<Map<String, dynamic>> myTasks({
    String? status,
    bool includeArchived = false,
    int limit = 50,
    int offset = 0,
    String? q,
  }) =>
      // MARSOUD-MOBILE-OFFLINE-01 — cached read (home + tasks).
      // MARSOUD-MOBILE-UX18-01 — q + offset (items 2+4).
      _api.getCached('tasks', '/api/v1/me/tasks', query: {
        if (status != null) 'status': status,
        if (includeArchived) 'include_archived': 1,
        if (q != null && q.trim().isNotEmpty) 'q': q.trim(),
        'limit': limit,
        'offset': offset,
      });

  /// MARSOUD-MOBILE-UX18-01 (item 3) — «يومي» one endpoint.
  Future<Map<String, dynamic>> myDay() =>
      _api.getCached('my_day', '/api/v1/me/my-day');

  /// MERGE INTEGRATION (2026-12-18, plan د2/ب3) — aggregated
  /// home: me/badges + my_day + meetings_week + change cursor
  /// in ONE round trip. Cached as the 'home' surface for
  /// instant SWR paint; the dashboard falls back to myDay() +
  /// meetings when an older server has no /home yet.
  Future<Map<String, dynamic>> home() =>
      _api.getCached('home', '/api/v1/home');

  /// MARSOUD-MOBILE-UX18-01 (item 2) — grouped global search.
  Future<Map<String, dynamic>> globalSearch(String q,
          {CancelToken? cancelToken}) async =>
      (await _api.get('/api/v1/search',
              query: {'q': q}, cancelToken: cancelToken))
          as Map<String, dynamic>;

  Future<Map<String, dynamic>> taskDetail(int id, {int? companyId}) =>
      _api.getCached(
        'task_$id',
        '/api/v1/tasks/$id',
        query: {
          if (companyId != null) 'company_id': companyId,
        },
        cacheCompanyId: companyId,
      );

  /// MARSOUD-MOBILE-OFFLINE-01 — low-risk: may queue offline
  /// (latest queued status per task wins; server idempotency
  /// key prevents duplicate execution). Returns
  /// {'queued': true} when stored instead of sent.
  Future<Map<String, dynamic>> setTaskStatus(
    int id,
    String status, {
    int? companyId,
  }) =>
      _api.postQueueable(
        '/api/v1/tasks/$id/status',
        queueType: 'task_status',
        queuePayload: {
          'task_id': id,
          'status': status,
          if (companyId != null) 'company_id': companyId,
        },
        body: {'status': status},
        query: {
          if (companyId != null) 'company_id': companyId,
        },
        queueCompanyId: companyId,
      );

  /// MARSOUD-MOBILE-OFFLINE-01 — internal comment, low-risk:
  /// may queue offline with a server idempotency key.
  Future<Map<String, dynamic>> addTaskComment(
    int id,
    String content, {
    int? companyId,
  }) =>
      _api.postQueueable(
        '/api/v1/tasks/$id/comments',
        queueType: 'task_comment',
        queuePayload: {
          'task_id': id,
          'content': content,
          if (companyId != null) 'company_id': companyId,
        },
        body: {'content': content},
        query: {
          if (companyId != null) 'company_id': companyId,
        },
        queueCompanyId: companyId,
      );

  Future<Map<String, dynamic>> projects(
          {String? q, int limit = 50, int offset = 0}) async =>
      _api.getCached('projects', '/api/v1/projects', query: {
        if (q != null && q.isNotEmpty) 'q': q,
        'limit': limit,
        'offset': offset,
      });

  Future<Map<String, dynamic>> projectDetail(int id) async =>
      _api.getCached('project_$id', '/api/v1/projects/$id');

  Future<Map<String, dynamic>> projectTasks(int id,
      {bool assignedToMe = true}) async =>
      _api.getCached('project_tasks_$id', '/api/v1/projects/$id/tasks',
          query: {'assigned_to_me': assignedToMe.toString()});

  // MARSOUD-MOBILE-TASK-CREATE-01 (2026-09-17) — new endpoints
  // backing the create-task screen: list every assignable user
  // in the active tenant + POST a new task.  Both live on the
  // shared /api/v1/ blueprint (see app/routes/api_v1.py).
  Future<Map<String, dynamic>> companyUsers() async =>
      _api.getCached('company_users', '/api/v1/company/users');

  Future<Map<String, dynamic>> createTask({
    required String title,
    required List<int> assigneeIds,
    String? description,
    int? projectId,
    int? milestoneId,
    String priority = 'MEDIUM',
    String? deadline,       // ISO date, YYYY-MM-DD
    String? notes,
    int? parentTaskId,
    String scheduleMode = 'NONE',
    String? scheduleStartDate,
    String? scheduleEndDate,
    String? scheduleTime,
    List<int> scheduleExcludeWeekdays = const [],
    List<String> scheduleExcludeDates = const [],
  }) async =>
      (await _api.post('/api/v1/tasks', body: {
        'title': title,
        'assignee_ids': assigneeIds,
        if (description != null && description.isNotEmpty)
          'description': description,
        if (projectId != null) 'project_id': projectId,
        if (milestoneId != null) 'milestone_id': milestoneId,
        'priority': priority,
        if (deadline != null && deadline.isNotEmpty)
          'deadline': deadline,
        if (notes != null && notes.isNotEmpty) 'notes': notes,
        if (parentTaskId != null) 'parent_task_id': parentTaskId,
        if (scheduleMode != 'NONE') ...{
          'schedule_mode': scheduleMode,
          if (scheduleStartDate != null)
            'schedule_start_date': scheduleStartDate,
          if (scheduleEndDate != null)
            'schedule_end_date': scheduleEndDate,
          if (scheduleTime != null && scheduleTime.isNotEmpty)
            'schedule_time': scheduleTime,
          if (scheduleExcludeWeekdays.isNotEmpty)
            'schedule_exclude_weekdays': scheduleExcludeWeekdays,
          if (scheduleExcludeDates.isNotEmpty)
            'schedule_exclude_dates': scheduleExcludeDates,
        },
      })) as Map<String, dynamic>;

  // MARSOUD-MOBILE-TRIAL-FIXES-01 (item 11) — web task-form parity.
  Future<Map<String, dynamic>> taskCreateOptions() async =>
      _api.getCached('task_options', '/api/v1/tasks/create-options');

  Future<Map<String, dynamic>> quickCreateProject(
          Map<String, dynamic> body) async =>
      (await _api.postOnlineOnly('/api/v1/tasks/quick-project',
          body: body)) as Map<String, dynamic>;

  Future<Map<String, dynamic>> quickCreateMilestone(
          Map<String, dynamic> body) async =>
      (await _api.postOnlineOnly('/api/v1/tasks/quick-milestone',
          body: body)) as Map<String, dynamic>;

  Future<Map<String, dynamic>> uploadTaskAttachment(
    int taskId, {
    required String filePath,
    String? filename,
  }) async =>
      (await _api.postFile(
        '/api/v1/tasks/$taskId/attachments',
        field: 'file',
        filePath: filePath,
        filename: filename,
      )) as Map<String, dynamic>;

  Future<Map<String, dynamic>> saveTaskTemplate(
    int taskId, {
    String? name,
    int? companyId,
  }) async =>
      (await _api.postOnlineOnly(
        '/api/v1/tasks/$taskId/save-template',
        query: {
          if (companyId != null) 'company_id': companyId,
        },
        body: {
          if (name != null && name.trim().isNotEmpty)
            'name': name.trim(),
        },
      )) as Map<String, dynamic>;

  Future<Map<String, dynamic>> deleteTaskTemplate(
          int templateId) async =>
      (await _api.delete('/api/v1/tasks/templates/$templateId',
          body: {'confirm': true})) as Map<String, dynamic>;

  // ─── Notifications ─────────────────────────────────────────────
  Future<Map<String, dynamic>> notifications(
          {int limit = 50, bool unreadOnly = false}) =>
      // ب2: safe surface, SWR-cached like the other lists.
      _api.getCached('notifications', '/api/v1/notifications',
          query: {
            'limit': limit,
            if (unreadOnly) 'unread_only': 1,
          });

  Future<int> unreadCount() async {
    final r = await _api.get('/api/v1/notifications/unread-count')
        as Map<String, dynamic>;
    return (r['count'] as num).toInt();
  }

  Future<void> markRead(int notifId) async {
    await _api.post('/api/v1/notifications/$notifId/read');
  }

  /// Item 13 — «تحديد الكل كمقروء».
  Future<void> markAllRead() async {
    await _api.post('/api/v1/notifications/read-all');
  }

  /// Item 18 — «طلباتي وحالتها» + leave balances.
  Future<Map<String, dynamic>> myRequests() async =>
      _api.getCached('requests', '/api/v1/my/requests');

  Future<Map<String, dynamic>> cancelMyRequest(
          String type, int id) async =>
      (await _api.postOnlineOnly(
          '/api/v1/my/requests/$type/$id/cancel',
          body: {'confirm': true})) as Map<String, dynamic>;
}

final myAccountRepoProvider = Provider<MyAccountRepository>((ref) {
  return MyAccountRepository(ref.watch(apiClientProvider));
});
