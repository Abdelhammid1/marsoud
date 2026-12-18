// MARSOUD-MOBILE-FLUTTER — entrypoint.
//
// Loads env config, wires Riverpod, and hands off to MarsoudApp. Everything
// interesting lives under lib/app/ (shell), lib/data/ (API), and
// lib/features/ (screens).
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app/app.dart';
import 'app/env.dart';
import 'data/push_service.dart';
import 'widgets/error_card.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  // MARSOUD-MOBILE-LOGIN-500-01 — never show Flutter's red screen
  // or a raw exception to the user; plain Arabic instead. Screens
  // with a retry path render ErrorCard themselves.
  ErrorWidget.builder = (details) => const Material(
        child: Center(
          child: Padding(
            padding: EdgeInsets.all(24),
            child: ErrorCard(),
          ),
        ),
      );
  Env.assertConfigured();
  runApp(const ProviderScope(child: MarsoudApp()));
  // MARSOUD-MOBILE-REALTIME-SCREENS-01 (plan ب5) — Firebase used
  // to block the first frame. It is best-effort (silently no-ops
  // without google-services.json) and PushService registration
  // happens after login, so initialize it after the first frame
  // instead of holding the splash on it.
  WidgetsBinding.instance.addPostFrameCallback((_) {
    unawaited(initializeFirebase());
  });
}
