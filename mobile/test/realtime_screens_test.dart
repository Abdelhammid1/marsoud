// MARSOUD-MOBILE-REALTIME-SCREENS-01 — regression tests for the
// three reported defects + draft isolation.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:marsoud/data/form_drafts.dart';
import 'package:marsoud/data/realtime_surfaces.dart';
import 'package:marsoud/utils/format.dart';
import 'package:marsoud/widgets/ux_helpers.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets(
      'SkeletonList inside a ListView does not throw '
      '(invoices/customers "don\'t open" root cause)',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: ListView(
            children: const [
              Text('العنوان'),
              SkeletonList(rows: 3),
            ],
          ),
        ),
      ),
    );
    expect(tester.takeException(), isNull);
  });

  test('fresh naive UTC stamp does not read «منذ 3 ساعات»', () {
    // Server stamp: UTC naive, 5 minutes ago.
    final utc = DateTime.now().toUtc().subtract(
        const Duration(minutes: 5));
    final stamp = utc.toIso8601String().replaceAll('Z', '');
    final label = ageAr(stamp);
    expect(label.contains('ساعات'), isFalse,
        reason: 'label was: $label');
    expect(relativeDateTimeAr(stamp).contains('منذ 3'), isFalse);
  });

  test('bare date stays a calendar date (no zone shift)', () {
    expect(dateAr('2026-12-18'), '18 ديسمبر 2026');
  });

  test('surface bump notifies listeners with detail', () {
    var hits = 0;
    final dispose = SurfaceBus.instance.listen(Surfaces.invoices, () {
      hits++;
    });
    bumpSurfaces([Surfaces.invoices],
        detail: {'id': 7});
    expect(hits, 1);
    expect(SurfaceBus.instance.lastDetail(Surfaces.invoices)?['id'], 7);
    dispose();
    bumpSurfaces([Surfaces.invoices]);
    expect(hits, 1);
  });

  test('drafts are isolated by user+company and clear on submit',
      () async {
    SharedPreferences.setMockInitialValues({});
    await FormDrafts.save(
      userId: 1,
      companyId: 8,
      entity: 'task_new',
      fields: {'title': 'مسودة'},
    );
    expect(
      (await FormDrafts.load(
              userId: 1, companyId: 8, entity: 'task_new'))?['title'],
      'مسودة',
    );
    expect(
      await FormDrafts.load(
          userId: 2, companyId: 8, entity: 'task_new'),
      isNull,
    );
    expect(
      await FormDrafts.load(
          userId: 1, companyId: 9, entity: 'task_new'),
      isNull,
    );
    await FormDrafts.clear(
        userId: 1, companyId: 8, entity: 'task_new');
    expect(
      await FormDrafts.load(
          userId: 1, companyId: 8, entity: 'task_new'),
      isNull,
    );
  });
}
