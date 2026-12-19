// MARSOUD-PLAY-REAL-SCREENS-01 (2026-12-19) — store screenshot
// capture harness. Renders the REAL app screens (real router,
// real HomeShell, real theme) with demo data injected at the
// ApiClient boundary, in the exact payload shapes the backend
// returns (app/routes/api_v1.py). Nothing here invents a screen,
// a feature or a number the app does not have; the only invented
// things are the demo rows themselves, clearly fictional.
//
// Run (from mobile/): copy this file to test/ then
//   CAPTURE_DIR=/tmp/caps flutter test test/store_screenshots_test.dart
// It writes one PNG per route into CAPTURE_DIR.
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:marsoud/app/router.dart';
import 'package:marsoud/app/theme.dart';
import 'package:marsoud/data/api_client.dart';
import 'package:marsoud/data/auth_state.dart';
import 'package:marsoud/data/realtime.dart' show ChangesResult;

String _iso(DateTime d) => d.toUtc().toIso8601String();
String _date(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

final _now = DateTime.now();
DateTime _days(int n) => _now.add(Duration(days: n));

Map<String, dynamic> _me() => {
      'user': {'id': 7, 'name': 'سارة محمد', 'email': 'sara@demo.example'},
      'company': {'id': 8, 'name': 'شركة النور للتجارة', 'base_currency': 'SAR'},
      'role': 'owner',
      'permissions': <String>[],
      'access': {
        for (final k in [
          'customers', 'leads', 'whatsapp', 'contracts', 'invoices',
          'projects', 'tasks', 'treasury', 'inventory', 'hr', 'settings',
          'approvals', 'agents', 'reports',
        ])
          k: {'allowed': true, 'reason': null},
      },
      'badges': {'notifications': 3, 'approvals': 4, 'whatsapp': 2},
      'subscription': {'plan_name_ar': 'النمو', 'status': 'active'},
    };

Map<String, dynamic> _home() => {
      'me': _me(),
      'badges': {'notifications': 3, 'approvals': 4, 'whatsapp': 2},
      'my_day': {
        'date': _date(_now),
        'total_attention': 9,
        'sections': [
          {
            'key': 'overdue_tasks', 'label_ar': 'مهام متأخرة', 'count': 2,
            'route': '/tasks',
            'items': [
              {'id': 11, 'title': 'مراجعة عرض سعر عميل', 'subtitle': 'مشروع المتجر الإلكتروني', 'deadline': _date(_days(-2)), 'days_overdue': 2, 'route': '/tasks/11'},
              {'id': 12, 'title': 'تجهيز تقرير المبيعات', 'subtitle': null, 'deadline': _date(_days(-1)), 'days_overdue': 1, 'route': '/tasks/12'},
            ],
          },
          {
            'key': 'due_today_tasks', 'label_ar': 'مهام مستحقة اليوم', 'count': 3,
            'route': '/tasks',
            'items': [
              {'id': 13, 'title': 'اجتماع متابعة مع فريق المبيعات', 'subtitle': null, 'deadline': _date(_now), 'days_overdue': 0, 'route': '/tasks/13'},
            ],
          },
          {
            'key': 'followups_missed', 'label_ar': 'متابعات فاتت', 'count': 1,
            'route': '/leads',
            'items': [
              {'id': 21, 'title': 'مؤسسة الأفق', 'subtitle': 'تفاوض', 'next_meeting': _iso(_days(-1)), 'route': '/leads/21'},
            ],
          },
          {
            'key': 'followups_today', 'label_ar': 'متابعات اليوم', 'count': 2,
            'route': '/leads',
            'items': [
              {'id': 22, 'title': 'شركة الريان', 'subtitle': 'أُرسل العرض', 'next_meeting': _iso(_now.add(const Duration(hours: 3))), 'route': '/leads/22'},
            ],
          },
          {
            'key': 'approvals_waiting', 'label_ar': 'موافقات تنتظرك', 'count': 4,
            'route': '/approvals',
            'items': [
              {'type': 'leave', 'id': 31, 'title': 'إجازة أحمد علي', 'subtitle': 'طلب إجازة', 'created_at': _iso(_days(-1)), 'route': '/approvals/leave/31'},
            ],
          },
        ],
      },
      'meetings_week': [
        {'id': 41, 'source': 'calendar_event', 'title': 'اجتماع فريق المبيعات الأسبوعي', 'starts_at': _iso(_days(1).add(const Duration(hours: 2))), 'ends_at': null, 'location': null, 'lead_id': null},
        {'id': 42, 'source': 'lead_activity', 'title': 'اجتماع مع عميل محتمل', 'starts_at': _iso(_days(2)), 'ends_at': null, 'location': null, 'lead_id': 22},
      ],
      'change_feed_enabled': false,
      'change_cursor': null,
      'server_time': _iso(_now),
    };

Map<String, dynamic> _whatsapp() => {
      'count': 4, 'total': 4, 'limit': 50, 'offset': 0, 'filter': 'all',
      'filter_counts': {'all': 4, 'unread': 2, 'mine': 2, 'unanswered': 2, 'window_expired': 1},
      'can_reply': true, 'view_all': true,
      'integration': {
        'connected': true, 'ready': true,
        'display_phone_number': '+966 55 000 0000',
        'label': null, 'test_mode': false,
        'label_ar': 'رقم الشركة مربوط وجاهز.',
      },
      'conversations': [
        for (final c in [
          (1, 'مؤسسة الأفق', 'شكرًا لكم، نراجع العرض ونرد عليكم اليوم', 'in', 2, true),
          (2, 'شركة الريان', 'تم استلام الفاتورة، شكرًا', 'in', 1, true),
          (3, 'متجر الورد', 'أهلًا بك، كيف نقدر نخدمك اليوم؟', 'out', 0, false),
          (4, 'مكتب السلام', 'نحتاج تجديد العقد الشهر الجاي', 'in', 0, true),
        ])
          {
            'id': c.$1, 'display_name': c.$2, 'wa_id': '96655000000${c.$1}',
            'profile_name': c.$2, 'status': 'open',
            'status_label_ar': 'مفتوحة', 'unread_count': c.$5,
            'assigned_to': null, 'assigned_to_id': null,
            'lead': null, 'customer': {'id': c.$1, 'name': c.$2},
            'department': null, 'tags': null,
            'last_message': {
              'body': c.$3, 'direction': c.$4, 'msg_type': 'text',
              'status': 'read', 'status_label_ar': 'مقروءة',
              'created_at': _iso(_now.subtract(Duration(hours: c.$1))),
            },
            'needs_reply': c.$6,
            'last_inbound_at': _iso(_now.subtract(Duration(hours: c.$1))),
            'last_message_at': _iso(_now.subtract(Duration(hours: c.$1))),
            'window': {'open': true, 'expires_at': _iso(_days(1)), 'seconds_left': 80000, 'label_ar': 'نافذة الرد مفتوحة'},
            'opted_out': false, 'is_blocked': false, 'sla_due_at': null,
            'ai_state': null, 'ai_state_label_ar': null,
          },
      ],
    };

Map<String, dynamic> _invoices() {
  Map<String, dynamic> inv(int id, String num, String cust, String status,
          String label, double total, double paid, int dueIn) =>
      {
        'id': id, 'number': num, 'customer_id': id, 'customer_name': cust,
        'status': status, 'status_label_ar': label,
        'recognition_basis': null, 'recognition_pending': false,
        'recognition_label_ar': null, 'recognized_at': null,
        'issue_date': _date(_days(dueIn - 14)), 'due_date': _date(_days(dueIn)),
        'is_overdue': status == 'OVERDUE', 'days_overdue': status == 'OVERDUE' ? -dueIn : 0,
        'currency': 'SAR', 'subtotal': total / 1.15,
        'tax_amount': total - total / 1.15, 'total': total,
        'paid_amount': paid, 'remaining': total - paid,
        'source': null, 'can_record_payment': status != 'PAID',
        'created_at': _iso(_days(dueIn - 14)),
      };
  return {
    'count': 5, 'total': 5, 'limit': 50, 'offset': 0, 'filter': 'all',
    'filter_counts': {'all': 5, 'pending_recognition': 0, 'partial': 1, 'overdue': 1, 'paid': 2, 'draft': 0},
    'base_currency': 'SAR',
    'summary_by_currency': [
      {'currency': 'SAR', 'outstanding': 24750.0, 'collected': 86200.0, 'overdue': 6300.0},
    ],
    'invoices': [
      inv(1, 'INV-1048', 'مؤسسة الأفق', 'PAID', 'مدفوعة بالكامل', 18400, 18400, -3),
      inv(2, 'INV-1049', 'شركة الريان', 'SENT', 'مرسلة — بانتظار الدفع', 9200, 0, 5),
      inv(3, 'INV-1050', 'متجر الورد', 'PARTIALLY_PAID', 'مدفوعة جزئيًا', 12750, 5000, 2),
      inv(4, 'INV-1051', 'مكتب السلام', 'OVERDUE', 'متأخرة', 6300, 0, -6),
      inv(5, 'INV-1052', 'مؤسسة الأفق', 'PAID', 'مدفوعة بالكامل', 46000, 46000, -10),
    ],
  };
}

Map<String, dynamic> _contracts() {
  Map<String, dynamic> con(int id, String title, String cust, String status,
          String label, double value, int pct, int done, int total) =>
      {
        'id': id, 'title': title, 'contract_number': 'CON-00$id',
        'customer_id': id, 'customer_name': cust, 'status': status,
        'status_label_ar': label, 'value': value, 'currency': 'SAR',
        'start_date': _date(_days(-60)), 'progress_pct': pct,
        'tasks_done': done, 'tasks_total': total, 'bucket': 'active',
        'responsibility': {
          'holder': 'us', 'label_ar': 'الدور علينا في التنفيذ',
          'short_ar': 'علينا', 'days_left': 9, 'sprint_id': id,
        },
        'overdue_items': <dynamic>[],
        'next_action': {'label_ar': 'تسليم السبرنت الحالي', 'kind': 'deliver'},
        'next_payment': null, 'created_at': _iso(_days(-60)),
      };
  return {
    'count': 3, 'total': 3, 'limit': 50, 'offset': 0, 'filter': 'all',
    'filter_counts': {'all': 3},
    'stats': {
      'active': 3, 'waiting_client_review': 1, 'waiting_us': 2,
      'waiting_payment': 1,
    },
    'can_manage': true,
    'upcoming_payments': <dynamic>[],
    'contracts': [
      con(1, 'تشغيل المتجر الإلكتروني', 'مؤسسة الأفق', 'ACTIVE', 'قيد التنفيذ', 120000, 68, 17, 25),
      con(2, 'إدارة حسابات التواصل', 'متجر الورد', 'ACTIVE', 'قيد التنفيذ', 48000, 40, 8, 20),
      con(3, 'تطوير نظام الحجوزات', 'شركة الريان', 'ACTIVE', 'قيد التنفيذ', 95000, 85, 34, 40),
    ],
  };
}

Map<String, dynamic> _leads() => {
      'count': 4, 'total': 4, 'limit': 50, 'offset': 0,
      'leads': [
        for (final l in [
          (1, 'مؤسسة الأفق', 'NEW_LEAD', 'عميل جديد', 'نظام إدارة مبيعات', 1),
          (2, 'شركة الريان', 'NEGOTIATION', 'تفاوض', 'متجر إلكتروني', 2),
          (3, 'متجر الورد', 'PROPOSAL_SENT', 'أُرسل العرض', 'إدارة مخزون', 3),
          (4, 'مكتب السلام', 'CONTACTED', 'تم التواصل', 'حضور وانصراف', 4),
        ])
          {
            'id': l.$1, 'number': 'L-000${l.$1}', 'client_name': l.$2,
            'email': null, 'phone': '055000000${l.$1}',
            'whatsapp_username': null, 'service_needed': l.$5,
            'status': l.$3, 'status_label_ar': l.$4,
            'status_badge': 'badge-sent', 'assigned_to_id': 7,
            'next_meeting': _iso(_days(l.$6)), 'expected_value': 15000.0,
            'created_at': _iso(_days(-l.$6)),
          },
      ],
    };

Map<String, dynamic> _stages() => {
      'stages': [
        for (final s in [
          ('NEW_LEAD', 'عميل جديد'), ('CONTACTED', 'تم التواصل'),
          ('MEETING_SCHEDULED', 'اجتماع مجدول'), ('NEGOTIATION', 'تفاوض'),
          ('PROPOSAL_SENT', 'أُرسل العرض'), ('WON', 'ربحناها'),
          ('LOST', 'خسرناها'), ('NO_RESPONSE', 'لا يوجد استجابة'),
          ('UNQUALIFIED', 'غير مؤهل'),
        ])
          {'code': s.$1, 'label_ar': s.$2, 'badge_class': 'badge-sent'},
      ],
    };

Map<String, dynamic> _tasks() => {
      'count': 5, 'total': 5, 'limit': 50, 'offset': 0,
      'tasks': [
        for (final t in [
          (11, 'مراجعة عرض سعر عميل', 'IN_PROGRESS', 'HIGH', -2, true),
          (13, 'اجتماع متابعة مع فريق المبيعات', 'TODO', 'MEDIUM', 0, false),
          (14, 'تحديث صفحة المنتجات', 'TODO', 'MEDIUM', 2, false),
          (15, 'اعتماد تصميم الهوية', 'REVIEW', 'LOW', 3, false),
          (16, 'إرسال تقرير الأسبوع', 'DONE', 'MEDIUM', -1, false),
        ])
          {
            'id': t.$1, 'title': t.$2, 'status': t.$3, 'priority': t.$4,
            'deadline': _date(_days(t.$5)), 'start_date': null,
            'is_overdue': t.$6,
            'project': {'id': 1, 'name': 'مشروع المتجر الإلكتروني'},
            'company': {'id': 8, 'name': 'شركة النور للتجارة'},
            'created_by': {'id': 7, 'name': 'سارة محمد'},
            'created_at': _iso(_days(-5)), 'archived_at': null,
          },
      ],
    };

Map<String, dynamic> _approvals() => {
      'count': 4, 'total': 4, 'limit': 50, 'offset': 0,
      'counts': {'leave': 1, 'permission': 0, 'advance': 1, 'cash_custody': 1, 'item_custody': 0, 'purchase_order': 1},
      'types': {
        for (final t in [
          ('leave', 'طلب إجازة', 1), ('permission', 'طلب استئذان', 0),
          ('advance', 'طلب سلفة', 1), ('cash_custody', 'طلب عهدة نقدية', 1),
          ('item_custody', 'طلب عهدة عينية', 0),
          ('purchase_order', 'طلب شراء', 1),
        ])
          t.$1: {'allowed': true, 'reason': null, 'count': t.$3, 'label_ar': t.$2},
      },
      'currency': 'SAR',
      'approvals': [
        {
          'type': 'leave', 'type_label_ar': 'طلب إجازة', 'id': 31,
          'status': 'PENDING', 'status_label_ar': 'قيد المراجعة',
          'created_at': _iso(_days(-1)), 'currency': 'SAR', 'amount': null,
          'is_own_request': false, 'can_decide': true, 'reviewed_at': null,
          'title': 'إجازة أحمد علي', 'requester_name': 'أحمد علي',
          'subtitle': 'إجازة سنوية · ${_date(_days(7))} إلى ${_date(_days(10))} · 3 يوم',
        },
        {
          'type': 'advance', 'type_label_ar': 'طلب سلفة', 'id': 32,
          'status': 'PENDING', 'status_label_ar': 'قيد المراجعة',
          'created_at': _iso(_days(-1)), 'currency': 'SAR', 'amount': 2000.0,
          'is_own_request': false, 'can_decide': true, 'reviewed_at': null,
          'title': 'سلفة خالد عمر', 'requester_name': 'خالد عمر',
          'subtitle': 'المبلغ المطلوب 2,000.00 ريال سعودي',
        },
        {
          'type': 'cash_custody', 'type_label_ar': 'عهدة نقدية', 'id': 33,
          'status': 'PENDING', 'status_label_ar': 'قيد المراجعة',
          'created_at': _iso(_days(-2)), 'currency': 'SAR', 'amount': 5000.0,
          'is_own_request': false, 'can_decide': true, 'reviewed_at': null,
          'title': 'عهدة نقدية — منى سامي', 'requester_name': 'منى سامي',
          'subtitle': 'المبلغ المطلوب 5,000.00 ريال سعودي · مصروفات تشغيل',
        },
        {
          'type': 'purchase_order', 'type_label_ar': 'طلب شراء', 'id': 34,
          'status': 'PENDING', 'status_label_ar': 'قيد المراجعة',
          'created_at': _iso(_days(-2)), 'currency': 'SAR', 'amount': 3450.0,
          'is_own_request': false, 'can_decide': true, 'reviewed_at': null,
          'title': 'طلب شراء PO-0012', 'requester_name': 'سارة محمد',
          'subtitle': 'مكتبة النور · الإجمالي 3,450.00 ريال سعودي',
        },
      ],
    };

Map<String, dynamic> _agents() => {
      'agents': [
        for (final a in [
          ('accountant', 'فهيم أفندي', 'محاسبك',
              'اسأله عن القيود والأرصدة والفواتير، وأي عملية مالية يقترحها لا تُنفَّذ إلا بعد تأكيدك الصريح.', false),
          ('insights', 'عبدالغفور البرعي', 'محللك',
              'تقارير ورؤى عن أداء الشركة بالأرقام — قراءة وتحليل فقط، لا ينفّذ أي عملية.', true),
          ('guide', 'ابن الشركة', 'دليلك',
              'يشرح شاشات مرصود ويساعدك في تأسيس الشركة خطوة بخطوة، ويقترح روابط الشاشات التي تفتح في التطبيق.', false),
        ])
          {
            'key': a.$1, 'name_ar': a.$2, 'role_ar': a.$3,
            'description_ar': a.$4, 'read_only': a.$5, 'allowed': true,
            'reason': null, 'can_write': !a.$5,
            'suggestions': <String>[], 'conversations_count': 2,
            'last_message_at': _iso(_days(-1)), 'pending_proposals': 0,
            'quota': null, 'daily_write': null,
            'fab_hidden': a.$1 == 'guide' ? false : null,
          },
      ],
      'quota': {'unlimited': true, 'used_tokens': 0, 'exhausted': false},
    };

class _FakeApi extends ApiClient {
  _FakeApi()
      : super(
          readToken: () => 'demo',
          readCompanyId: () => 8,
          readUserId: () => 7,
          onUnauthorized: () {},
        );

  dynamic _payload(String path) {
    if (path == '/api/v1/home') return _home();
    if (path == '/api/v1/me') return _me();
    if (path == '/api/v1/notifications/unread-count') return {'count': 3};
    if (path == '/api/v1/whatsapp/conversations') return _whatsapp();
    if (path == '/api/v1/invoices') return _invoices();
    if (path == '/api/v1/contracts') return _contracts();
    if (path == '/api/v1/my/leads') return _leads();
    if (path == '/api/v1/my/leads/stages') return _stages();
    if (path == '/api/v1/my/leads/options') return <String, dynamic>{};
    if (path == '/api/v1/me/tasks') return _tasks();
    if (path == '/api/v1/approvals') return _approvals();
    if (path == '/api/v1/agents') return _agents();
    // Anything else a screen asks for while painting: an empty
    // object keeps it in its honest empty state, never invented.
    return <String, dynamic>{};
  }

  @override
  Future<dynamic> get(String path,
          {Map<String, dynamic>? query, Object? cancelToken}) async =>
      _payload(path);

  @override
  Future<Map<String, dynamic>> getCached(String surface, String path,
      {Map<String, dynamic>? query, int? cacheCompanyId}) async {
    final v = _payload(path);
    return v is Map<String, dynamic> ? v : {'data': v};
  }

  @override
  Future<Map<String, dynamic>?> peekCache(String surface,
          {Map<String, dynamic>? query, int? cacheCompanyId}) async =>
      null;

  @override
  Future<ChangesResult> getChanges({String? since, String? etag}) async =>
      const ChangesResult(unavailable: true);
}

class _FakeAuth extends AuthNotifier {
  _FakeAuth(super.ref) {
    state = const AsyncValue.data(AuthSession(
      token: 'demo',
      user: MarsoudUser(id: 7, name: 'سارة محمد', email: 'sara@demo.example'),
      companies: [
        MarsoudCompany(
            id: 8,
            name: 'شركة النور للتجارة',
            role: 'owner',
            roleLabelAr: 'مالك الشركة'),
      ],
      activeCompanyId: 8,
    ));
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const routes = <String, String>{
    '01-dashboard': '/dashboard',
    '02-whatsapp': '/whatsapp',
    '03-invoices': '/invoices',
    '04-contracts': '/contracts',
    '05-leads': '/leads',
    '06-tasks': '/tasks',
    '07-approvals': '/approvals',
    '08-agents': '/agents',
  };

  setUpAll(() async {
    final loader = FontLoader('Rubik')
      ..addFont(rootBundle.load('assets/fonts/Rubik.ttf'));
    await loader.load();
    // MaterialIcons is not bundled as an app asset; in tests it
    // must be loaded explicitly or every icon paints as a box.
    for (final p in [
      Platform.environment['MATERIAL_ICONS_FONT'] ?? '',
      '/root/marsoud-build/flutter/bin/cache/artifacts/material_fonts/MaterialIcons-Regular.otf',
    ]) {
      if (p.isNotEmpty && File(p).existsSync()) {
        final icons = FontLoader('MaterialIcons')
          ..addFont(File(p).readAsBytes().then(ByteData.sublistView));
        await icons.load();
        break;
      }
    }
    SharedPreferences.setMockInitialValues({
      'marsoud.fallback.marsoud.token': 'demo',
      'marsoud.fallback.marsoud.user':
          json.encode({'id': 7, 'name': 'سارة محمد', 'email': 'sara@demo.example'}),
      'marsoud.fallback.marsoud.companies': json.encode([
        {'id': 8, 'name': 'شركة النور للتجارة', 'role': 'owner', 'role_label_ar': 'مالك الشركة'},
      ]),
      'marsoud.active_cid': 8,
    });
  });

  for (final entry in routes.entries) {
    testWidgets('capture ${entry.key}', (tester) async {
      tester.view.physicalSize = const Size(1080, 2400);
      tester.view.devicePixelRatio = 2.625;
      addTearDown(tester.view.reset);

      final boundaryKey = GlobalKey();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiClientProvider.overrideWithValue(_FakeApi()),
            authProvider.overrideWith((ref) => _FakeAuth(ref)),
          ],
          child: Consumer(
            builder: (context, ref, _) {
              final router = ref.watch(routerProvider);
              return MaterialApp.router(
                debugShowCheckedModeBanner: false,
                theme: MarsoudTheme.light(),
                routerConfig: router,
                locale: const Locale('ar', 'SA'),
                supportedLocales: const [Locale('ar', 'SA')],
                localizationsDelegates: const [
                  GlobalMaterialLocalizations.delegate,
                  GlobalWidgetsLocalizations.delegate,
                  GlobalCupertinoLocalizations.delegate,
                ],
                builder: (context, child) => Directionality(
                  textDirection: TextDirection.rtl,
                  child: RepaintBoundary(
                    key: boundaryKey,
                    child: child ?? const SizedBox.shrink(),
                  ),
                ),
              );
            },
          ),
        ),
      );
      // Let auth restore + first data land, then go to the route.
      await tester.pump(const Duration(milliseconds: 300));
      final container = ProviderScope.containerOf(
          tester.element(find.byType(MaterialApp)));
      container.read(routerProvider).go(entry.value);
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 400));
      }

      await tester.runAsync(() async {
        final boundary = boundaryKey.currentContext!.findRenderObject()!
            as RenderRepaintBoundary;
        final image = await boundary.toImage(pixelRatio: 2.625);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        final dir = Directory(
            Platform.environment['CAPTURE_DIR'] ?? '/tmp/marsoud-caps');
        await dir.create(recursive: true);
        await File('${dir.path}/${entry.key}.png')
            .writeAsBytes(bytes!.buffer.asUint8List());
      });
      // Flush periodic refresh timers so the test can end cleanly.
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(seconds: 65));
    });
  }
}
