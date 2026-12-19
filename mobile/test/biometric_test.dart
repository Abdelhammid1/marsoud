// MARSOUD-MOBILE-BIOMETRIC-FIX-01 — error reasons must be clear
// Arabic guidance, never a silent generic failure.
import 'package:flutter_test/flutter_test.dart';
import 'package:marsoud/data/biometric_service.dart';

void main() {
  test('known local_auth codes map to actionable Arabic', () {
    expect(biometricErrorMessage('NotEnrolled'), contains('سجّل بصمتك'));
    expect(biometricErrorMessage('PasscodeNotSet'), contains('رمز قفل'));
    expect(biometricErrorMessage('LockedOut'), contains('مؤقتًا'));
    expect(biometricErrorMessage('PermanentlyLockedOut'), contains('برمزه'));
    expect(biometricErrorMessage('NotAvailable'), contains('غير متاحة'));
  });
  test('unknown code still offers PIN fallback', () {
    expect(biometricErrorMessage('whatever'), contains('رمز قفل الجهاز'));
  });
}
