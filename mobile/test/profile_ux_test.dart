// MARSOUD-PROFILE-UX-01 (2026-12-19) — approved profile layout:
// header card, quick actions, 4 equal tabs, grouped data, raw codes
// behind «تفاصيل إضافية», readable salary with currency.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:marsoud/app/theme.dart';
import 'package:marsoud/data/api_client.dart';
import 'package:marsoud/data/auth_state.dart';
import 'package:marsoud/data/my_account_repository.dart';
import 'package:marsoud/features/my_account/my_account_screen.dart';

class _FakeRepo extends MyAccountRepository {
  _FakeRepo() : super(ApiClient(
          readToken: () => null,
          readCompanyId: () => null,
          readUserId: () => null,
          onUnauthorized: () {},
        ));
  @override
  Future<Map<String, dynamic>> account() async => {
        'employee': {
          'name': 'عبدالحميد شلبي',
          'job_title': 'مدير تنفيذي',
          'employee_number': 'EMP-0001',
          'phone': '01020292012',
          'email': 'abdelhamid@manasety.ai',
          'contract_type': 'full_time',
          'start_date': '2026-03-01',
          'basic_salary': 25000,
          'allowances': 0,
          'currency': 'EGP',
        },
        'tenure_label': '9 شهور',
        'leave': {'types': [], 'balances': [], 'requests': []},
        'advance': null,
        'payslips': [],
        'today_checkin': null,
      };
}

class _FakeAuth extends AuthNotifier {
  _FakeAuth(super.ref) {
    state = AsyncValue.data(AuthSession(
      token: 't',
      user: const MarsoudUser(
          id: 1, name: 'عبدالحميد شلبي', email: 'abdelhamid@manasety.ai'),
      companies: const [
        MarsoudCompany(id: 8, name: 'منصتي', role: 'owner'),
        MarsoudCompany(id: 9, name: 'شركة تانية', role: 'admin'),
      ],
      activeCompanyId: 8,
      defaultCompanyId: 8,
    ));
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  // Real Rubik metrics (the default test font is far wider than any
  // device font and reported a false 52px overflow at 390px).
  setUpAll(() async {
    final loader = FontLoader('Rubik')
      ..addFont(rootBundle.load('assets/fonts/Rubik.ttf'));
    await loader.load();
  });
  TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
      .setMockMethodCallHandler(
    const MethodChannel('plugins.it_nomads.com/flutter_secure_storage'),
    (call) async => null,
  );
  SharedPreferences.setMockInitialValues({
    'marsoud.fallback.marsoud.token': 't',
    'marsoud.fallback.marsoud.user':
        '{"id":1,"name":"عبدالحميد شلبي","email":"abdelhamid@manasety.ai"}',
    'marsoud.fallback.marsoud.companies':
        '[{"id":8,"name":"منصتي","role":"owner"},'
            '{"id":9,"name":"شركة تانية","role":"admin"}]',
    'marsoud.active_cid': 8,
    'marsoud.default_cid': 8,
  });
  testWidgets('profile layout matches approved preview', (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(ProviderScope(
      overrides: [
        myAccountRepoProvider.overrideWithValue(_FakeRepo()),
        authProvider.overrideWith((ref) => _FakeAuth(ref)),
      ],
      child: MaterialApp(
        theme: MarsoudTheme.light(),
        home: const Directionality(
          textDirection: TextDirection.rtl,
          child: Scaffold(body: MyAccountScreen()),
        ),
      ),
    ));
    await tester.pumpAndSettle();

    expect(find.text('حسابي'), findsOneWidget);
    expect(find.text('منصتي'), findsWidgets); // switcher + header
    expect(find.text('مدير تنفيذي • منصتي'), findsOneWidget);
    for (final a in ['حضور', 'إجازة', 'سلفة', 'قسيمة راتب']) {
      expect(find.text(a), findsOneWidget, reason: a);
    }
    for (final t in ['بياناتي', 'الحضور', 'طلباتي', 'راتبي']) {
      expect(find.text(t), findsWidgets, reason: t);
    }
    expect(find.text('التواصل'), findsOneWidget);
    expect(find.text('الشغل والراتب'), findsOneWidget);
    expect(find.text('25,000 ج.م'), findsOneWidget);
    expect(find.text('25000.00'), findsNothing);
    // Raw code hidden until details opened.
    expect(find.text('EMP-0001'), findsNothing);
    await tester.ensureVisible(find.text('تفاصيل إضافية'));
    await tester.tap(find.text('تفاصيل إضافية'));
    await tester.pumpAndSettle();
    expect(find.text('EMP-0001'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
