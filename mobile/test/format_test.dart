// MARSOUD-MOBILE-UX18-01 (items 10+12) — Arabic numerals,
// relative dates and Arabic role labels.
import 'package:flutter_test/flutter_test.dart';
import 'package:marsoud/utils/format.dart';

void main() {
  group('parseArabicNumber', () {
    test('Arabic-Indic digits', () {
      expect(parseArabicNumber('١٠٠٠'), 1000);
      expect(parseArabicNumber('١٬٠٠٠٫٥٠'), 1000.5);
    });
    test('Eastern digits and separators', () {
      expect(parseArabicNumber('۱۰۰۰'), 1000);
      expect(parseArabicNumber('1,000'), 1000);
      expect(parseArabicNumber(' 2 500 '), 2500);
    });
    test('percent and decimals', () {
      expect(parseArabicNumber('٥٠٪'), 50);
      expect(parseArabicNumber('15.5'), 15.5);
      expect(parseArabicNumber('-٣'), -3);
    });
    test('blank/garbage is null, never silent zero', () {
      expect(parseArabicNumber(''), isNull);
      expect(parseArabicNumber('abc'), isNull);
      expect(parseArabicInt('٣'), 3);
    });
  });

  group('relative dates', () {
    test('today/tomorrow/overdue in Arabic', () {
      final now = DateTime.now();
      expect(relativeDateAr(now), 'اليوم');
      expect(
          relativeDateAr(now.add(const Duration(days: 1))), 'بكرة');
      expect(relativeDateAr(now.subtract(const Duration(days: 3))),
          'متأخرة منذ 3 أيام');
    });
    test('far dates are Arabic month names, not ISO', () {
      expect(dateAr(DateTime(2026, 12, 18)), '18 ديسمبر 2026');
      expect(relativeDateAr(DateTime(2027, 6, 1)),
          contains('يونيو'));
    });
    test('date-time carries Arabic clock', () {
      final now = DateTime.now();
      final today2pm = DateTime(now.year, now.month, now.day, 14, 30);
      expect(relativeDateTimeAr(today2pm), contains('م'));
    });
  });

  group('roleLabelAr', () {
    test('known roles in Arabic', () {
      expect(roleLabelAr('employee'), 'موظف');
      expect(roleLabelAr('owner'), 'مالك');
      expect(roleLabelAr('sales_manager'), 'مدير مبيعات');
    });
    test('backend label passes, unknown never leaks raw', () {
      expect(roleLabelAr({'role_label_ar': 'مدير'}), 'مدير');
      expect(roleLabelAr('something_new'), 'عضو الشركة');
    });
  });
}
