// MARSOUD-MOBILE-FLUTTER — عهدتي النقدية (mirrors portal_emp/custody_list.html).
//
// Three sections top → bottom: new-request form, my requests, my custodies.
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../widgets/gradient_button.dart';
import '../../widgets/section_card.dart';
import '../../data/realtime_surfaces.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

final _custodyProvider = FutureProvider.autoDispose<Map<String, dynamic>>(
    (ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.custody);
  return ref.watch(myAccountRepoProvider).custody();
});

class CustodyScreen extends ConsumerStatefulWidget {
  const CustodyScreen({super.key});
  @override
  ConsumerState<CustodyScreen> createState() => _CustodyState();
}

class _CustodyState extends ConsumerState<CustodyScreen> {
  // أ5 — a new request merges into «طلباتي» instantly.
  final List<Map<String, dynamic>> _addedRequests = [];

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(_custodyProvider);
    return async.when(
      loading: () => const SkeletonList(rows: 5),
      error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_custodyProvider),
        ),
      ),
      data: (data) {
        final custodies = (data['custodies'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final baseRequests = (data['requests'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const <Map<String, dynamic>>[];
        final requests = [
          for (final r in _addedRequests)
            if (!baseRequests.any((b) => b['id'] == r['id'])) r,
          ...baseRequests,
        ];
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async => ref.invalidate(_custodyProvider),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
            children: [
              SectionCard(
                icon: Icons.payments_outlined,
                title: 'طلب عهدة جديدة',
                child: _NewRequestForm(
                  onSubmit: (request) {
                    if (request != null) {
                      setState(() => _addedRequests.insert(0, request));
                    }
                    bumpSurfaces([Surfaces.custody, Surfaces.approvals,
                        Surfaces.badges]);
                  },
                ),
              ),
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.edit_note_outlined,
                title: 'طلباتي',
                child: requests.isEmpty
                    ? const EmptyState(
                        icon: Icons.mail_outline,
                        message: 'لسه ما طلبتش عهدة. عبّي نموذج «طلب عهدة جديدة» بالأعلى وحالة طلبك هتظهر هنا.',
                      )
                    : Column(
                        children: [
                          for (final r in requests)
                            _CustodyRequestRow(r: r),
                        ],
                      ),
              ),
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.folder_outlined,
                title: 'عهدي المفتوحة والسابقة',
                child: custodies.isEmpty
                    ? const EmptyState(
                        icon: Icons.folder_open,
                        message: 'لا عهد عليك بعد. بعد اعتماد طلبك هتظهر العهدة هنا لتسوية مصروفاتها بالإيصالات.',
                      )
                    : Column(
                        children: [
                          for (final c in custodies)
                            _CustodyRow(
                              c: c,
                              onChanged: () =>
                                  ref.invalidate(_custodyProvider),
                            ),
                        ],
                      ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _NewRequestForm extends ConsumerStatefulWidget {
  final ValueChanged<Map<String, dynamic>?> onSubmit;
  const _NewRequestForm({required this.onSubmit});
  @override
  ConsumerState<_NewRequestForm> createState() => _NewRequestFormState();
}

class _NewRequestFormState extends ConsumerState<_NewRequestForm> {
  final _amount = TextEditingController();
  final _purpose = TextEditingController();
  DateTime? _neededBy;
  bool _submitting = false;

  @override
  void dispose() {
    _amount.dispose();
    _purpose.dispose();
    super.dispose();
  }

  Future<void> _pickDate() async {
    final d = await showDatePicker(
      context: context,
      firstDate: DateTime.now(),
      lastDate: DateTime.now().add(const Duration(days: 365)),
      initialDate: DateTime.now(),
    );
    if (d != null) setState(() => _neededBy = d);
  }

  Future<void> _submit() async {
    final amt = parseArabicNumber(_amount.text);
    final purpose = _purpose.text.trim();
    if (amt == null || amt <= 0 || purpose.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('أدخل مبلغاً صحيحاً وحدّد الغرض.'),
      ));
      return;
    }
    setState(() => _submitting = true);
    try {
      final r = await ref.read(myAccountRepoProvider).requestCustody(
            amount: amt,
            purpose: purpose,
            neededByDate: _neededBy != null
                ? '${_neededBy!.year}-${_neededBy!.month.toString().padLeft(2, '0')}-${_neededBy!.day.toString().padLeft(2, '0')}'
                : null,
          );
      if (!mounted) return;
      _amount.clear();
      _purpose.clear();
      setState(() => _neededBy = null);
      widget.onSubmit(
          (r['request'] as Map?)?.cast<String, dynamic>());
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('تم إرسال الطلب للاعتماد.'),
      ));
    } on ApiException catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const _MiniLabel('المبلغ'),
                  const SizedBox(height: 4),
                  Directionality(
                    textDirection: TextDirection.ltr,
                    child: TextField(
                      controller: _amount,
                      textInputAction: TextInputAction.next,
                      keyboardType: const TextInputType.numberWithOptions(
                          decimal: true),
                      textAlign: TextAlign.left,
                      decoration:
                          const InputDecoration(hintText: '0.00'),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const _MiniLabel('موعد الحاجة (اختياري)'),
                  const SizedBox(height: 4),
                  OutlinedButton(
                    onPressed: _pickDate,
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size.fromHeight(52),
                      side: const BorderSide(color: BrandColors.slate200),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(12),
                      ),
                      alignment: Alignment.centerRight,
                    ),
                    child: Text(
                      _neededBy == null
                          ? 'اختر تاريخ'
                          : relativeDateAr(_neededBy),
                      style: TextStyle(
                        color: _neededBy == null
                            ? BrandColors.slate400
                            : BrandColors.navy900,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        const _MiniLabel('الغرض'),
        const SizedBox(height: 4),
        TextField(
          controller: _purpose,
          textInputAction: TextInputAction.done,
          decoration: const InputDecoration(
            hintText: 'مثلاً: مصاريف انتقال + إقامة لمشروع الفرع',
          ),
        ),
        const SizedBox(height: 14),
        GradientButton(
          label: 'إرسال الطلب للاعتماد',
          icon: Icons.send,
          loading: _submitting,
          onPressed: _submitting ? null : _submit,
        ),
      ],
    );
  }
}

class _MiniLabel extends StatelessWidget {
  final String text;
  const _MiniLabel(this.text);
  @override
  Widget build(BuildContext context) => Text(
        text,
        style: const TextStyle(
          color: BrandColors.slate700,
          fontSize: 12,
          fontWeight: FontWeight.w600,
        ),
      );
}

class _CustodyRequestRow extends StatelessWidget {
  final Map<String, dynamic> r;
  const _CustodyRequestRow({required this.r});
  @override
  Widget build(BuildContext context) {
    final amount = (r['amount'] as num?)?.toDouble() ?? 0;
    final purpose = textOr(r['purpose'], '—');
    final status = r['status'];
    final statusVal = status is Map ? status['value'] : status;
    final label = _statusLabel(statusVal);
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  purpose,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w700,
                    fontSize: 12,
                  ),
                  maxLines: 2, overflow: TextOverflow.ellipsis,
                ),
                const SizedBox(height: 3),
                _StatusPill(status: statusVal?.toString(), label: label),
              ],
            ),
          ),
          Text(
            moneyAr(amount, r['currency'], alwaysDecimals: true),
            style: const TextStyle(
              color: BrandColors.navy900,
              fontFamily: 'Rubik',
              fontWeight: FontWeight.w800,
              fontSize: 14,
            ),
          ),
        ],
      ),
    );
  }

  static String _statusLabel(dynamic v) {
    switch (v) {
      case 'PENDING':
        return 'قيد المراجعة';
      case 'APPROVED':
        return 'معتمد';
      case 'REJECTED':
        return 'مرفوض';
      case 'CANCELLED':
        return 'ملغى';
      default:
        return enumLabelAr(v);
    }
  }
}

class _CustodyRow extends ConsumerWidget {
  final Map<String, dynamic> c;
  final VoidCallback onChanged;
  const _CustodyRow({required this.c, required this.onChanged});

  Future<void> _open(BuildContext context) async {
    final changed = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (_) =>
          _CustodyDetailSheet(custodyId: (c['id'] as num).toInt()),
    );
    if (changed == true) onChanged();
  }
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final purpose = textOr(c['purpose'], '—');
    final issued = (c['amount_issued'] as num?)?.toDouble() ?? 0;
    final settled = (c['amount_settled'] as num?)?.toDouble() ?? 0;
    final pending = (c['amount_pending'] as num?)?.toDouble() ?? 0;
    final due = relativeDateAr(c['settlement_due_date']);
    final status = c['status'];
    final statusVal = status is Map ? status['value'] : status;
    return InkWell(
      onTap: () => _open(context),
      borderRadius: BorderRadius.circular(12),
      child: Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  purpose,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w800,
                    fontSize: 13,
                  ),
                  maxLines: 2, overflow: TextOverflow.ellipsis,
                ),
              ),
              _StatusPill(
                status: statusVal?.toString(),
                label: _statusLabel(statusVal),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              _NumTile(label: 'مصروف', value: moneyAr(issued, c['currency'], alwaysDecimals: true)),
              const SizedBox(width: 8),
              _NumTile(
                label: 'مُنفَق',
                value: moneyAr(settled, c['currency'], alwaysDecimals: true),
                mute: true,
              ),
              const SizedBox(width: 8),
              _NumTile(
                label: 'متبقّي',
                value: moneyAr(pending, c['currency'], alwaysDecimals: true),
                bold: true,
              ),
            ],
          ),
          if (due.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text(
              'موعد التسوية: $due',
              style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 11,
              ),
            ),
          ],
          const SizedBox(height: 8),
          Text(
            (statusVal == 'ISSUED' ||
                    statusVal == 'PARTIALLY_SETTLED')
                ? 'اضغط لتسوية مصروف بصورة إيصال'
                : 'اضغط لعرض تفاصيل العهدة وبنود تسويتها',
            style: const TextStyle(
                color: BrandColors.emerald700,
                fontSize: 11,
                fontWeight: FontWeight.w700),
          ),
        ],
      ),
      ),
    );
  }

  static String _statusLabel(dynamic v) {
    switch (v) {
      case 'ISSUED':
        return 'مصروفة';
      case 'PARTIALLY_SETTLED':
        return 'قيد التسوية';
      case 'SETTLED':
        return 'مُقفلة';
      case 'CANCELLED':
        return 'ملغاة';
      default:
        return enumLabelAr(v);
    }
  }
}

class _NumTile extends StatelessWidget {
  final String label;
  final String value;
  final bool bold;
  final bool mute;
  const _NumTile({
    required this.label,
    required this.value,
    this.bold = false,
    this.mute = false,
  });
  @override
  Widget build(BuildContext context) {
    return Expanded(
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 8),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: BrandColors.slate200),
        ),
        child: Column(
          children: [
            Text(
              label,
              style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 10,
              ),
            ),
            const SizedBox(height: 2),
            // MARSOUD-MOBILE-TRIAL-20261219 — money tile scales
            // down instead of wrapping the currency/overflowing.
            FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                value,
                maxLines: 1,
                softWrap: false,
                style: TextStyle(
                  color: mute ? BrandColors.slate500 : BrandColors.navy900,
                  fontFamily: 'Rubik',
                  fontSize: 13,
                  fontWeight: bold ? FontWeight.w800 : FontWeight.w600,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _StatusPill extends StatelessWidget {
  final String? status;
  final String label;
  const _StatusPill({required this.status, required this.label});
  @override
  Widget build(BuildContext context) {
    late final StatusBadge b;
    switch (status) {
      case 'PENDING':
      case 'ISSUED':
        b = StatusBadge.pending(label);
        break;
      case 'APPROVED':
      case 'SETTLED':
        b = StatusBadge.approved(label);
        break;
      case 'PARTIALLY_SETTLED':
        b = StatusBadge.partial(label);
        break;
      case 'REJECTED':
      case 'CANCELLED':
        b = StatusBadge.rejected(label);
        break;
      default:
        b = StatusBadge.draft(label);
    }
    return b;
  }
}


/// MARSOUD-MOBILE-UX18-01 (item 9) — settle my custody from
/// mobile: lines so far + add an expense line with a receipt
/// photo. Confirm-guarded; closing/journal stays with the
/// accountant on web (first-payment style guard).
class _CustodyDetailSheet extends ConsumerStatefulWidget {
  final int custodyId;
  const _CustodyDetailSheet({required this.custodyId});
  @override
  ConsumerState<_CustodyDetailSheet> createState() =>
      _CustodyDetailSheetState();
}

class _CustodyDetailSheetState
    extends ConsumerState<_CustodyDetailSheet> {
  Map<String, dynamic>? _data;
  Object? _error;
  bool _busy = false;
  bool _changed = false;
  final _amount = TextEditingController();
  final _note = TextEditingController();
  int? _accountId;
  PlatformFile? _receipt;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _amount.dispose();
    _note.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await ref
          .read(myAccountRepoProvider)
          .custodyDetail(widget.custodyId);
      if (!mounted) return;
      setState(() {
        _data = r;
        _error = null;
        final accounts = ((r['expense_accounts'] as List?) ?? const [])
            .cast<Map<String, dynamic>>();
        _accountId ??= accounts.isEmpty
            ? null
            : (accounts.first['id'] as num).toInt();
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _pickReceipt() async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['jpg', 'jpeg', 'png', 'webp', 'pdf'],
    );
    if (result == null || result.files.isEmpty) return;
    setState(() => _receipt = result.files.first);
  }

  /// Attach (or re-attach after a failed upload) a receipt to
  /// an existing settlement line — no input loss (item 10).
  Future<void> _attachReceiptToLine(
      Map<String, dynamic> line) async {
    final lineId = (line['id'] as num?)?.toInt();
    if (lineId == null) return;
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['jpg', 'jpeg', 'png', 'webp', 'pdf'],
    );
    if (result == null || result.files.isEmpty || !mounted) return;
    final file = result.files.first;
    if (file.path == null) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('تأكيد إرفاق الإيصال'),
        content: Text(
          'إرفاق «${file.name}» ببند التسوية '
          '${moneyAr(line['amount'], null)}؟',
          style: const TextStyle(height: 1.7),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('رجوع')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('تأكيد الإرفاق')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() => _busy = true);
    try {
      await ref.read(myAccountRepoProvider).uploadCustodyReceipt(
            widget.custodyId,
            lineId,
            filePath: file.path!,
            filename: file.name,
          );
      if (!mounted) return;
      setState(() {
        _busy = false;
        _changed = true;
      });
      bumpSurfaces([Surfaces.custody]);
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تم إرفاق صورة الإيصال بالبند.')));
    } catch (e) {
      if (!mounted) return;
      setState(() => _busy = false);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    }
  }

  Future<void> _submit(Map<String, dynamic> custody) async {
    final amount = parseArabicNumber(_amount.text);
    if (amount == null || amount <= 0) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('اكتب مبلغ المصروف (يقبل أرقامًا عربية).')));
      return;
    }
    if (_accountId == null) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('اختر حساب المصروف.')));
      return;
    }
    final accounts = ((_data?['expense_accounts'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final accountName = accounts
        .where((a) => (a['id'] as num?)?.toInt() == _accountId)
        .map((a) => textOr(a['name'], 'حساب مصروف'))
        .firstOrNull;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('تأكيد بند التسوية'),
        content: Text(
          'إضافة مصروف ${moneyAr(amount, custody['currency'])} '
          'على حساب «${accountName ?? 'حساب مصروف'}»'
          '${_receipt != null ? ' مع صورة الإيصال «${_receipt!.name}»' : ' بدون صورة إيصال'}؟\n'
          'البند يُحفظ الآن، والقيد المحاسبي يُرحّل عند إقفال '
          'التسوية من المحاسب.',
          style: const TextStyle(height: 1.7),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('رجوع')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('تأكيد الحفظ')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() => _busy = true);
    try {
      final r = await ref
          .read(myAccountRepoProvider)
          .addCustodySettlementLine(
            widget.custodyId,
            amount: amount,
            expenseAccountId: _accountId!,
            receiptNote: _note.text.trim(),
          );
      final lineId = (r['line_id'] as num?)?.toInt();
      var receiptFailed = false;
      if (_receipt?.path != null && lineId != null) {
        try {
          await ref.read(myAccountRepoProvider).uploadCustodyReceipt(
                widget.custodyId,
                lineId,
                filePath: _receipt!.path!,
                filename: _receipt!.name,
              );
        } catch (_) {
          receiptFailed = true;
        }
      }
      if (!mounted) return;
      _amount.clear();
      _note.clear();
      setState(() {
        _receipt = null;
        _busy = false;
        _changed = true;
        _data = r;
      });
      bumpSurfaces([Surfaces.custody, Surfaces.approvals]);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(receiptFailed
              ? 'حُفظ بند التسوية، وتعذّر رفع صورة الإيصال — جرّب تاني من نفس الشاشة.'
              : 'تم حفظ بند التسوية.')));
    } catch (e) {
      if (!mounted) return;
      setState(() => _busy = false);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    }
  }

  @override
  Widget build(BuildContext context) {
    final custody =
        ((_data?['custody'] as Map?)?.cast<String, dynamic>()) ??
            const <String, dynamic>{};
    final lines = ((_data?['settlement_lines'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final accounts = ((_data?['expense_accounts'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final status = custody['status'];
    final statusVal = status is Map ? status['value'] : status;
    final open =
        statusVal == 'ISSUED' || statusVal == 'PARTIALLY_SETTLED';
    return SizedBox(
      height: MediaQuery.of(context).size.height * 0.88,
      child: Padding(
        padding: EdgeInsets.only(
            bottom: MediaQuery.of(context).viewInsets.bottom),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(18, 16, 18, 16),
                children: [
                  if (_error != null)
                    ErrorCard(error: _error, onRetry: _load)
                  else if (_data == null)
                    const Center(child: CircularProgressIndicator())
                  else ...[
                    Text(textOr(custody['purpose'], 'عهدة نقدية'),
                        style: const TextStyle(
                            color: BrandColors.navy900,
                            fontSize: 16,
                            fontWeight: FontWeight.w900)),
                    const SizedBox(height: 6),
                    Text(
                      'مصروف ${moneyAr(custody['amount_issued'], custody['currency'])} · '
                      'مُنفَق ${moneyAr(custody['amount_settled'], custody['currency'])} · '
                      'متبقّي ${moneyAr(custody['amount_pending'], custody['currency'])}'
                      '${hasText(custody['settlement_due_date']) ? ' · التسوية ${relativeDateAr(custody['settlement_due_date'])}' : ''}',
                      style: const TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 12.5,
                          height: 1.6),
                    ),
                    const SizedBox(height: 14),
                    const Text('بنود التسوية',
                        style: TextStyle(
                            color: BrandColors.navy900,
                            fontWeight: FontWeight.w800)),
                    const SizedBox(height: 8),
                    if (lines.isEmpty)
                      const Text(
                          'لا بنود بعد — أضف أول مصروف بصورة إيصال بالأسفل.',
                          style: TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 12.5))
                    else
                      for (final line in lines)
                        Container(
                          margin: const EdgeInsets.only(bottom: 8),
                          padding: const EdgeInsets.all(12),
                          decoration: BoxDecoration(
                            color: BrandColors.slate50,
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(
                                color: BrandColors.slate200),
                          ),
                          child: Column(
                            crossAxisAlignment:
                                CrossAxisAlignment.start,
                            children: [
                              Text(
                                '${moneyAr(line['amount'], custody['currency'])} · '
                                '${textOr(line['expense_account_name'], 'حساب مصروف')}'
                                '${hasText(line['receipt_note']) ? '\n${textOr(line['receipt_note'])}' : ''}'
                                '${hasText(line['created_at']) ? ' · ${relativeDateTimeAr(line['created_at'])}' : ''}',
                                style:
                                    const TextStyle(height: 1.6),
                              ),
                              if (open)
                                TextButton.icon(
                                  onPressed: _busy
                                      ? null
                                      : () =>
                                          _attachReceiptToLine(
                                              line),
                                  icon: const Icon(
                                      Icons.attach_file,
                                      size: 18),
                                  label: const Text(
                                      'إرفاق صورة إيصال'),
                                ),
                            ],
                          ),
                        ),
                    if (open) ...[
                      const SizedBox(height: 14),
                      const Text('تسوية مصروف جديد',
                          style: TextStyle(
                              color: BrandColors.navy900,
                              fontWeight: FontWeight.w800)),
                      const SizedBox(height: 10),
                      TextField(
                        controller: _amount,
                        keyboardType:
                            const TextInputType.numberWithOptions(
                                decimal: true),
                        decoration: InputDecoration(
                          labelText:
                              'المبلغ (${currencyNameAr(custody['currency'])})',
                          hintText: 'مثال: ١٥٠ أو 150',
                        ),
                      ),
                      const SizedBox(height: 10),
                      DropdownButtonFormField<int>(
                        isExpanded: true,
                        initialValue: _accountId,
                        decoration: const InputDecoration(
                            labelText: 'حساب المصروف'),
                        items: [
                          for (final a in accounts)
                            DropdownMenuItem<int>(
                              value: (a['id'] as num).toInt(),
                              child: Text(textOr(a['name'],
                                  'حساب مصروف')),
                            ),
                        ],
                        onChanged: (v) =>
                            setState(() => _accountId = v),
                      ),
                      const SizedBox(height: 10),
                      TextField(
                        controller: _note,
                        decoration: const InputDecoration(
                            labelText: 'ملاحظة الإيصال (اختياري)'),
                      ),
                      const SizedBox(height: 10),
                      OutlinedButton.icon(
                        onPressed: _busy ? null : _pickReceipt,
                        icon: const Icon(Icons.receipt_long_outlined),
                        label: Text(_receipt == null
                            ? 'صورة الإيصال (اختياري)'
                            : 'الإيصال: ${_receipt!.name}'),
                      ),
                    ] else ...[
                      const SizedBox(height: 12),
                      const Text(
                          'العهدة مقفلة أو ملغاة — البنود للاطلاع فقط.',
                          style: TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 12.5)),
                    ],
                  ],
                ],
              ),
            ),
            if (open && _data != null)
              Container(
                padding: const EdgeInsets.fromLTRB(14, 10, 14, 14),
                decoration: const BoxDecoration(
                  color: Colors.white,
                  border: Border(
                      top: BorderSide(color: BrandColors.slate200)),
                ),
                child: FilledButton.icon(
                  onPressed: _busy ? null : () => _submit(custody),
                  icon: _busy
                      ? const SizedBox(
                          width: 15,
                          height: 15,
                          child: CircularProgressIndicator(
                              strokeWidth: 2, color: Colors.white))
                      : const Icon(Icons.check, size: 17),
                  label: Text(
                      _busy ? 'جاري الحفظ…' : 'مراجعة وحفظ بند التسوية'),
                ),
              )
            else
              Padding(
                padding: const EdgeInsets.fromLTRB(14, 10, 14, 14),
                child: OutlinedButton(
                  onPressed: () =>
                      Navigator.of(context).pop(_changed),
                  child: const Text('إغلاق'),
                ),
              ),
          ],
        ),
      ),
    );
  }
}
