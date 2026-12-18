// MARSOUD-MOBILE-REALTIME-01 (2026-12-18) — UTC display fix
// («منذ 3 ساعات»), surface mapping, changes parsing/poll
// cadence, cache signature collisions, notifications overflow.
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:marsoud/data/api_client.dart';
import 'package:marsoud/data/my_account_repository.dart';
import 'package:marsoud/data/offline.dart';
import 'package:marsoud/data/realtime.dart';
import 'package:marsoud/features/notifications/notifications_screen.dart';
import 'package:marsoud/utils/format.dart';

void main() {
  group('parseServerDateTime (UTC naive from server)', () {
    // Riyadh is UTC+3 year-round; simulate by comparing against
    // an explicit UTC instant regardless of the test machine TZ.
    test('naive datetime is UTC, not device-local', () {
      final dt = parseServerDateTime('2026-12-18T11:00:00')!;
      expect(dt.toUtc(), DateTime.utc(2026, 12, 18, 11));
    });
    test('space-separated naive is UTC too', () {
      final dt = parseServerDateTime('2026-12-18 11:00:00')!;
      expect(dt.toUtc(), DateTime.utc(2026, 12, 18, 11));
    });
    test('explicit offset and Z are honoured', () {
      expect(parseServerDateTime('2026-12-18T14:00:00+03:00')!.toUtc(),
          DateTime.utc(2026, 12, 18, 11));
      expect(parseServerDateTime('2026-12-18T11:00:00Z')!.toUtc(),
          DateTime.utc(2026, 12, 18, 11));
      expect(parseServerDateTime('2026-12-18T06:00:00-05:00')!.toUtc(),
          DateTime.utc(2026, 12, 18, 11));
    });
    test('date-only stays a calendar date (no TZ shift)', () {
      final dt = parseServerDateTime('2026-12-18')!;
      expect([dt.year, dt.month, dt.day], [2026, 12, 18]);
      expect(relativeDateAr('2026-12-18',
          nowOverride: DateTime(2026, 12, 18, 23)), 'اليوم');
    });
    test('just-created item reads الآن, not منذ 3 ساعات', () {
      // Server stamps UTC naive 11:00; Riyadh wall clock 14:00.
      final riyadhNow = DateTime.utc(2026, 12, 18, 11, 1).toLocal();
      expect(
          ageAr('2026-12-18T11:00:00', nowOverride: riyadhNow), 'الآن');
      expect(
          relativeDateTimeAr('2026-12-18T11:00:00',
              nowOverride: riyadhNow),
          contains('دقيقة'));
    });
    test('three real hours still read منذ 3 ساعات', () {
      final now = DateTime.utc(2026, 12, 18, 14).toLocal();
      expect(ageAr('2026-12-18T11:00:00', nowOverride: now),
          'منذ 3 ساعات');
    });
    test('blank/none are null', () {
      expect(parseServerDateTime(''), isNull);
      expect(parseServerDateTime('none'), isNull);
      expect(parseServerDateTime(null), isNull);
    });
  });

  group('surface mapping', () {
    test('write paths invalidate their surfaces + badges/يومي', () {
      expect(surfacesForWritePath('/api/v1/tasks/5/status'),
          containsAll([Surface.tasks, Surface.badges, Surface.myDay]));
      expect(surfacesForWritePath('/api/v1/my/leads/3/status'),
          containsAll([Surface.leads, Surface.crm]));
      expect(
          surfacesForWritePath(
              '/api/v1/whatsapp/conversations/2/reply'),
          contains(Surface.whatsapp));
    });
    test('push kinds map, unknown still refreshes bell', () {
      expect(surfacesForPush('TASK_ASSIGNED', '/tasks/9'),
          contains(Surface.tasks));
      expect(surfacesForPush('WHATEVER', null),
          contains(Surface.notifications));
    });
  });

  group('changes payload + poll cadence', () {
    test('plan contract parses cursor/surfaces/badges', () {
      final r = parseChangesPayload({
        'cursor': '42',
        'changes': [
          {'entity': 'task', 'id': 1},
          {'entity_type': 'lead', 'id': 2},
          {'surface': 'whatsapp'},
          {'entity': 'unknown_thing'},
        ],
        'badges': {'approvals': 3},
      }, '"etag1"');
      expect(r.cursor, '42');
      expect(r.etag, '"etag1"');
      expect(
          r.surfaces,
          containsAll(
              [Surface.tasks, Surface.leads, Surface.whatsapp]));
      expect(r.badges['approvals'], 3);
    });
    test('empty payload is a no-op', () {
      final r = parseChangesPayload({'cursor': '7'}, null);
      expect(r.surfaces, isEmpty);
      expect(r.cursor, '7');
    });
    test('cadence 15-30s active, backs off to ~60 idle', () {
      final rnd = Random(7);
      for (var i = 0; i < 50; i++) {
        final active = pollInterval(idlePolls: 0, random: rnd);
        expect(active.inSeconds, inInclusiveRange(15, 30));
        final idle = pollInterval(idlePolls: 9, random: rnd);
        expect(idle.inSeconds, inInclusiveRange(55, 65));
      }
    });
  });

  group('cache signature', () {
    test('distinct Arabic searches never collide', () {
      final a = OfflineCache.signatureFor({'q': 'أحمد'});
      final b = OfflineCache.signatureFor({'q': 'محمد'});
      expect(a, isNot(b));
      expect(a, OfflineCache.signatureFor({'q': 'أحمد'}));
    });
  });

  testWidgets('notifications filters do not overflow at 320px '
      'with large text (ب8)', (tester) async {
    tester.view.physicalSize = const Size(320, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    final api = ApiClient(
      readToken: () => 't',
      readCompanyId: () => 8,
      readUserId: () => 1,
      onUnauthorized: () {},
    );
    await tester.pumpWidget(ProviderScope(
      overrides: [
        myAccountRepoProvider
            .overrideWithValue(_FakeRepo(api)),
      ],
      child: MaterialApp(
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context)
              .copyWith(textScaler: const TextScaler.linear(1.3)),
          child: Directionality(
              textDirection: TextDirection.rtl, child: child!),
        ),
        home: const Scaffold(body: NotificationsScreen()),
      ),
    ));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    expect(tester.takeException(), isNull);
    expect(find.text('تحديد الكل كمقروء'), findsOneWidget);
    expect(find.text('اليوم'), findsOneWidget);
  });
}

class _FakeRepo extends MyAccountRepository {
  _FakeRepo(super.api);
  @override
  Future<Map<String, dynamic>> notifications(
          {int limit = 50, bool unreadOnly = false}) async =>
      {
        'items': [
          {
            'id': 1,
            'title': 'إشعار تجريبي',
            'body': 'نص',
            'is_read': false,
            'created_at':
                DateTime.now().toUtc().toIso8601String(),
            'kind': 'TASK_ASSIGNED',
          }
        ],
        'unread_count': 1,
      };
}
