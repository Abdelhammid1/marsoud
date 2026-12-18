// MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18) — shared Arabic
// formatting for the whole app (feedback items 7 + 19): currency
// names in Arabic per the amount's own currency, mirroring
// app/services/currency.py CURRENCY_NAMES_AR exactly, plus money
// with thousands separators and a safe text helper that never
// prints "none"/"null" to the user (item 9).
import 'package:intl/intl.dart';

/// ISO code → Arabic name. Keep in sync with
/// app/services/currency.py (the web's single source of truth).
const currencyNamesAr = <String, String>{
  'SAR': 'ريال سعودي',
  'EGP': 'جنيه مصري',
  'AED': 'درهم إماراتي',
  'USD': 'دولار أمريكي',
  'EUR': 'يورو',
};

/// Arabic name for a currency code; unknown codes fall back to the
/// code itself (same rule as the web), blank stays blank.
String currencyNameAr(Object? code) {
  final key = '${code ?? ''}'.trim().toUpperCase();
  if (key.isEmpty || key == 'NONE' || key == 'NULL') return '';
  return currencyNamesAr[key] ?? key;
}

final _moneyFmt = NumberFormat('#,##0.##', 'en_US');
final _moneyFmt2 = NumberFormat('#,##0.00', 'en_US');

/// "200,000 جنيه مصري" — amount with separators + Arabic currency.
String moneyAr(Object? amount, Object? currencyCode,
    {bool alwaysDecimals = false}) {
  final n = amount is num
      ? amount.toDouble()
      : double.tryParse('${amount ?? ''}') ?? 0;
  final text =
      alwaysDecimals ? _moneyFmt2.format(n) : _moneyFmt.format(n);
  final cur = currencyNameAr(currencyCode);
  return cur.isEmpty ? text : '$text $cur';
}

/// Number with thousands separators, no currency.
String numberAr(Object? value) {
  final n = value is num
      ? value.toDouble()
      : double.tryParse('${value ?? ''}') ?? 0;
  return _moneyFmt.format(n);
}

/// Safe display text: null / "none" / "null" / blank → fallback
/// (default «لا يوجد») instead of leaking raw values (item 9).
String textOr(Object? value, [String fallback = 'لا يوجد']) {
  final s = '${value ?? ''}'.trim();
  if (s.isEmpty || s.toLowerCase() == 'none' || s.toLowerCase() == 'null') {
    return fallback;
  }
  return s;
}

bool hasText(Object? value) => textOr(value, '').isNotEmpty;

/// Arabic label for the raw enum/status/type codes the API may
/// return without a label_ar. Unknown codes become a plain Arabic
/// fallback instead of leaking English to the user (items 4/10).
String enumLabelAr(Object? value, [String fallback = 'حالة أخرى']) {
  final raw = value is Map
      ? (value['label_ar'] ?? value['value'])
      : value;
  final key = '${raw ?? ''}'.trim().toUpperCase();
  if (key.isEmpty || key == 'NONE' || key == 'NULL') return fallback;
  // A backend-provided Arabic label passes through untouched.
  if (RegExp(r'[\u0600-\u06FF]').hasMatch(key)) return '$raw'.trim();
  const labels = <String, String>{
    'TODO': 'لسه ما بدأتش', 'IN_PROGRESS': 'جارية', 'REVIEW': 'في المراجعة',
    'DONE': 'منجزة', 'BLOCKED': 'متوقفة', 'CANCELLED': 'ملغاة',
    'CANCELED': 'ملغاة', 'ACTIVE': 'نشط', 'INACTIVE': 'غير نشط',
    'PLANNING': 'تخطيط', 'DELIVERED': 'تم التسليم',
    'CLIENT_FEEDBACK': 'تعليق العميل', 'CLOSED': 'مغلق',
    'OPEN': 'مفتوحة', 'ONGOING': 'جاري العمل', 'RESOLVED': 'تم الحل',
    'PENDING': 'قيد المراجعة', 'APPROVED': 'معتمد', 'REJECTED': 'مرفوض',
    'ISSUED': 'مصروفة', 'PARTIALLY_SETTLED': 'قيد التسوية',
    'SETTLED': 'مقفلة', 'RETURNED_GOOD': 'سُلّمت سليمة',
    'RETURNED_DAMAGED': 'تالفة', 'LOST': 'مفقودة',
    'TRANSFERRED': 'محوّلة', 'LOW': 'أولوية عادية',
    'MEDIUM': 'متوسطة', 'HIGH': 'عالية', 'URGENT': 'عاجلة',
    'ONCE': 'مرة واحدة', 'DAILY': 'يوميًا', 'WEEKLY': 'أسبوعيًا',
    'MONTHLY': 'شهريًا', 'CREATE': 'إنشاء', 'UPDATE': 'تعديل',
    'EDIT': 'تعديل', 'DELETE': 'حذف', 'LOGIN': 'تسجيل دخول',
    'LOGOUT': 'تسجيل خروج', 'APPROVE': 'اعتماد', 'REJECT': 'رفض',
    'VIEW': 'عرض', 'USER': 'مستخدم', 'CUSTOMER': 'عميل',
    'INVOICE': 'فاتورة', 'PRODUCT': 'منتج', 'TASK': 'مهمة',
    'PROJECT': 'مشروع', 'LEAD': 'عميل محتمل',
    'VENDORBILL': 'فاتورة مورد', 'VENDOR_BILL': 'فاتورة مورد',
    'EMPLOYEE_ADVANCE': 'سلفة موظف', 'CASH_CUSTODY': 'عهدة نقدية',
    'ITEM_CUSTODY': 'عهدة عينية', 'HR_DECISION': 'قرار موارد بشرية',
    'PURCHASE_ORDER': 'أمر شراء', 'TEXT': 'نصية', 'IMAGE': 'صورة',
    'AUDIO': 'رسالة صوتية', 'VIDEO': 'فيديو', 'DOCUMENT': 'مستند',
    'TEMPLATE': 'قالب', 'INTERACTIVE': 'رسالة تفاعلية',
    'STICKER': 'ملصق', 'LOCATION': 'موقع', 'CONTACTS': 'جهة اتصال',
    'REACTION': 'تفاعل', 'BUTTON': 'زر', 'UNKNOWN': 'رسالة',
  };
  return labels[key] ?? fallback;
}

/// MARSOUD-MOBILE-UX18-01 (items 3+6) — plain Arabic relative
/// date: «اليوم» / «بكرة» / «متأخرة 3 أيام» / «بعد 5 أيام»,
/// never a raw ISO date in a card. [overdueWord] lets a lead
/// follow-up say «متابعة فاتت منذ يومين» instead.
String relativeDateAr(Object? value, {String overdueWord = 'متأخرة'}) {
  final dt = value is DateTime
      ? value
      : DateTime.tryParse('${value ?? ''}');
  if (dt == null) return '';
  final now = DateTime.now();
  final today = DateTime(now.year, now.month, now.day);
  final day = DateTime(dt.year, dt.month, dt.day);
  final diff = day.difference(today).inDays;
  if (diff == 0) return 'اليوم';
  if (diff == 1) return 'بكرة';
  if (diff == -1) return '$overdueWord منذ يوم';
  if (diff < -1) return '$overdueWord منذ ${-diff} أيام';
  if (diff <= 30) return 'بعد $diff أيام';
  return '${dt.year}-${dt.month.toString().padLeft(2, '0')}-'
      '${dt.day.toString().padLeft(2, '0')}';
}
