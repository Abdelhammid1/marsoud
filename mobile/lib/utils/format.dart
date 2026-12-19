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
/// MARSOUD-MOBILE-TRIAL2-20261219 — the full name stays where
/// clarity matters (choosing a currency, labelling an amount
/// field); amounts themselves use [currencyShortAr] below.
String currencyNameAr(Object? code) {
  final key = '${code ?? ''}'.trim().toUpperCase();
  if (key.isEmpty || key == 'NONE' || key == 'NULL') return '';
  return currencyNamesAr[key] ?? key;
}

/// MARSOUD-MOBILE-TRIAL2-20261219 — short Arabic currency labels
/// for amounts everywhere in the app (Abdelhamid: «جنيه مصري»
/// becomes «ج.م», «ريال سعودي» becomes «ر.س»). USD keeps the
/// word «دولار» instead of «د.أ» (that reads as Jordanian dinar)
/// and EUR keeps «يورو», already one short word.
const currencyShortAr = <String, String>{
  'SAR': 'ر.س',
  'EGP': 'ج.م',
  'AED': 'د.إ',
  'USD': 'دولار',
  'EUR': 'يورو',
};

/// Short label for a currency code; unknown codes fall back to
/// the code itself, blank stays blank (same rule as the name).
String currencyShortLabelAr(Object? code) {
  final key = '${code ?? ''}'.trim().toUpperCase();
  if (key.isEmpty || key == 'NONE' || key == 'NULL') return '';
  return currencyShortAr[key] ?? key;
}

final _moneyFmt = NumberFormat('#,##0.##', 'en_US');
final _moneyFmt2 = NumberFormat('#,##0.00', 'en_US');

/// "200,000 ج.م" — amount with separators + short Arabic
/// currency label (MARSOUD-MOBILE-TRIAL2-20261219).
String moneyAr(Object? amount, Object? currencyCode,
    {bool alwaysDecimals = false}) {
  final n = amount is num
      ? amount.toDouble()
      : double.tryParse('${amount ?? ''}') ?? 0;
  final text = alwaysDecimals ? _moneyFmt2.format(n) : _moneyFmt.format(n);
  final cur = currencyShortLabelAr(currencyCode);
  return cur.isEmpty ? text : '$text $cur';
}

/// Number with thousands separators, no currency.
String numberAr(Object? value) {
  final n =
      value is num ? value.toDouble() : double.tryParse('${value ?? ''}') ?? 0;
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
  final raw = value is Map ? (value['label_ar'] ?? value['value']) : value;
  final key = '${raw ?? ''}'.trim().toUpperCase();
  if (key.isEmpty || key == 'NONE' || key == 'NULL') return fallback;
  // A backend-provided Arabic label passes through untouched.
  if (RegExp(r'[\u0600-\u06FF]').hasMatch(key)) return '$raw'.trim();
  const labels = <String, String>{
    'TODO': 'لسه ما بدأتش',
    'IN_PROGRESS': 'جارية',
    'REVIEW': 'في المراجعة',
    'DONE': 'منجزة',
    'BLOCKED': 'متوقفة',
    'CANCELLED': 'ملغاة',
    'CANCELED': 'ملغاة',
    'ACTIVE': 'نشط',
    'INACTIVE': 'غير نشط',
    'PLANNING': 'تخطيط',
    'DELIVERED': 'تم التسليم',
    'CLIENT_FEEDBACK': 'تعليق العميل',
    'CLOSED': 'مغلق',
    'OPEN': 'مفتوحة',
    'ONGOING': 'جاري العمل',
    'RESOLVED': 'تم الحل',
    'PENDING': 'قيد المراجعة',
    'APPROVED': 'معتمد',
    'REJECTED': 'مرفوض',
    'ISSUED': 'مصروفة',
    'PARTIALLY_SETTLED': 'قيد التسوية',
    'SETTLED': 'مقفلة',
    'RETURNED_GOOD': 'سُلّمت سليمة',
    'RETURNED_DAMAGED': 'تالفة',
    'LOST': 'مفقودة',
    'TRANSFERRED': 'محوّلة',
    'LOW': 'أولوية عادية',
    'MEDIUM': 'متوسطة',
    'HIGH': 'عالية',
    'URGENT': 'عاجلة',
    'ONCE': 'مرة واحدة',
    'DAILY': 'يوميًا',
    'WEEKLY': 'أسبوعيًا',
    'MONTHLY': 'شهريًا',
    'CREATE': 'إنشاء',
    'UPDATE': 'تعديل',
    'EDIT': 'تعديل',
    'DELETE': 'حذف',
    'LOGIN': 'تسجيل دخول',
    'LOGOUT': 'تسجيل خروج',
    'APPROVE': 'اعتماد',
    'REJECT': 'رفض',
    'VIEW': 'عرض',
    'USER': 'مستخدم',
    'CUSTOMER': 'عميل',
    'INVOICE': 'فاتورة',
    'PRODUCT': 'منتج',
    'TASK': 'مهمة',
    'PROJECT': 'مشروع',
    'LEAD': 'عميل محتمل',
    'VENDORBILL': 'فاتورة مورد',
    'VENDOR_BILL': 'فاتورة مورد',
    'EMPLOYEE_ADVANCE': 'سلفة موظف',
    'CASH_CUSTODY': 'عهدة نقدية',
    'ITEM_CUSTODY': 'عهدة عينية',
    'HR_DECISION': 'قرار موارد بشرية',
    'PURCHASE_ORDER': 'أمر شراء',
    'TEXT': 'نصية',
    'IMAGE': 'صورة',
    'AUDIO': 'رسالة صوتية',
    'VIDEO': 'فيديو',
    'DOCUMENT': 'مستند',
    'TEMPLATE': 'قالب',
    'INTERACTIVE': 'رسالة تفاعلية',
    'STICKER': 'ملصق',
    'LOCATION': 'موقع',
    'CONTACTS': 'جهة اتصال',
    'REACTION': 'تفاعل',
    'BUTTON': 'زر',
    'UNKNOWN': 'رسالة',
  };
  return labels[key] ?? fallback;
}

/// MARSOUD-MOBILE-UX18-01 (items 3+6) — plain Arabic relative
/// date: «اليوم» / «بكرة» / «متأخرة 3 أيام» / «بعد 5 أيام»,
/// never a raw ISO date in a card. [overdueWord] lets a lead
/// follow-up say «متابعة فاتت منذ يومين» instead.
String relativeDateAr(Object? value,
    {String overdueWord = 'متأخرة', DateTime? nowOverride}) {
  final dt = parseServerDateTime(value);
  if (dt == null) return '';
  final now = nowOverride ?? DateTime.now();
  final today = DateTime(now.year, now.month, now.day);
  final day = DateTime(dt.year, dt.month, dt.day);
  final diff = day.difference(today).inDays;
  if (diff == 0) return 'اليوم';
  if (diff == 1) return 'بكرة';
  if (diff == -1) return '$overdueWord منذ يوم';
  if (diff < -1) return '$overdueWord منذ ${-diff} أيام';
  if (diff <= 30) return 'بعد $diff أيام';
  return dateAr(dt);
}

/// MARSOUD-MOBILE-UX18-01 (item 10) — one Arabic-aware number
/// parser for every amount/quantity field: «١٠٠٠», «۱۰۰۰»,
/// «1,000», «١٬٠٠٠٫٥٠» and «50%» all read correctly instead of
/// silently becoming zero. Returns null for blank/garbage so
/// callers can validate inside the dialog and keep the text.
double? parseArabicNumber(Object? value) {
  if (value is num) return value.toDouble();
  var s = '${value ?? ''}'.trim();
  if (s.isEmpty) return null;
  const digits = {
    '٠': '0',
    '١': '1',
    '٢': '2',
    '٣': '3',
    '٤': '4',
    '٥': '5',
    '٦': '6',
    '٧': '7',
    '٨': '8',
    '٩': '9',
    '۰': '0',
    '۱': '1',
    '۲': '2',
    '۳': '3',
    '۴': '4',
    '۵': '5',
    '۶': '6',
    '۷': '7',
    '۸': '8',
    '۹': '9',
  };
  final buf = StringBuffer();
  for (final ch in s.split('')) {
    buf.write(digits[ch] ?? ch);
  }
  s = buf
      .toString()
      .replaceAll('٬', '')
      .replaceAll(',', '')
      .replaceAll('٫', '.')
      .replaceAll('٪', '')
      .replaceAll('%', '')
      .replaceAll('−', '-')
      .replaceAll(RegExp(r'\s+'), '');
  if (s.isEmpty || s == '-' || s == '.') return null;
  return double.tryParse(s);
}

/// Integer flavour of [parseArabicNumber] (installment counts,
/// fix days…): «٣» reads as 3.
int? parseArabicInt(Object? value) => parseArabicNumber(value)?.round();

const _monthsAr = [
  'يناير',
  'فبراير',
  'مارس',
  'أبريل',
  'مايو',
  'يونيو',
  'يوليو',
  'أغسطس',
  'سبتمبر',
  'أكتوبر',
  'نوفمبر',
  'ديسمبر',
];

/// MARSOUD-MOBILE-REALTIME-01 (Abdelhamid 2026-12-18) — server
/// timestamps are stored UTC and usually arrive naive (no Z /
/// offset). Dart parses a naive string as DEVICE-local, so a
/// just-created item in Asia/Riyadh (UTC+3) read «منذ 3 ساعات».
/// Rule for the whole app: a date-only string stays a plain
/// calendar date; a datetime WITH an offset/Z keeps it; a naive
/// datetime is UTC and converts to device-local for display.
/// DateTime objects pass through (local picks stay local).
DateTime? parseServerDateTime(Object? value) {
  if (value is DateTime) return value;
  var s = '${value ?? ''}'.trim();
  if (s.isEmpty || s.toLowerCase() == 'none' || s.toLowerCase() == 'null') {
    return null;
  }
  s = s.replaceFirst(' ', 'T');
  final dateOnly = RegExp(r'^\d{4}-\d{2}-\d{2}$').hasMatch(s);
  if (dateOnly) return DateTime.tryParse(s);
  final hasZone = s.endsWith('Z') ||
      s.endsWith('z') ||
      RegExp(r'[+-]\d{2}:?\d{2}$').hasMatch(s);
  final parsed = DateTime.tryParse(hasZone ? s : '${s}Z');
  return parsed?.toLocal();
}

DateTime? _asDate(Object? value) => parseServerDateTime(value);

/// «18 ديسمبر 2026» — a plain Arabic date, never raw ISO
/// (item 12). Blank/unparseable stays blank.
String dateAr(Object? value) {
  final dt = _asDate(value);
  if (dt == null) return '';
  return '${dt.day} ${_monthsAr[dt.month - 1]} ${dt.year}';
}

/// «2:30 م» clock part in Arabic.
String timeAr(Object? value) {
  final dt = _asDate(value);
  if (dt == null) return '';
  final h24 = dt.hour;
  final suffix = h24 < 12 ? 'ص' : 'م';
  var h = h24 % 12;
  if (h == 0) h = 12;
  return '$h:${dt.minute.toString().padLeft(2, '0')} $suffix';
}

/// MARSOUD-MOBILE-UX18-01 (item 12) — relative date+time:
/// «اليوم 2:30 م», «بكرة 10:00 ص», «منذ 3 ساعات»,
/// «متأخرة منذ يومين», else «18 ديسمبر 2026».
String relativeDateTimeAr(Object? value,
    {String overdueWord = 'متأخرة', DateTime? nowOverride}) {
  final dt = _asDate(value);
  if (dt == null) return '';
  final now = nowOverride ?? DateTime.now();
  final diffMin = dt.difference(now).inMinutes;
  if (diffMin.abs() < 60 && diffMin != 0) {
    final m = diffMin.abs();
    return diffMin < 0
        ? 'منذ $m ${m == 1 ? 'دقيقة' : 'دقائق'}'
        : 'بعد $m ${m == 1 ? 'دقيقة' : 'دقائق'}';
  }
  final today = DateTime(now.year, now.month, now.day);
  final day = DateTime(dt.year, dt.month, dt.day);
  final diff = day.difference(today).inDays;
  final hasTime = dt.hour != 0 || dt.minute != 0;
  final clock = hasTime ? ' ${timeAr(dt)}' : '';
  if (diff == 0) {
    final h = diffMin.abs() ~/ 60;
    if (diffMin < 0 && h >= 1) {
      return 'منذ $h ${h == 1 ? 'ساعة' : 'ساعات'}';
    }
    return 'اليوم$clock';
  }
  if (diff == 1) return 'بكرة$clock';
  if (diff == -1) return 'أمس$clock';
  if (diff < -1 && diff >= -30) {
    return '$overdueWord منذ ${-diff} أيام';
  }
  if (diff > 1 && diff <= 30) return 'بعد $diff أيام$clock';
  return '${dateAr(dt)}$clock';
}

/// MARSOUD-MOBILE-UX18-01 (item 12) — company role in Arabic,
/// mirroring app/services/permissions.py ROLE_LABELS_AR. A
/// backend label_ar passes through; unknown codes become a
/// plain fallback instead of leaking «employee».
String roleLabelAr(Object? value) {
  final raw = value is Map
      ? (value['role_label_ar'] ?? value['label_ar'] ?? value['role'])
      : value;
  final key = '${raw ?? ''}'.trim().toLowerCase();
  if (key.isEmpty || key == 'none' || key == 'null') return 'عضو الشركة';
  if (RegExp(r'[\u0600-\u06FF]').hasMatch(key)) return '$raw'.trim();
  const labels = <String, String>{
    'owner': 'مالك',
    'admin': 'مدير',
    'ceo': 'رئيس تنفيذي',
    'accountant': 'محاسب',
    'hr_manager': 'مدير الموارد البشرية',
    'sales_manager': 'مدير مبيعات',
    'sales_rep': 'مندوب مبيعات',
    'project_manager': 'مدير مشروع',
    'team_member': 'عضو فريق',
    'employee': 'موظف',
    'viewer': 'مشاهد',
    'client': 'عميل',
    'support_agent': 'موظف دعم فني',
  };
  return labels[key] ?? 'عضو الشركة';
}

/// MARSOUD-MOBILE-UX18-01 (item 16, 2026-12-18) — request age
/// badge: «منذ ساعة» / «منذ 3 أيام» / «منذ أسبوعين», plain
/// Arabic, never a raw timestamp. Server timestamps are UTC
/// naive; parse as UTC then compare in local time.
String ageAr(Object? value, {DateTime? nowOverride}) {
  final dt = parseServerDateTime(value);
  if (dt == null) return '';
  final diff = (nowOverride ?? DateTime.now()).difference(dt);
  if (diff.isNegative || diff.inMinutes < 2) return 'الآن';
  if (diff.inMinutes < 60) {
    final m = diff.inMinutes;
    return 'منذ $m ${m == 1 ? 'دقيقة' : 'دقائق'}';
  }
  if (diff.inHours < 24) {
    final h = diff.inHours;
    return h == 1
        ? 'منذ ساعة'
        : h == 2
            ? 'منذ ساعتين'
            : 'منذ $h ساعات';
  }
  final d = diff.inDays;
  if (d == 1) return 'منذ يوم';
  if (d == 2) return 'منذ يومين';
  if (d < 7) return 'منذ $d أيام';
  if (d < 14) return 'منذ أسبوع';
  if (d < 30) return 'منذ ${d ~/ 7} أسابيع';
  return 'منذ ${dateAr(dt)}';
}
