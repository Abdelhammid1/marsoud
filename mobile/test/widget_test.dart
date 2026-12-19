// MARSOUD-MOBILE-TRIAL2-20261219 — login and splash must sit
// centred with no overflow on a 320px phone with enlarged text.
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:marsoud/app/theme.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:marsoud/features/auth/login_screen.dart';
import 'package:marsoud/features/splash/splash_screen.dart';

Widget _app(Widget home) => ProviderScope(
      child: MaterialApp(
        theme: MarsoudTheme.light(),
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context)
              .copyWith(textScaler: const TextScaler.linear(2)),
          child: child!,
        ),
        home: home,
      ),
    );

void _smallPhone(WidgetTester tester) {
  tester.view.physicalSize = const Size(320, 568);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

void main() {
  // Auth restore reads secure storage; without a mock the splash
  // poll loop never settles in tests (pending-timer failure).
  TestWidgetsFlutterBinding.ensureInitialized();
  TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
      .setMockMethodCallHandler(
    const MethodChannel(
        'plugins.it_nomads.com/flutter_secure_storage'),
    (call) async => null,
  );
  // Session restore also checks the SharedPreferences fallback
  // (MARSOUD-MOBILE-LOGIN-STORAGE-01); mock it so it settles.
  SharedPreferences.setMockInitialValues({});
  testWidgets('login centred, no welcome line, no overflow at 320px',
      (tester) async {
    _smallPhone(tester);
    await tester.pumpWidget(_app(const LoginScreen()));
    await tester.pump();
    expect(find.text('مرصود'), findsOneWidget);
    expect(find.text('تسجيل الدخول'), findsWidgets);
    expect(find.textContaining('مرحبًا بك مجددًا'), findsNothing);
    expect(find.byType(Image), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('splash logo visible on light ground, no overflow',
      (tester) async {
    _smallPhone(tester);
    await tester.pumpWidget(_app(const SplashScreen()));
    await tester.pump(const Duration(milliseconds: 100));
    // Let the splash animation timers finish (pending-timer guard).
    await tester.pump(const Duration(seconds: 3));
    expect(find.text('مرصود'), findsOneWidget);
    expect(find.byType(Image), findsOneWidget);
    expect(tester.takeException(), isNull);
    // Let the fade finish so no ticker is left running.
    await tester.pump(const Duration(seconds: 2));
  });
}
