// MARSOUD-PUSH-COMPLETE-01 (Abdelhamid 2026-12-19) — Firebase
// Cloud Messaging for the Marsoud app, completed end to end.
//
// What changed vs the partial version (2026-12-19 audit):
//  · Push activates whenever a session exists — restored session,
//    fresh login, terms re-accept — via an auth-state watcher in
//    app.dart calling activate(userId). Login screen alone no
//    longer owns it, so terminated/background taps work for the
//    normal "open the app" session too.
//  · getInitialMessage + local-notification launch details are
//    read on activation; the pending deep link survives the
//    biometric lock and company-switches before navigating.
//  · Android channel marsoud_default is high-importance WITH
//    sound + vibration + brand colour/icon; the server sends the
//    same channel_id, so background/terminated notifications are
//    heads-up with sound, not FCM's default channel.
//  · iOS foreground: system presentation alert is OFF and the
//    local banner is the single banner (sound+badge on it) — no
//    more double banner. Badge count comes from the server.
//  · Permission result is tracked (pushPermissionProvider) and
//    shown in settings with a path to system settings; a denied
//    permission no longer fails silently.
//  · Tap marks the notification read server-side.
//  · Logout / forced 401 cancels listeners and deletes the FCM
//    token on this device; the server also deactivates the same
//    token for any other user on registration (shared device).
//
// Everything is best-effort: missing google-services.json /
// GoogleService-Info.plist (trial builds) must never crash the
// app — firebaseReadyProvider reports it for the settings UI.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'dart:ui' show Color;
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'auth_state.dart';
import 'realtime.dart';

const pushChannelId = 'marsoud_default';
const _brandColor = Color(0xFF159B54);

/// Top-level background handler (data-only messages). Notification
/// payloads are displayed by the OS on the marsoud_default
/// channel; data-only ones get a local banner here.
@pragma('vm:entry-point')
Future<void> _firebaseMessagingBackgroundHandler(
    RemoteMessage message) async {
  try {
    await Firebase.initializeApp();
  } catch (_) {}
  if (message.notification == null && message.data.isNotEmpty) {
    try {
      final plugin = FlutterLocalNotificationsPlugin();
      const androidInit =
          AndroidInitializationSettings('@drawable/ic_stat_marsoud');
      await plugin.initialize(
          const InitializationSettings(android: androidInit));
      await plugin.show(
        (message.messageId ?? message.hashCode.toString()).hashCode,
        (message.data['title'] as String?) ?? 'مرصود',
        (message.data['body'] as String?) ?? '',
        NotificationDetails(
          android: AndroidNotificationDetails(
            pushChannelId, 'إشعارات مرصود',
            channelDescription: 'الإشعارات القادمة من تطبيق مرصود',
            importance: Importance.high,
            priority: Priority.high,
            icon: '@drawable/ic_stat_marsoud',
            color: _brandColor,
            playSound: true,
            enableVibration: true,
          ),
        ),
        payload: jsonEncode(message.data),
      );
    } catch (_) {}
  }
}

bool _firebaseReady = false;

/// Called once from main() after the first frame.
Future<void> initializeFirebase() async {
  try {
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp();
    }
    _firebaseReady = true;
    try {
      FirebaseMessaging.onBackgroundMessage(
          _firebaseMessagingBackgroundHandler);
    } catch (_) {}
  } catch (e) {
    _firebaseReady = false;
    if (kDebugMode) debugPrint('[fcm] initializeApp failed: $e');
  }
}

final _local = FlutterLocalNotificationsPlugin();
const _androidChannel = AndroidNotificationChannel(
  pushChannelId,
  'إشعارات مرصود',
  description: 'الإشعارات القادمة من تطبيق مرصود',
  importance: Importance.high,
  playSound: true,
  enableVibration: true,
  enableLights: true,
  ledColor: _brandColor,
);

/// 'granted' | 'denied' | 'not_determined' | 'unknown'
final pushPermissionProvider = StateProvider<String>((_) => 'unknown');
final firebaseReadyProvider = StateProvider<bool>((_) => false);

class PushService {
  final ApiClient _api;
  final Ref _ref;
  StreamSubscription<String>? _tokenSub;
  StreamSubscription<RemoteMessage>? _messageSub;
  StreamSubscription<RemoteMessage>? _openedSub;
  int? _activeUserId;
  bool _activating = false;
  bool _initialMessageRead = false;

  PushService(this._api, this._ref);

  /// Activate for a signed-in user. Idempotent per user; called
  /// by the auth watcher on session restore AND fresh login.
  Future<void> activate(int userId) async {
    if (_activeUserId == userId || _activating) return;
    _activating = true;
    try {
      if (!_firebaseReady) {
        await initializeFirebase();
      }
      _ref.read(firebaseReadyProvider.notifier).state = _firebaseReady;
      if (!_firebaseReady) return;
      final fm = FirebaseMessaging.instance;
      final settings = await fm.requestPermission(
          alert: true, badge: true, sound: true, provisional: false);
      _ref.read(pushPermissionProvider.notifier).state =
          switch (settings.authorizationStatus) {
        AuthorizationStatus.authorized ||
        AuthorizationStatus.provisional =>
          'granted',
        AuthorizationStatus.denied => 'denied',
        AuthorizationStatus.notDetermined => 'not_determined',
      };
      // iOS foreground: the local banner below is the ONE banner
      // (with sound). System alert off prevents the double
      // banner; badge still updates from the server count.
      await fm.setForegroundNotificationPresentationOptions(
        alert: false, badge: true, sound: false,
      );
      await _setupLocalNotifications();

      String? token;
      for (var i = 0; i < 3 && token == null; i++) {
        try {
          token = await fm.getToken();
        } catch (_) {}
        if (token == null) {
          await Future.delayed(const Duration(seconds: 2));
        }
      }
      if (token != null && token.isNotEmpty) {
        await _registerToken(token);
      }
      _activeUserId = userId;

      await _tokenSub?.cancel();
      _tokenSub = fm.onTokenRefresh.listen((t) async {
        await _registerToken(t);
      });
      await _messageSub?.cancel();
      _messageSub = FirebaseMessaging.onMessage.listen(_onMessage);
      await _openedSub?.cancel();
      _openedSub =
          FirebaseMessaging.onMessageOpenedApp.listen(_handleOpened);

      if (!_initialMessageRead) {
        _initialMessageRead = true;
        // Terminated-state tap (FCM notification).
        final initial = await fm.getInitialMessage();
        if (initial != null) _handleOpened(initial);
        // Terminated-state tap (local banner).
        try {
          final launch =
              await _local.getNotificationAppLaunchDetails();
          final payload = launch?.notificationResponse?.payload;
          if (launch?.didNotificationLaunchApp == true &&
              payload != null &&
              payload.isNotEmpty) {
            _routePayload(
                jsonDecode(payload) as Map<String, dynamic>);
          }
        } catch (_) {}
      }
    } catch (e) {
      if (kDebugMode) debugPrint('[fcm] activate failed: $e');
    } finally {
      _activating = false;
    }
  }

  /// Back-compat name used by the login screen.
  Future<void> onLogin() async {
    final session = _ref.read(authProvider).valueOrNull;
    if (session != null) await activate(session.user.id);
  }

  /// Logout / forced session clear: revoke server-side when we
  /// still can, always delete the device token so this phone
  /// stops receiving the previous user's push.
  Future<void> onLogout() async {
    _activeUserId = null;
    try {
      if (_firebaseReady) {
        final token = await FirebaseMessaging.instance.getToken();
        if (token != null && token.isNotEmpty) {
          try {
            await _api.delete('/api/v1/my/push-tokens/by-token',
                body: {'token': token});
          } catch (_) {}
        }
        await FirebaseMessaging.instance.deleteToken();
      }
    } catch (_) {}
    await _tokenSub?.cancel();
    await _messageSub?.cancel();
    await _openedSub?.cancel();
    _tokenSub = null;
    _messageSub = null;
    _openedSub = null;
  }

  /// Re-check OS permission (settings screen return / resume).
  Future<String> refreshPermission() async {
    try {
      if (!_firebaseReady) return 'unknown';
      final settings =
          await FirebaseMessaging.instance.getNotificationSettings();
      final value = switch (settings.authorizationStatus) {
        AuthorizationStatus.authorized ||
        AuthorizationStatus.provisional =>
          'granted',
        AuthorizationStatus.denied => 'denied',
        AuthorizationStatus.notDetermined => 'not_determined',
      };
      _ref.read(pushPermissionProvider.notifier).state = value;
      return value;
    } catch (_) {
      return 'unknown';
    }
  }

  Future<void> _registerToken(String token) async {
    try {
      await _api.post('/api/v1/my/push-tokens', body: {
        'token': token,
        'platform': Platform.isIOS ? 'ios' : 'android',
        'device_label':
            '${Platform.isIOS ? 'iOS' : 'Android'} ${Platform.operatingSystemVersion}',
      });
    } catch (e) {
      if (kDebugMode) debugPrint('[fcm] registerToken failed: $e');
    }
  }

  Future<void> _setupLocalNotifications() async {
    const initAndroid =
        AndroidInitializationSettings('@drawable/ic_stat_marsoud');
    const initIos = DarwinInitializationSettings(
      requestAlertPermission: false,
      requestBadgePermission: false,
      requestSoundPermission: false,
    );
    await _local.initialize(
      const InitializationSettings(android: initAndroid, iOS: initIos),
      onDidReceiveNotificationResponse: (resp) {
        if (resp.payload != null && resp.payload!.isNotEmpty) {
          try {
            _routePayload(
                jsonDecode(resp.payload!) as Map<String, dynamic>);
          } catch (_) {}
        }
      },
    );
    await _local
        .resolvePlatformSpecificImplementation<
            AndroidFlutterLocalNotificationsPlugin>()
        ?.createNotificationChannel(_androidChannel);
  }

  Future<void> _onMessage(RemoteMessage msg) async {
    final surfaces = surfacesForPush(
      msg.data['kind']?.toString(),
      msg.data['mobile_link_url']?.toString() ??
          msg.data['link_url']?.toString(),
    );
    _ref.read(surfaceProvider.notifier).bump(surfaces);
    _ref.read(apiClientProvider).invalidateCache(surfaces);
    final n = msg.notification;
    final title = n?.title ?? msg.data['title']?.toString();
    if (title == null) return;
    await _local.show(
      (msg.messageId ?? msg.hashCode.toString()).hashCode,
      title,
      n?.body ?? msg.data['body']?.toString() ?? '',
      NotificationDetails(
        android: AndroidNotificationDetails(
          _androidChannel.id,
          _androidChannel.name,
          channelDescription: _androidChannel.description,
          importance: Importance.high,
          priority: Priority.high,
          icon: '@drawable/ic_stat_marsoud',
          color: _brandColor,
          playSound: true,
          enableVibration: true,
          styleInformation: BigTextStyleInformation(
              n?.body ?? msg.data['body']?.toString() ?? ''),
        ),
        iOS: const DarwinNotificationDetails(
          presentAlert: true,
          presentBadge: true,
          presentSound: true,
        ),
      ),
      payload: jsonEncode(msg.data),
    );
  }

  void _handleOpened(RemoteMessage msg) => _routePayload(msg.data);

  void _routePayload(Map<String, dynamic> data) {
    // Mark read in the owning company (badge/bell stay honest).
    final nid = int.tryParse(data['notification_id']?.toString() ?? '');
    final cid = int.tryParse(data['company_id']?.toString() ?? '');
    if (nid != null) {
      unawaited(_api
          .post('/api/v1/notifications/$nid/read',
              query: cid != null ? {'company_id': cid} : null)
          .catchError((_) => null));
      _ref.read(surfaceProvider.notifier).bump([Surface.notifications]);
    }
    final path = resolvePushRoute(
      data['mobile_link_url']?.toString() ??
          data['link_url']?.toString(),
      companyId: cid,
    );
    _ref.read(pendingDeepLinkProvider.notifier).state = path;
  }
}

/// Pure route resolver (unit-tested): numeric detail screens,
/// approval type/id, and list surfaces; anything else lands on
/// the inbox. company_id always rides along so the shell can
/// switch to the owning company before navigating.
String resolvePushRoute(String? linkUrl, {int? companyId}) {
  final suffix = companyId != null ? '?company_id=$companyId' : '';
  if (linkUrl == null || linkUrl.isEmpty) {
    return '/notifications$suffix';
  }
  final uri = Uri.tryParse(linkUrl);
  final path = uri?.path ?? linkUrl;
  final existingCid = uri?.queryParameters['company_id'];
  final effectiveSuffix =
      existingCid != null ? '?company_id=$existingCid' : suffix;
  final detail = RegExp(
    r'^/(tasks|projects|leads|daily-reports|invoices|contracts|customers|whatsapp)/[0-9]+$',
  );
  final approval = RegExp(r'^/approvals/[a-z_]+/[0-9]+$');
  const lists = {
    '/notifications', '/approvals', '/support', '/custody',
    '/attendance', '/meetings', '/requests', '/home', '/reports',
    '/tasks', '/leads', '/projects', '/invoices', '/contracts',
    '/customers', '/whatsapp', '/daily-reports', '/dashboard',
  };
  if (detail.hasMatch(path) ||
      approval.hasMatch(path) ||
      lists.contains(path)) {
    return '$path$effectiveSuffix';
  }
  return '/notifications$effectiveSuffix';
}

/// Pending deep link from a push tap; the shell consumes it once
/// authenticated + unlocked, switching company first if needed.
final pendingDeepLinkProvider = StateProvider<String?>((_) => null);

final pushServiceProvider = Provider<PushService>((ref) {
  return PushService(ref.read(apiClientProvider), ref);
});
