// MARSOUD-PUSH-COMPLETE-01 (2026-12-19) — push tap routing:
// every detail/list surface resolves, company rides along,
// unknown/web-hid links land on the inbox of the right company.
import 'package:flutter_test/flutter_test.dart';
import 'package:marsoud/data/push_service.dart';

void main() {
  group('resolvePushRoute', () {
    test('numeric detail screens keep company', () {
      for (final surface in [
        'tasks', 'projects', 'leads', 'daily-reports', 'invoices',
        'contracts', 'customers', 'whatsapp',
      ]) {
        expect(resolvePushRoute('/$surface/42', companyId: 8),
            '/$surface/42?company_id=8');
      }
    });

    test('approval type/id route', () {
      expect(resolvePushRoute('/approvals/leave/7', companyId: 3),
          '/approvals/leave/7?company_id=3');
    });

    test('list surfaces', () {
      for (final path in [
        '/notifications', '/approvals', '/support', '/custody',
        '/attendance', '/meetings', '/requests', '/home',
      ]) {
        expect(resolvePushRoute(path, companyId: 8),
            '$path?company_id=8');
      }
    });

    test('existing company_id in link wins', () {
      expect(resolvePushRoute('/leads/7?company_id=5', companyId: 8),
          '/leads/7?company_id=5');
    });

    test('unknown and hid links land on inbox of owning company',
        () {
      expect(resolvePushRoute('/vendor-bills/2', companyId: 8),
          '/notifications?company_id=8');
      expect(resolvePushRoute('/tasks/3XvoHd9k', companyId: 8),
          '/notifications?company_id=8');
      expect(resolvePushRoute(null, companyId: 8),
          '/notifications?company_id=8');
      expect(resolvePushRoute(''), '/notifications');
    });
  });
}
