// MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, items 8+9) — the web
// lead page's actions on mobile: next-step suggestion, suggested
// WhatsApp message (username or phone, explicit confirmation before
// opening WhatsApp + logging), quick follow-up, edit/delete,
// comments with @mentions, extra contacts, linked customer +
// invoices, and conversion to a project once won.
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/crm_repository.dart';
import '../../data/mobile_extras_repository.dart';
import '../../utils/format.dart';
import '../../widgets/mention_field.dart';
import '../../data/realtime.dart';
import '../../widgets/section_card.dart';

final _leadActionsProvider = FutureProvider.autoDispose
    .family<Map<String, dynamic>, int>((ref, id) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.leads);
  return ref.watch(mobileExtrasRepoProvider).leadActions(id);
});

final _leadOptionsProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) {
  ref.keepAliveFor(const Duration(minutes: 5));
  return ref.watch(mobileExtrasRepoProvider).leadOptions();
});

class LeadActionsPanel extends ConsumerStatefulWidget {
  final Map<String, dynamic> lead;
  final VoidCallback onChanged;
  const LeadActionsPanel(
      {super.key, required this.lead, required this.onChanged});

  @override
  ConsumerState<LeadActionsPanel> createState() =>
      _LeadActionsPanelState();
}

class _LeadActionsPanelState extends ConsumerState<LeadActionsPanel> {
  final _comment = TextEditingController();
  bool _busy = false;
  // أ3 optimistic local state + file-center fold.
  final List<Map<String, dynamic>> _localComments = [];
  String? _followupLocal;
  bool _contactedLocal = false;
  bool _filesExpanded = false;

  int get _id => (widget.lead['id'] as num).toInt();

  @override
  void dispose() {
    _comment.dispose();
    super.dispose();
  }

  void _refresh() {
    // أ3: the write already bumped the leads surface centrally
    // (list/CRM/يومي/detail refresh behind stale data); a
    // second explicit invalidate would double-fetch.
    widget.onChanged();
  }

  void _snack(String msg, {bool error = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text(msg),
      backgroundColor: error ? Colors.red.shade600 : null,
    ));
  }

  Future<void> _run(Future<void> Function() fn,
      {String? success}) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await fn();
      if (success != null) _snack(success);
      _refresh();
    } catch (e) {
      _snack(arabicErrorMessage(e), error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<bool> _confirm(String title, String body,
      {String action = 'تأكيد'}) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: Text(title),
        content: Text(body),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('إلغاء')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: Text(action)),
        ],
      ),
    );
    return ok == true;
  }

  String get _waTarget {
    final user = textOr(widget.lead['whatsapp_username']);
    if (user.isNotEmpty) return user.replaceFirst('@', '');
    return (widget.lead['phone'] ?? '')
        .toString()
        .replaceAll(RegExp(r'[^0-9]'), '');
  }

  Future<void> _whatsapp(Map<String, dynamic>? suggestion) async {
    final ctrl = TextEditingController(
        text: (suggestion?['text'] ?? '').toString());
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('رسالة واتساب مقترحة'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              'ستُفتح محادثة واتساب مع '
              '${textOr(widget.lead['client_name'], 'العميل')} '
              'بالنص التالي، ويمكنك تعديله قبل الإرسال من واتساب نفسه. '
              'سيُسجَّل التواصل في أنشطة العميل المحتمل.',
              style: const TextStyle(
                  fontSize: 12.5,
                  color: BrandColors.slate500,
                  height: 1.6),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: ctrl,
              minLines: 4,
              maxLines: 8,
              decoration:
                  const InputDecoration(labelText: 'نص الرسالة'),
            ),
          ],
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('إلغاء')),
          FilledButton.icon(
            onPressed: () => Navigator.pop(ctx, true),
            icon: const Icon(Icons.chat_bubble_outline, size: 18),
            label: const Text('فتح واتساب'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    setState(() => _contactedLocal = true);
    final target = _waTarget;
    if (target.isEmpty) {
      _snack('لا يوجد رقم هاتف أو اسم مستخدم واتساب لهذا العميل.',
          error: true);
      return;
    }
    final text = ctrl.text.trim();
    final uri = Uri.parse(
        'https://wa.me/$target?text=${Uri.encodeComponent(text)}');
    await _run(() async {
      await ref.read(mobileExtrasRepoProvider).leadWhatsappClick(
            _id,
            waText: text,
            waKind: suggestion?['kind']?.toString(),
          );
      final opened =
          await launchUrl(uri, mode: LaunchMode.externalApplication);
      if (!opened) {
        throw StateError('تعذّر فتح واتساب على هذا الجهاز.');
      }
    }, success: 'تم تسجيل التواصل وفتح واتساب.');
  }

  Future<void> _followup({int? days, DateTime? date}) {
    setState(() => _followupLocal = date != null
        ? 'المتابعة: ${relativeDateTimeAr(date)}'
        : 'المتابعة بعد $days ${days == 1 ? 'يوم' : 'أيام'}');
    return _run(
      () async => ref.read(mobileExtrasRepoProvider).leadFollowup(
            _id,
            days: days,
            date: date?.toIso8601String(),
          ),
      success: 'تمت جدولة المتابعة.',
    );
  }

  Future<void> _pickFollowupDate() async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      firstDate: now,
      lastDate: now.add(const Duration(days: 365)),
      initialDate: now.add(const Duration(days: 1)),
    );
    if (picked != null) {
      await _followup(
          date: DateTime(picked.year, picked.month, picked.day, 10));
    }
  }

  Future<void> _delete() async {
    final name = textOr(widget.lead['client_name'], 'هذا العميل');
    if (!await _confirm(
        'حذف العميل المحتمل',
        'سيُحذف «$name» من قوائم العملاء المحتملين. '
            'لن يُحذف أي عميل فعلي أو فاتورة مرتبطة به.',
        action: 'حذف')) {
      return;
    }
    await _run(
      () async =>
          ref.read(mobileExtrasRepoProvider).deleteLead(_id),
      success: 'تم حذف العميل المحتمل.',
    );
    if (mounted) context.go('/leads');
  }

  Future<void> _edit(Map<String, dynamic> actions) async {
    final lead = widget.lead;
    final name = TextEditingController(
        text: textOr(lead['client_name']));
    final phone =
        TextEditingController(text: textOr(lead['phone']));
    final email =
        TextEditingController(text: textOr(lead['email']));
    final wa = TextEditingController(
        text: textOr(lead['whatsapp_username']));
    final service = TextEditingController(
        text: textOr(lead['service_needed']));
    final expected = TextEditingController(
        text: lead['expected_value']?.toString() ?? '');
    final notes = TextEditingController(text: textOr(lead['notes']));
    final meeting = TextEditingController(
        text: textOr(lead['meeting_notes']));
    final request = TextEditingController(
        text: textOr(lead['request_description']));
    final sales = TextEditingController(
        text: textOr(lead['sales_action_required']));
    final systems = <String>{
      ...((actions['systems'] as List?) ?? const [])
          .map((e) => e.toString())
    };
    var industry = textOr(actions['industry']);
    var ideaStage = textOr(actions['idea_stage']);
    final options =
        ref.read(_leadOptionsProvider).valueOrNull ?? const {};
    List<String> labels(String key) =>
        ((options[key] as List?) ?? const [])
            .map((e) => e.toString())
            .toList();

    final ok = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheet) => Padding(
          padding: EdgeInsets.fromLTRB(
              18, 4, 18, MediaQuery.of(ctx).viewInsets.bottom + 22),
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text('تعديل العميل المحتمل',
                    style: TextStyle(
                        fontSize: 17,
                        fontWeight: FontWeight.w800,
                        color: BrandColors.navy900)),
                const SizedBox(height: 14),
                _field(name, 'اسم العميل *'),
                _field(phone, 'رقم الهاتف *',
                    keyboard: TextInputType.phone),
                _field(email, 'البريد الإلكتروني',
                    keyboard: TextInputType.emailAddress),
                _field(wa, 'اسم مستخدم واتساب (بدون @)'),
                _field(service, 'الخدمة المطلوبة'),
                _field(expected, 'القيمة المتوقعة',
                    keyboard: const TextInputType.numberWithOptions(
                        decimal: true)),
                if (labels('systems').isNotEmpty) ...[
                  const _Label('الأنظمة المطلوبة'),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final s in labels('systems'))
                        FilterChip(
                          label: Text(s),
                          selected: systems.contains(s),
                          onSelected: (v) => setSheet(() =>
                              v ? systems.add(s) : systems.remove(s)),
                        ),
                    ],
                  ),
                  const SizedBox(height: 12),
                ],
                _dropdown('المجال', industry, labels('industries'),
                    (v) => setSheet(() => industry = v ?? '')),
                _dropdown('مرحلة الفكرة', ideaStage,
                    labels('idea_stages'),
                    (v) => setSheet(() => ideaStage = v ?? '')),
                _field(request, 'وصف طلب العميل', lines: 3),
                _field(notes, 'ملاحظات', lines: 3),
                _field(meeting, 'ملاحظات الاجتماع', lines: 3),
                _field(sales, 'إجراء مطلوب من المبيعات', lines: 2),
                const SizedBox(height: 8),
                FilledButton.icon(
                  onPressed: () => Navigator.pop(ctx, true),
                  icon: const Icon(Icons.check),
                  label: const Text('حفظ التعديلات'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
    if (ok != true) return;
    await _run(
      () async => ref.read(mobileExtrasRepoProvider).updateLead(_id, {
        'client_name': name.text.trim(),
        'phone': phone.text.trim(),
        'email': email.text.trim(),
        'whatsapp_username': wa.text.trim(),
        'service_needed': service.text.trim(),
        'expected_value': parseArabicNumber(expected.text.trim()),
        'systems_needed': systems.toList(),
        'industry': industry,
        'idea_stage': ideaStage,
        'request_description': request.text.trim(),
        'notes': notes.text.trim(),
        'meeting_notes': meeting.text.trim(),
        'sales_action_required': sales.text.trim(),
      }),
      success: 'تم حفظ تعديلات العميل المحتمل.',
    );
  }

  Widget _field(TextEditingController c, String label,
          {int lines = 1, TextInputType? keyboard}) =>
      Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: TextField(
          controller: c,
          minLines: lines,
          maxLines: lines == 1 ? 1 : lines + 2,
          keyboardType: keyboard,
          decoration: InputDecoration(labelText: label),
        ),
      );

  Widget _dropdown(String label, String value, List<String> items,
      ValueChanged<String?> onChanged) {
    if (items.isEmpty) return const SizedBox.shrink();
    final all = {...items, if (value.isNotEmpty) value}.toList();
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: DropdownButtonFormField<String>(
        isExpanded: true,
        initialValue: value.isEmpty ? null : value,
        decoration: InputDecoration(labelText: label),
        items: [
          for (final item in all)
            DropdownMenuItem(value: item, child: Text(item)),
        ],
        onChanged: onChanged,
      ),
    );
  }

  Future<void> _addContact() async {
    final name = TextEditingController();
    final role = TextEditingController();
    final phone = TextEditingController();
    final email = TextEditingController();
    var primary = false;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialog) => AlertDialog(
          scrollable: true,
          title: const Text('إضافة جهة اتصال'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              _field(name, 'الاسم *'),
              _field(role, 'الدور / المسمى'),
              _field(phone, 'الهاتف',
                  keyboard: TextInputType.phone),
              _field(email, 'البريد',
                  keyboard: TextInputType.emailAddress),
              CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('جهة الاتصال الأساسية'),
                value: primary,
                onChanged: (v) =>
                    setDialog(() => primary = v ?? false),
              ),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('إلغاء')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('إضافة')),
          ],
        ),
      ),
    );
    if (ok != true || name.text.trim().isEmpty) return;
    await _run(
      () async =>
          ref.read(mobileExtrasRepoProvider).addLeadContact(_id, {
        'name': name.text.trim(),
        'role': role.text.trim(),
        'phone': phone.text.trim(),
        'email': email.text.trim(),
        'is_primary': primary,
      }),
      success: 'تمت إضافة جهة الاتصال.',
    );
  }

  Future<void> _linkCustomer() async {
    Map<String, dynamic> data;
    try {
      data = await ref.read(crmRepoProvider).customers(limit: 100);
    } catch (e) {
      _snack(arabicErrorMessage(e), error: true);
      return;
    }
    if (!mounted) return;
    final customers = ((data['customers'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final picked = await showModalBottomSheet<int?>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (ctx) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 20),
          children: [
            const Text('ربط بعميل فعلي',
                style: TextStyle(
                    fontSize: 17, fontWeight: FontWeight.w800)),
            const SizedBox(height: 8),
            ListTile(
              leading: const Icon(Icons.link_off),
              title: const Text('بدون ربط'),
              onTap: () => Navigator.pop(ctx, -1),
            ),
            for (final c in customers)
              ListTile(
                leading: const Icon(Icons.person_outline),
                title: Text(textOr(c['name'], 'عميل')),
                subtitle: hasText(c['phone'])
                    ? Text(textOr(c['phone']))
                    : null,
                onTap: () =>
                    Navigator.pop(ctx, (c['id'] as num).toInt()),
              ),
          ],
        ),
      ),
    );
    if (picked == null) return;
    await _run(
      () async => ref
          .read(mobileExtrasRepoProvider)
          .linkLeadCustomer(_id, picked < 0 ? null : picked),
      success: picked < 0
          ? 'تم إلغاء ربط العميل.'
          : 'تم ربط العميل المحتمل بالعميل الفعلي.',
    );
  }

  Future<void> _convert() async {
    final projectName = TextEditingController(
        text:
            'مشروع: ${textOr(widget.lead['service_needed'])} — ${textOr(widget.lead['client_name'])}');
    final projectType = TextEditingController(
        text: textOr(widget.lead['service_needed']));
    var start = DateTime.now();
    var end = start.add(const Duration(days: 30));
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialog) => AlertDialog(
          scrollable: true,
          title: const Text('تحويل إلى مشروع'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'سيُنشأ مشروع وعميل فعلي من هذا العميل المحتمل. '
                'راجع البيانات ثم أكّد.',
                style: TextStyle(height: 1.6),
              ),
              const SizedBox(height: 12),
              _field(projectName, 'اسم المشروع'),
              _field(projectType, 'نوع المشروع'),
              OutlinedButton.icon(
                onPressed: () async {
                  final p = await showDatePicker(
                    context: ctx,
                    firstDate: DateTime.now()
                        .subtract(const Duration(days: 365)),
                    lastDate: DateTime.now()
                        .add(const Duration(days: 365 * 3)),
                    initialDate: start,
                  );
                  if (p != null) setDialog(() => start = p);
                },
                icon: const Icon(Icons.event_outlined),
                label: Text('البداية: ${_date(start)}'),
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                onPressed: () async {
                  final p = await showDatePicker(
                    context: ctx,
                    firstDate: start,
                    lastDate: DateTime.now()
                        .add(const Duration(days: 365 * 5)),
                    initialDate: end.isAfter(start) ? end : start,
                  );
                  if (p != null) setDialog(() => end = p);
                },
                icon: const Icon(Icons.event_available_outlined),
                label: Text('النهاية: ${_date(end)}'),
              ),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('إلغاء')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('تأكيد التحويل')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    int? projectId;
    await _run(() async {
      final r = await ref.read(mobileExtrasRepoProvider).convertLead(
        _id,
        {
          'project_name': projectName.text.trim(),
          'project_type': projectType.text.trim(),
          'start_date': start.toIso8601String(),
          'end_date': end.toIso8601String(),
        },
      );
      projectId = ((r['project'] as Map?)?['id'] as num?)?.toInt();
    }, success: 'تم تحويل العميل المحتمل إلى مشروع.');
    if (mounted && projectId != null) {
      context.push('/projects/$projectId');
    }
  }


  Future<void> _openFile(Map<String, dynamic> file) async {
    final url = textOr(file['url']);
    final uri = Uri.tryParse(url);
    if (uri == null || url.isEmpty) {
      _snack('رابط الملف غير متاح.', error: true);
      return;
    }
    final opened =
        await launchUrl(uri, mode: LaunchMode.externalApplication);
    if (!opened) _snack('تعذّر فتح الملف.', error: true);
  }

  Future<void> _uploadLeadFile(Map<String, dynamic> kind) async {
    final picked = await FilePicker.platform
        .pickFiles(allowMultiple: false, withData: false);
    if (picked == null || picked.files.isEmpty) return;
    final file = picked.files.first;
    if (file.path == null || file.path!.isEmpty || !mounted) return;
    final statuses = ((kind['statuses'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    String? status = statuses.isEmpty
        ? null
        : textOr(statuses.first['value']);
    final amount = TextEditingController();
    final note = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          scrollable: true,
          title: Text('رفع ${textOr(kind['one_ar'], 'ملف')}'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(file.name,
                  style: const TextStyle(fontWeight: FontWeight.w700)),
              if (statuses.isNotEmpty) ...[
                const SizedBox(height: 12),
                DropdownButtonFormField<String?>(
                  isExpanded: true,
                  initialValue: status,
                  decoration:
                      const InputDecoration(labelText: 'الحالة'),
                  items: [
                    for (final st in statuses)
                      DropdownMenuItem<String?>(
                        value: textOr(st['value']),
                        child: Text(textOr(st['label_ar'], 'حالة')),
                      ),
                  ],
                  onChanged: (v) => setLocal(() => status = v),
                ),
              ],
              if (kind['has_amount'] == true) ...[
                const SizedBox(height: 12),
                TextField(
                  controller: amount,
                  keyboardType: const TextInputType.numberWithOptions(
                      decimal: true),
                  decoration: const InputDecoration(
                      labelText: 'المبلغ (اختياري)'),
                ),
              ],
              const SizedBox(height: 12),
              TextField(
                controller: note,
                minLines: 2,
                maxLines: 4,
                decoration: const InputDecoration(
                    labelText: 'ملاحظة (اختياري)'),
              ),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('إلغاء')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('رفع الملف')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    await _run(
      () async => ref.read(mobileExtrasRepoProvider).uploadLeadFile(
            _id,
            textOr(kind['kind']),
            filePath: file.path!,
            filename: file.name,
            status: status,
            amount: parseArabicNumber(amount.text)?.toString() ?? '',
            note: note.text,
          ),
      success: 'تم رفع الملف.',
    );
  }

  Future<void> _editLeadFile(
      Map<String, dynamic> kind, Map<String, dynamic> file) async {
    final statuses = ((kind['statuses'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    String? status = textOr(file['status']);
    if (!statuses.any((st) => textOr(st['value']) == status)) {
      status = statuses.isEmpty ? null : textOr(statuses.first['value']);
    }
    final amount = TextEditingController(
        text: file['amount']?.toString() ?? '');
    final note =
        TextEditingController(text: textOr(file['note']));
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          scrollable: true,
          title: Text('تعديل ${textOr(kind['one_ar'], 'الملف')}'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(textOr(file['name'], 'ملف'),
                  style: const TextStyle(fontWeight: FontWeight.w700)),
              if (statuses.isNotEmpty) ...[
                const SizedBox(height: 12),
                DropdownButtonFormField<String?>(
                  isExpanded: true,
                  initialValue: status,
                  decoration:
                      const InputDecoration(labelText: 'الحالة'),
                  items: [
                    for (final st in statuses)
                      DropdownMenuItem<String?>(
                        value: textOr(st['value']),
                        child: Text(textOr(st['label_ar'], 'حالة')),
                      ),
                  ],
                  onChanged: (v) => setLocal(() => status = v),
                ),
              ],
              if (kind['has_amount'] == true) ...[
                const SizedBox(height: 12),
                TextField(
                  controller: amount,
                  keyboardType: const TextInputType.numberWithOptions(
                      decimal: true),
                  decoration: const InputDecoration(
                      labelText: 'المبلغ (اختياري)'),
                ),
              ],
              const SizedBox(height: 12),
              TextField(
                controller: note,
                minLines: 2,
                maxLines: 4,
                decoration: const InputDecoration(
                    labelText: 'ملاحظة (اختياري)'),
              ),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('إلغاء')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('حفظ')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    await _run(
      () async => ref.read(mobileExtrasRepoProvider).updateLeadFile(
            _id,
            (file['id'] as num).toInt(),
            {
              if (status != null) 'status': status,
              if (kind['has_amount'] == true)
                'amount': parseArabicNumber(amount.text)?.toString() ?? '',
              'note': note.text.trim(),
            },
          ),
      success: 'تم حفظ بيانات الملف.',
    );
  }

  Future<void> _scheduleWhatsappFollowup(
      List<Map<String, dynamic>> templates) async {
    if (templates.isEmpty) return;
    int? templateId = (templates.first['id'] as num).toInt();
    DateTime when = DateTime.now().add(const Duration(days: 1));
    when = DateTime(when.year, when.month, when.day, 10);
    final params = <TextEditingController>[];
    void syncParams() {
      final t = templates.where(
          (e) => (e['id'] as num?)?.toInt() == templateId);
      final count = t.isEmpty
          ? 0
          : ((t.first['variables'] as List?) ?? const []).length;
      while (params.length < count) {
        params.add(TextEditingController());
      }
      while (params.length > count) {
        params.removeLast().dispose();
      }
    }

    syncParams();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          scrollable: true,
          title: const Text('جدولة متابعة واتساب'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'ستُرسل رسالة القالب المعتمد في الموعد المحدد، '
                'وتُلغى تلقائيًا لو ردّ العميل قبلها. '
                'لن تُرسل أي رسالة الآن.',
                style: TextStyle(height: 1.65),
              ),
              const SizedBox(height: 12),
              DropdownButtonFormField<int?>(
                isExpanded: true,
                initialValue: templateId,
                decoration:
                    const InputDecoration(labelText: 'القالب المعتمد'),
                items: [
                  for (final t in templates)
                    DropdownMenuItem<int?>(
                      value: (t['id'] as num).toInt(),
                      child: Text(
                          '${textOr(t['title_ar'], textOr(t['name'], 'قالب'))} — ${textOr(t['category_label_ar'], 'واتساب')}'),
                    ),
                ],
                onChanged: (v) => setLocal(() {
                  templateId = v;
                  syncParams();
                }),
              ),
              for (var i = 0; i < params.length; i++) ...[
                const SizedBox(height: 10),
                TextField(
                  controller: params[i],
                  decoration: InputDecoration(
                      labelText: 'متغير القالب ${i + 1}'),
                ),
              ],
              const SizedBox(height: 12),
              OutlinedButton.icon(
                onPressed: () async {
                  final now = DateTime.now();
                  final date = await showDatePicker(
                    context: ctx,
                    firstDate: now,
                    lastDate: now.add(const Duration(days: 365)),
                    initialDate: when,
                  );
                  if (date == null || !ctx.mounted) return;
                  final time = await showTimePicker(
                    context: ctx,
                    initialTime: TimeOfDay.fromDateTime(when),
                  );
                  setLocal(() => when = DateTime(
                        date.year,
                        date.month,
                        date.day,
                        time?.hour ?? 10,
                        time?.minute ?? 0,
                      ));
                },
                icon: const Icon(Icons.schedule_outlined),
                label: Text(
                    'الموعد: ${_date(when)} ${when.hour.toString().padLeft(2, '0')}:${when.minute.toString().padLeft(2, '0')}'),
              ),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('إلغاء')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('تأكيد الجدولة')),
          ],
        ),
      ),
    );
    if (ok != true || templateId == null) return;
    await _run(
      () async =>
          ref.read(mobileExtrasRepoProvider)
              .scheduleLeadWhatsappFollowup(_id, {
        'template_id': templateId,
        'scheduled_at': when.toIso8601String(),
        'params': [for (final c in params) c.text.trim()],
        'respect_work_hours': true,
      }),
      success: 'تمت جدولة متابعة واتساب.',
    );
  }

  String _date(DateTime d) =>
      '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

  String _invoiceStatus(Object? raw) => switch ('$raw') {
        'draft' => 'مسودة',
        'sent' => 'مرسلة',
        'partial' || 'partially_paid' => 'مدفوعة جزئيًا',
        'paid' => 'مدفوعة',
        'overdue' => 'متأخرة',
        'cancelled' || 'canceled' => 'ملغاة',
        _ => 'حالة أخرى',
      };

  @override
  Widget build(BuildContext context) {
    ref.watch(_leadOptionsProvider);
    final async = ref.watch(_leadActionsProvider(_id));
    return async.when(
      loading: () => const SectionCard(
        icon: Icons.bolt_outlined,
        title: 'إجراءات العميل المحتمل',
        child: Padding(
          padding: EdgeInsets.symmetric(vertical: 18),
          child: Center(child: CircularProgressIndicator()),
        ),
      ),
      error: (e, _) => SectionCard(
        icon: Icons.bolt_outlined,
        title: 'إجراءات العميل المحتمل',
        subtitle: arabicErrorMessage(e),
        child: OutlinedButton.icon(
          onPressed: () =>
              ref.invalidate(_leadActionsProvider(_id)),
          icon: const Icon(Icons.refresh),
          label: const Text('حاول مرة أخرى'),
        ),
      ),
      data: (actions) {
        final next = (actions['next_step'] as Map?)
            ?.cast<String, dynamic>();
        final suggestion = (actions['whatsapp_suggestion'] as Map?)
            ?.cast<String, dynamic>();
        final contacts = ((actions['contacts'] as List?) ?? const [])
            .cast<Map<String, dynamic>>();
        final serverComments =
            ((actions['comments'] as List?) ?? const [])
                .cast<Map<String, dynamic>>();
        final comments = [
          ...serverComments,
          for (final c in _localComments)
            if (!serverComments
                .any((x) => '${x['content']}' == '${c['content']}'))
              c,
        ];
        final invoices = ((actions['invoices'] as List?) ?? const [])
            .cast<Map<String, dynamic>>();
        final systems = ((actions['systems'] as List?) ?? const [])
            .map((e) => e.toString())
            .where((e) => e.isNotEmpty)
            .toList();
        final linkedId =
            (actions['linked_customer_id'] as num?)?.toInt();
        final converted = actions['is_converted'] == true;
        final fileKinds = ((actions['files'] as List?) ?? const [])
            .cast<Map<String, dynamic>>();
        final waFollowups =
            ((actions['whatsapp_followups'] as List?) ?? const [])
                .cast<Map<String, dynamic>>();
        final waTemplates =
            ((actions['whatsapp_templates'] as List?) ?? const [])
                .cast<Map<String, dynamic>>();
        final status = textOr(widget.lead['status']);
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (next != null) ...[
              _NextStepBanner(next: next),
              const SizedBox(height: 12),
            ],
            SectionCard(
              icon: Icons.bolt_outlined,
              title: 'إجراءات سريعة',
              subtitle: 'نفس إجراءات صفحة العميل المحتمل على الويب.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  FilledButton.icon(
                    onPressed:
                        _busy ? null : () => _whatsapp(suggestion),
                    icon: const Icon(Icons.chat_bubble_outline),
                    label: Text(suggestion == null
                        ? 'مراسلة واتساب'
                        : 'إرسال رسالة واتساب المقترحة'),
                  ),
                  if (_contactedLocal || _followupLocal != null) ...[
                    const SizedBox(height: 10),
                    Wrap(spacing: 6, runSpacing: 6, children: [
                      if (_contactedLocal)
                        const Chip(
                          avatar: Icon(Icons.check_circle,
                              size: 16,
                              color: BrandColors.emerald700),
                          label: Text('تم التواصل'),
                        ),
                      if (_followupLocal != null)
                        Chip(
                          avatar: const Icon(Icons.event_note,
                              size: 16),
                          label: Text(_followupLocal!),
                        ),
                    ]),
                  ],
                  const SizedBox(height: 10),
                  const _Label('جدولة متابعة سريعة'),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final (label, days) in const [
                        ('بكرة', 1),
                        ('بعد 3 أيام', 3),
                        ('بعد أسبوع', 7),
                        ('بعد أسبوعين', 14),
                      ])
                        ActionChip(
                          avatar: const Icon(Icons.event_note,
                              size: 16),
                          label: Text(label),
                          onPressed: _busy
                              ? null
                              : () => _followup(days: days),
                        ),
                      ActionChip(
                        avatar: const Icon(
                            Icons.calendar_month_outlined,
                            size: 16),
                        label: const Text('اختيار تاريخ'),
                        onPressed: _busy ? null : _pickFollowupDate,
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      OutlinedButton.icon(
                        onPressed:
                            _busy ? null : () => _edit(actions),
                        icon: const Icon(Icons.edit_outlined),
                        label: const Text('تعديل'),
                      ),
                      OutlinedButton.icon(
                        onPressed: _busy ? null : _linkCustomer,
                        icon: const Icon(Icons.link_outlined),
                        label: Text(linkedId == null
                            ? 'ربط بعميل فعلي'
                            : 'تغيير العميل المرتبط'),
                      ),
                      if (status == 'WON' && !converted)
                        FilledButton.tonalIcon(
                          onPressed: _busy ? null : _convert,
                          icon: const Icon(Icons.rocket_launch_outlined),
                          label: const Text('تحويل إلى مشروع'),
                        ),
                      OutlinedButton.icon(
                        onPressed: _busy ? null : _delete,
                        style: OutlinedButton.styleFrom(
                            foregroundColor: BrandColors.red700),
                        icon: const Icon(Icons.delete_outline),
                        label: const Text('حذف'),
                      ),
                    ],
                  ),
                  if (systems.isNotEmpty ||
                      hasText(actions['industry']) ||
                      hasText(actions['idea_stage'])) ...[
                    const SizedBox(height: 14),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        for (final s in systems)
                          Chip(
                            avatar: const Icon(Icons.apps_outlined,
                                size: 16),
                            label: Text(s),
                          ),
                        if (hasText(actions['industry']))
                          Chip(
                            avatar: const Icon(Icons.business_outlined,
                                size: 16),
                            label: Text(textOr(actions['industry'])),
                          ),
                        if (hasText(actions['idea_stage']))
                          Chip(
                            avatar: const Icon(Icons.lightbulb_outline,
                                size: 16),
                            label: Text(textOr(actions['idea_stage'])),
                          ),
                      ],
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 12),
            SectionCard(
              icon: Icons.folder_outlined,
              title: 'مركز ملفات العميل المحتمل',
              subtitle:
                  'عروض الأسعار والعقود والفواتير والمستندات، بنفس أقسام الويب.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  // طلب عبدالحميد: أول قسمين ظاهرين والباقي
                  // مطوي خلف زر واحد.
                  for (var ki = 0; ki < fileKinds.length; ki++)
                    if (_filesExpanded || ki < 2) ...[
                      Builder(builder: (context) {
                        final kind = fileKinds[ki];
                        return Column(
                          crossAxisAlignment:
                              CrossAxisAlignment.stretch,
                          children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            textOr(kind['label_ar'], 'ملفات'),
                            style: const TextStyle(
                                fontWeight: FontWeight.w800,
                                color: BrandColors.navy900),
                          ),
                        ),
                        if (actions['can_manage_files'] == true)
                          TextButton.icon(
                            onPressed: _busy
                                ? null
                                : () => _uploadLeadFile(kind),
                            icon: const Icon(Icons.upload_file_outlined),
                            label: Text(
                                'رفع ${textOr(kind['one_ar'], 'ملف')}'),
                          ),
                      ],
                    ),
                    if (((kind['items'] as List?) ?? const []).isEmpty)
                      const Padding(
                        padding: EdgeInsets.only(bottom: 8),
                        child: Text('لا توجد ملفات هنا بعد.',
                            style: TextStyle(
                                color: BrandColors.slate500,
                                fontSize: 12)),
                      )
                    else
                      for (final file in ((kind['items'] as List?) ??
                              const [])
                          .cast<Map<String, dynamic>>())
                        ListTile(
                          contentPadding: EdgeInsets.zero,
                          leading:
                              const Icon(Icons.description_outlined),
                          title: Text(textOr(file['name'], 'ملف')),
                          subtitle: Text([
                            textOr(file['status_label_ar']),
                            if (file['amount'] != null)
                              moneyAr(file['amount'],
                                  actions['currency']),
                            if (hasText(file['note']))
                              textOr(file['note']),
                          ].where((e) => e.isNotEmpty).join(' · ')),
                          trailing: Wrap(
                            spacing: 2,
                            children: [
                              IconButton(
                                tooltip: 'فتح الملف',
                                icon: const Icon(Icons.open_in_new),
                                onPressed: () => _openFile(file),
                              ),
                              if (actions['can_manage_files'] ==
                                  true)
                                IconButton(
                                  tooltip: 'تعديل الحالة والمبلغ',
                                  icon:
                                      const Icon(Icons.edit_outlined),
                                  onPressed: _busy
                                      ? null
                                      : () =>
                                          _editLeadFile(kind, file),
                                ),
                            ],
                          ),
                          onTap: () => _openFile(file),
                        ),
                    if (kind['has_amount'] == true &&
                        ((kind['total'] as num?) ?? 0) > 0)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 8),
                        child: Text(
                          'الإجمالي ${moneyAr(kind['total'], actions['currency'])}'
                          ' · المدفوع ${moneyAr(kind['paid'], actions['currency'])}',
                          style: const TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 12,
                              fontWeight: FontWeight.w700),
                        ),
                      ),
                    const Divider(height: 18),
                          ],
                        );
                      }),
                    ],
                  if (fileKinds.length > 2)
                    Align(
                      alignment: AlignmentDirectional.centerStart,
                      child: TextButton.icon(
                        onPressed: () => setState(
                            () => _filesExpanded = !_filesExpanded),
                        icon: Icon(_filesExpanded
                            ? Icons.expand_less
                            : Icons.expand_more),
                        label: Text(_filesExpanded
                            ? 'طيّ باقي أقسام الملفات'
                            : 'عرض باقي أقسام الملفات (${fileKinds.length - 2})'),
                      ),
                    ),
                ],
              ),
            ),
            if (actions['can_whatsapp_followup'] == true) ...[
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.schedule_send_outlined,
                title: 'متابعة واتساب مجدولة',
                subtitle:
                    'قالب معتمد يُرسل في موعده ويُلغى لو ردّ العميل قبلها.',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (waFollowups.isEmpty)
                      const EmptyState(
                        icon: Icons.schedule_send_outlined,
                        message:
                            'لا توجد متابعات واتساب مجدولة لهذا العميل.',
                      )
                    else
                      for (final f in waFollowups)
                        ListTile(
                          contentPadding: EdgeInsets.zero,
                          leading:
                              const Icon(Icons.schedule_outlined),
                          title: Text(
                              'قالب ${textOr(f['template_name'], 'واتساب')}'),
                          subtitle: Text(
                            '${textOr(f['scheduled_at']).replaceAll('T', ' ').split('.').first} · ${textOr(f['status_label_ar'])}',
                          ),
                          trailing: f['status'] == 'scheduled'
                              ? TextButton(
                                  onPressed: _busy
                                      ? null
                                      : () async {
                                          if (!await _confirm(
                                              'إلغاء متابعة واتساب',
                                              'إلغاء هذه المتابعة المجدولة؟ لن تُرسل الرسالة.',
                                              action: 'إلغاء المتابعة')) {
                                            return;
                                          }
                                          await _run(
                                            () async => ref
                                                .read(
                                                    mobileExtrasRepoProvider)
                                                .cancelLeadWhatsappFollowup(
                                                    _id,
                                                    (f['id'] as num)
                                                        .toInt()),
                                            success:
                                                'تم إلغاء المتابعة المجدولة.',
                                          );
                                        },
                                  child: const Text('إلغاء'),
                                )
                              : null,
                        ),
                    const SizedBox(height: 8),
                    if (waTemplates.isEmpty)
                      const Text(
                        'لا توجد قوالب واتساب معتمدة بعد — تُقدَّم من شاشة قوالب واتساب أولًا.',
                        style: TextStyle(
                            color: BrandColors.slate500, height: 1.6),
                      )
                    else
                      FilledButton.icon(
                        onPressed: _busy
                            ? null
                            : () => _scheduleWhatsappFollowup(
                                waTemplates),
                        icon: const Icon(Icons.schedule_send_outlined),
                        label: const Text('جدولة متابعة واتساب'),
                      ),
                  ],
                ),
              ),
            ],
            const SizedBox(height: 12),
            SectionCard(
              icon: Icons.contacts_outlined,
              title: 'جهات الاتصال',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (contacts.isEmpty)
                    const EmptyState(
                      icon: Icons.contacts_outlined,
                      message:
                          'لا توجد جهات اتصال إضافية بعد. أضف المدير أو المحاسب أو المسؤول التقني.',
                    )
                  else
                    for (final c in contacts)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        leading: CircleAvatar(
                          backgroundColor: BrandColors.emerald50,
                          child: Text(
                            textOr(c['name'], '؟').characters.first,
                            style: const TextStyle(
                                color: BrandColors.emerald700,
                                fontWeight: FontWeight.w800),
                          ),
                        ),
                        title: Text(textOr(c['name'], 'جهة اتصال')),
                        subtitle: Text([
                          if (hasText(c['role'])) textOr(c['role']),
                          if (hasText(c['phone'])) textOr(c['phone']),
                          if (hasText(c['email'])) textOr(c['email']),
                          if (c['is_primary'] == true) 'أساسية',
                        ].join(' · ')),
                        trailing: IconButton(
                          tooltip: 'حذف جهة الاتصال',
                          icon: const Icon(Icons.delete_outline),
                          onPressed: _busy
                              ? null
                              : () async {
                                  if (!await _confirm(
                                      'حذف جهة الاتصال',
                                      'حذف «${textOr(c['name'])}» من هذا العميل المحتمل؟',
                                      action: 'حذف')) {
                                    return;
                                  }
                                  await _run(
                                    () async => ref
                                        .read(mobileExtrasRepoProvider)
                                        .deleteLeadContact(
                                            _id,
                                            (c['id'] as num)
                                                .toInt()),
                                    success:
                                        'تم حذف جهة الاتصال.',
                                  );
                                },
                        ),
                      ),
                  Align(
                    alignment: AlignmentDirectional.centerStart,
                    child: TextButton.icon(
                      onPressed: _busy ? null : _addContact,
                      icon: const Icon(Icons.person_add_alt_1),
                      label: const Text('إضافة جهة اتصال'),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 12),
            SectionCard(
              icon: Icons.forum_outlined,
              title: 'تعليقات الفريق',
              subtitle: 'استخدم @ لمنشن زميل وسيصله إشعار.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (comments.isEmpty)
                    const EmptyState(
                      icon: Icons.forum_outlined,
                      message: 'لا توجد تعليقات بعد.',
                    )
                  else
                    for (final c in comments)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 10),
                        child: Column(
                          crossAxisAlignment:
                              CrossAxisAlignment.stretch,
                          children: [
                            Text(
                              textOr((c['user'] as Map?)?['name'],
                                  'عضو الفريق'),
                              style: const TextStyle(
                                  fontWeight: FontWeight.w800,
                                  color: BrandColors.navy900,
                                  fontSize: 12.5),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              stripMentionTokens(
                                  textOr(c['content'])),
                              style: const TextStyle(
                                  color: BrandColors.slate700,
                                  height: 1.6,
                                  fontSize: 13),
                            ),
                          ],
                        ),
                      ),
                  MentionField(controller: _comment),
                  const SizedBox(height: 10),
                  FilledButton.icon(
                    onPressed: _busy
                        ? null
                        : () async {
                            final text = _comment.text.trim();
                            if (text.isEmpty) return;
                            final local = <String, dynamic>{
                              'content': text,
                              'user': {'name': 'أنت'},
                            };
                            setState(
                                () => _localComments.add(local));
                            _comment.clear();
                            await _run(
                              () async => ref
                                  .read(mobileExtrasRepoProvider)
                                  .addLeadComment(_id, text),
                              success: 'تم نشر التعليق.',
                            );
                          },
                    icon: const Icon(Icons.send_outlined),
                    label: const Text('نشر التعليق'),
                  ),
                ],
              ),
            ),
            if (linkedId != null || invoices.isNotEmpty) ...[
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.receipt_long_outlined,
                title: 'العميل والفواتير المرتبطة',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (linkedId != null)
                      OutlinedButton.icon(
                        onPressed: () =>
                            context.push('/customers/$linkedId'),
                        icon: const Icon(Icons.person_outline),
                        label: const Text('فتح العميل الفعلي'),
                      ),
                    for (final inv in invoices)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        leading:
                            const Icon(Icons.receipt_long_outlined),
                        title: Text(
                            'فاتورة ${textOr(inv['number'], 'بدون رقم')}'),
                        subtitle: Text(
                          '${_invoiceStatus(inv['status'])} · '
                          'الإجمالي ${moneyAr(inv['total'], inv['currency'])} · '
                          'المتبقي ${moneyAr(inv['remaining'], inv['currency'])}',
                        ),
                        trailing:
                            const Icon(Icons.chevron_left),
                        onTap: () => context
                            .push('/invoices/${inv['id']}'),
                      ),
                  ],
                ),
              ),
            ],
          ],
        );
      },
    );
  }
}

class _Label extends StatelessWidget {
  final String text;
  const _Label(this.text);
  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: Text(text,
            style: const TextStyle(
                fontWeight: FontWeight.w800,
                color: BrandColors.navy900,
                fontSize: 13)),
      );
}

class _NextStepBanner extends StatelessWidget {
  final Map<String, dynamic> next;
  const _NextStepBanner({required this.next});

  @override
  Widget build(BuildContext context) {
    final overdue = next['follow_up_overdue'] == true;
    final level = textOr(next['level']);
    final title = overdue
        ? 'المتابعة متأخرة — تواصل الآن'
        : switch (level) {
            'urgent' || 'high' => 'يحتاج متابعة قريبة',
            'medium' => 'خطوة المتابعة التالية',
            _ => 'العميل على المسار الصحيح',
          };
    final details = <String>[
      if (next['last_days'] != null)
        'آخر نشاط منذ ${next['last_days']} يوم',
      if (hasText(next['follow_up_date']))
        'المتابعة: ${relativeDateTimeAr(next['follow_up_date'])}',
      if (hasText(next['meeting']))
        'الاجتماع: ${relativeDateTimeAr(next['meeting'])}',
    ];
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        gradient: LinearGradient(colors: overdue
            ? const [Color(0xFF991B1B), Color(0xFFDC2626)]
            : const [BrandColors.navy900, BrandColors.emerald700]),
        borderRadius: BorderRadius.circular(18),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: Colors.white.withValues(alpha: 0.16),
              borderRadius: BorderRadius.circular(14),
            ),
            child: Icon(
                overdue
                    ? Icons.notification_important_outlined
                    : Icons.route_outlined,
                color: Colors.white),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(title,
                    style: const TextStyle(
                        color: Colors.white,
                        fontWeight: FontWeight.w800,
                        fontSize: 15)),
                if (details.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(details.join(' · '),
                      style: TextStyle(
                          color:
                              Colors.white.withValues(alpha: 0.86),
                          fontSize: 12.5,
                          height: 1.6)),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}
