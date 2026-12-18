// MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 13) — full
// invoice creation on mobile, mirroring the web form: customer
// (with quick-add), dates, Arabic currency names, items/products,
// line + invoice discounts, tax, notes, reminders, and the optional
// down-payment / installment plan (equal or custom). Saving a draft
// never sends anything; sending requires an explicit confirmation
// summary first. The first-payment recognition rule is unchanged —
// a sent invoice is not recognised in the ledger until first money.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/crm_repository.dart';
import '../../data/form_drafts.dart';
import '../../data/realtime_surfaces.dart';
import '../../data/invoices_repository.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

class _ItemDraft {
  int? productId;
  int? unitId;
  int? costCenterId;
  String discountType = 'NONE';
  final description = TextEditingController();
  final quantity = TextEditingController(text: '1');
  final unitPrice = TextEditingController();
  final discountValue = TextEditingController();
  final serials = TextEditingController();

  double get qty => parseArabicNumber(quantity.text) ?? 0;
  double get price => parseArabicNumber(unitPrice.text.trim()) ?? 0;
  double get lineSubtotal => qty * price;
  double get lineDiscount {
    final v = parseArabicNumber(discountValue.text.trim()) ?? 0;
    final amt = switch (discountType) {
      'PERCENT' => lineSubtotal * v / 100,
      'FIXED' || 'AMOUNT' => v,
      _ => 0.0,
    };
    return amt.clamp(0, lineSubtotal).toDouble();
  }

  double get lineTotal => lineSubtotal - lineDiscount;

  void dispose() {
    description.dispose();
    quantity.dispose();
    unitPrice.dispose();
    discountValue.dispose();
    serials.dispose();
  }
}

class _InstallmentDraft {
  DateTime date;
  final amount = TextEditingController();
  _InstallmentDraft(this.date);
  void dispose() => amount.dispose();
}

class InvoiceNewScreen extends ConsumerStatefulWidget {
  final int? initialCustomerId;
  // Item 18 — when set, this same form edits that DRAFT
  // invoice (prefilled); currency stays frozen like web edit.
  final int? editInvoiceId;
  const InvoiceNewScreen(
      {super.key, this.initialCustomerId, this.editInvoiceId});

  @override
  ConsumerState<InvoiceNewScreen> createState() =>
      _InvoiceNewScreenState();
}

class _InvoiceNewScreenState extends ConsumerState<InvoiceNewScreen> {
  bool get _editing => widget.editInvoiceId != null;
  String _editNumber = '';
  bool _loading = true;
  bool _saving = false;
  Object? _error;
  Map<String, dynamic> _options = const {};

  int? _customerId;
  String _currency = 'EGP';
  DateTime _issueDate = DateTime.now();
  DateTime _dueDate = DateTime.now().add(const Duration(days: 30));
  final _taxRate = TextEditingController(text: '0');
  final _notes = TextEditingController();
  final _internalNotes = TextEditingController();
  bool _sendReminders = true;
  bool _emailCustomer = true;
  String _invoiceDiscountType = 'NONE';
  final _invoiceDiscountValue = TextEditingController();
  final List<_ItemDraft> _items = [_ItemDraft()];

  // Installments / down-payment (web parity).
  bool _useInstallments = false;
  String _installmentMode = 'equal';
  final _downPayment = TextEditingController();
  int? _downPaymentMethodId;
  final _installmentCount = TextEditingController(text: '3');
  DateTime _installmentStart =
      DateTime.now().add(const Duration(days: 30));
  final _exchangeRate = TextEditingController();
  final List<_InstallmentDraft> _customRows = [
    _InstallmentDraft(DateTime.now().add(const Duration(days: 30))),
  ];

  // ب6 — automatic draft (user+company+entity), resume bar,
  // dirty-leave confirm. Only for a NEW invoice; editing a
  // server draft already persists on save.
  final _autosaver = DraftAutosaver();
  Map<String, dynamic>? _pendingDraft;
  bool _dirty = false;
  String get _draftEntity => 'invoice_new';
  (int?, int?) get _ids {
    final session = ref.read(authProvider).valueOrNull;
    return (session?.user.id, session?.activeCompanyId);
  }

  void _touchDraft() {
    if (_editing) return;
    _dirty = true;
    _autosaver.schedule(() async {
      final (uid, cid) = _ids;
      await FormDrafts.save(
        userId: uid,
        companyId: cid,
        entity: _draftEntity,
        fields: _body(send: false),
      );
    });
  }

  Future<void> _checkDraft() async {
    if (_editing) return;
    final (uid, cid) = _ids;
    final draft = await FormDrafts.load(
        userId: uid, companyId: cid, entity: _draftEntity);
    if (draft != null && mounted) {
      setState(() => _pendingDraft = draft);
    }
  }

  Future<void> _clearDraft() async {
    final (uid, cid) = _ids;
    await FormDrafts.clear(
        userId: uid, companyId: cid, entity: _draftEntity);
    _dirty = false;
  }

  @override
  void initState() {
    super.initState();
    _customerId = widget.initialCustomerId;
    _load();
    _checkDraft();
  }

  @override
  void dispose() {
    _autosaver.dispose();
    _taxRate.dispose();
    _notes.dispose();
    _internalNotes.dispose();
    _invoiceDiscountValue.dispose();
    _downPayment.dispose();
    _installmentCount.dispose();
    _exchangeRate.dispose();
    for (final i in _items) {
      i.dispose();
    }
    for (final r in _customRows) {
      r.dispose();
    }
    super.dispose();
  }

  Future<void> _load({bool preserveForm = false}) async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      // ب3 — options + existing draft in parallel, not serially.
      final results = await Future.wait([
        ref.read(invoicesRepoProvider).createOptions(),
        if (_editing && !preserveForm)
          ref.read(invoicesRepoProvider).invoice(widget.editInvoiceId!)
        else
          Future<Map<String, dynamic>>.value(const {}),
      ]);
      final data = results[0];
      Map<String, dynamic>? existing;
      if (_editing && !preserveForm) {
        existing =
            (results[1]['invoice'] as Map).cast<String, dynamic>();
        if (existing['status'] != 'DRAFT') {
          if (!mounted) return;
          setState(() {
            _error =
                'لا يمكن تعديل فاتورة بعد إرسالها — التعديل للمسودة فقط';
            _loading = false;
          });
          return;
        }
      }
      if (!mounted) return;
      setState(() {
        _options = data;
        // MARSOUD-MOBILE-UX18-01 (item 10) — refreshing the
        // customer list after a quick-add must not reset the
        // currency/tax the user already chose.
        if (!preserveForm) {
          _currency =
              textOr(data['base_currency'], _currency).toUpperCase();
          _taxRate.text =
              ((data['vat_rate'] as num?)?.toDouble() ?? 0)
                  .toStringAsFixed(2)
                  .replaceFirst(RegExp(r'\.?0+$'), '');
        }
        _loading = false;
      });
      if (existing != null) _prefill(existing);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  void _prefill(Map<String, dynamic> inv) {
    String numText(Object? v) {
      final d = (v as num?)?.toDouble() ?? 0;
      return d == d.roundToDouble()
          ? d.toInt().toString()
          : d.toStringAsFixed(2);
    }

    setState(() {
      _editNumber = textOr(inv['number']);
      _customerId = (inv['customer_id'] as num?)?.toInt();
      _currency =
          textOr(inv['currency'], _currency).toUpperCase();
      _issueDate =
          DateTime.tryParse('${inv['issue_date']}') ?? _issueDate;
      _dueDate =
          DateTime.tryParse('${inv['due_date']}') ?? _dueDate;
      _taxRate.text = numText(inv['tax_rate']);
      _notes.text = textOr(inv['notes'], '');
      _internalNotes.text = textOr(inv['internal_notes'], '');
      _sendReminders = inv['send_reminders'] != false;
      _invoiceDiscountType =
          textOr(inv['invoice_discount_type'], 'NONE');
      _invoiceDiscountValue.text =
          numText(inv['invoice_discount_value']);
      for (final i in _items) {
        i.dispose();
      }
      _items.clear();
      for (final raw in ((inv['items'] as List?) ?? const [])
          .cast<Map<String, dynamic>>()) {
        final item = _ItemDraft()
          ..productId = (raw['product_id'] as num?)?.toInt()
          ..unitId = (raw['unit_id'] as num?)?.toInt()
          ..costCenterId =
              (raw['cost_center_id'] as num?)?.toInt()
          ..discountType =
              textOr(raw['discount_type'], 'NONE');
        item.description.text = textOr(raw['description'], '');
        item.quantity.text = numText(raw['quantity']);
        item.unitPrice.text = numText(raw['unit_price']);
        item.discountValue.text = numText(raw['discount_value']);
        item.serials.text = textOr(raw['serial_numbers'], '');
        _items.add(item);
      }
      if (_items.isEmpty) _items.add(_ItemDraft());
      final plan = inv['pending_plan'] as Map?;
      if (plan != null) {
        _useInstallments = true;
        _installmentMode = 'custom';
        _downPayment.text =
            textOr(plan['down_payment_amount']);
        _downPaymentMethodId =
            (plan['down_payment_method_id'] as num?)?.toInt();
        for (final r in _customRows) {
          r.dispose();
        }
        _customRows.clear();
        for (final raw in ((plan['rows'] as List?) ?? const [])
            .cast<Map<String, dynamic>>()) {
          final row = _InstallmentDraft(
              DateTime.tryParse('${raw['due_date']}') ??
                  DateTime.now().add(const Duration(days: 30)));
          row.amount.text = textOr(raw['amount']);
          _customRows.add(row);
        }
        if (_customRows.isEmpty) {
          _customRows.add(_InstallmentDraft(
              DateTime.now().add(const Duration(days: 30))));
        }
      }
    });
  }

  List<Map<String, dynamic>> _list(String key) =>
      ((_options[key] as List?) ?? const [])
          .cast<Map<String, dynamic>>();

  double get _itemsTotal =>
      _items.fold(0, (sum, i) => sum + i.lineTotal);
  double get _invoiceDiscount {
    final v =
        parseArabicNumber(_invoiceDiscountValue.text.trim()) ?? 0;
    final amt = switch (_invoiceDiscountType) {
      'PERCENT' => _itemsTotal * v / 100,
      'FIXED' || 'AMOUNT' => v,
      _ => 0.0,
    };
    return amt.clamp(0, _itemsTotal).toDouble();
  }

  double get _taxable => _itemsTotal - _invoiceDiscount;
  double get _tax =>
      _taxable * (parseArabicNumber(_taxRate.text.trim()) ?? 0) / 100;
  double get _total => _taxable + _tax;
  double get _down =>
      parseArabicNumber(_downPayment.text.trim()) ?? 0;

  String _date(DateTime d) =>
      '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

  void _snack(String msg, {bool error = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text(msg),
      backgroundColor: error ? Colors.red.shade600 : null,
    ));
  }

  Future<void> _quickAddCustomer() async {
    final name = TextEditingController();
    final phone = TextEditingController();
    final email = TextEditingController();
    final wa = TextEditingController();
    String? nameError;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialog) => AlertDialog(
          scrollable: true,
          title: const Text('عميل جديد'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              // MARSOUD-MOBILE-UX18-01 (item 10) — validation
              // inside the dialog; typed text is never lost.
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: TextField(
                  controller: name,
                  autofocus: true,
                  decoration: InputDecoration(
                      labelText: 'اسم العميل *',
                      errorText: nameError),
                  onChanged: (_) =>
                      setDialog(() => nameError = null),
                ),
              ),
              _field(phone, 'الهاتف',
                  keyboard: TextInputType.phone),
              _field(email, 'البريد الإلكتروني',
                  keyboard: TextInputType.emailAddress),
              _field(wa, 'اسم مستخدم واتساب (بدون @)'),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('إلغاء')),
            FilledButton(
                onPressed: () {
                  if (name.text.trim().isEmpty) {
                    setDialog(
                        () => nameError = 'اسم العميل مطلوب.');
                    return;
                  }
                  Navigator.pop(ctx, true);
                },
                child: const Text('إضافة العميل')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    try {
      final r = await ref.read(crmRepoProvider).createCustomer({
        'name': name.text.trim(),
        if (phone.text.trim().isNotEmpty) 'phone': phone.text.trim(),
        if (email.text.trim().isNotEmpty) 'email': email.text.trim(),
        if (wa.text.trim().isNotEmpty)
          'whatsapp_username': wa.text.trim(),
      });
      final id = ((r['customer'] as Map?)?['id'] as num?)?.toInt();
      await _load(preserveForm: true);
      if (id != null && mounted) {
        setState(() => _customerId = id);
      }
      _snack('تمت إضافة العميل واختياره للفاتورة.');
    } catch (e) {
      _snack(arabicErrorMessage(e), error: true);
    }
  }

  String? _validate() {
    if (_customerId == null) return 'اختر العميل أولًا.';
    final validItems = _items
        .where((i) => i.description.text.trim().isNotEmpty)
        .toList();
    if (validItems.isEmpty) return 'أضف بندًا واحدًا على الأقل.';
    for (final i in validItems) {
      if (i.qty <= 0) return 'كمية كل بند يجب أن تكون أكبر من صفر.';
      if (i.price < 0) return 'سعر البند لا يمكن أن يكون سالبًا.';
    }
    if (_total <= 0) return 'إجمالي الفاتورة يجب أن يكون أكبر من صفر.';
    if (_dueDate.isBefore(_issueDate)) {
      return 'تاريخ الاستحقاق قبل تاريخ الإصدار.';
    }
    if (_useInstallments) {
      if (_down < 0 || _down > _total) {
        return 'الدفعة المقدمة يجب أن تكون بين صفر وإجمالي الفاتورة.';
      }
      if (_down > 0 && _downPaymentMethodId == null) {
        return 'اختر طريقة دفع الدفعة المقدمة.';
      }
      final base = textOr(_options['base_currency']).toUpperCase();
      if (_down > 0 &&
          _currency != base &&
          (parseArabicNumber(_exchangeRate.text.trim()) ?? 0) <= 0) {
        return 'سعر الصرف مطلوب لدفعة مقدمة بعملة أجنبية.';
      }
      if (_installmentMode == 'equal') {
        final count = parseArabicInt(_installmentCount.text.trim()) ?? 0;
        if (count < 2) return 'عدد الأقساط يجب أن يكون قسطين على الأقل.';
        if (_total - _down <= 0) {
          return 'المتبقي بعد الدفعة المقدمة يجب أن يكون أكبر من صفر.';
        }
      } else {
        final rows = _customRows
            .where((r) => r.amount.text.trim().isNotEmpty)
            .toList();
        if (rows.isEmpty) return 'أدخل قسطًا واحدًا على الأقل.';
        final sum = rows.fold<double>(
            0,
            (s, r) =>
                s + (parseArabicNumber(r.amount.text.trim()) ?? 0));
        if ((sum - (_total - _down)).abs() > 0.01) {
          return 'مجموع الأقساط يجب أن يساوي المتبقي بعد الدفعة المقدمة: '
              '${moneyAr(_total - _down, _currency)}.';
        }
      }
    }
    return null;
  }

  Map<String, dynamic> _body({required bool send}) => {
        'customer_id': _customerId,
        'currency': _currency,
        'issue_date': _date(_issueDate),
        'due_date': _date(_dueDate),
        'tax_rate': parseArabicNumber(_taxRate.text.trim()) ?? 0,
        'notes': _notes.text.trim(),
        'internal_notes': _internalNotes.text.trim(),
        'send_reminders': _sendReminders,
        'invoice_discount_type': _invoiceDiscountType,
        'invoice_discount_value':
            parseArabicNumber(_invoiceDiscountValue.text.trim()) ?? 0,
        'items': [
          for (final i in _items)
            if (i.description.text.trim().isNotEmpty)
              {
                if (i.productId != null) 'product_id': i.productId,
                if (i.unitId != null) 'unit_id': i.unitId,
                'description': i.description.text.trim(),
                'quantity': i.qty,
                'unit_price': i.price,
                'discount_type': i.discountType,
                'discount_value':
                    parseArabicNumber(i.discountValue.text.trim()) ?? 0,
                if (i.costCenterId != null)
                  'cost_center_id': i.costCenterId,
                if (i.serials.text.trim().isNotEmpty)
                  'serial_numbers': i.serials.text.trim(),
              },
        ],
        'use_installments': _useInstallments,
        if (_useInstallments) ...{
          'installment_mode': _installmentMode,
          'down_payment_amount': _down,
          if (_downPaymentMethodId != null)
            'down_payment_method_id': _downPaymentMethodId,
          if (_exchangeRate.text.trim().isNotEmpty)
            'exchange_rate':
                parseArabicNumber(_exchangeRate.text.trim()),
          if (_installmentMode == 'equal') ...{
            'installment_count':
                parseArabicInt(_installmentCount.text.trim()) ?? 0,
            'installment_start_date': _date(_installmentStart),
          } else
            'custom_installments': [
              for (final r in _customRows)
                if (r.amount.text.trim().isNotEmpty)
                  {
                    'due_date': _date(r.date),
                    'amount':
                        parseArabicNumber(r.amount.text.trim()) ?? 0,
                  },
            ],
        },
        'send': send,
        if (send) 'confirm': true,
        'email_customer': send && _emailCustomer,
      };

  Future<void> _submit({required bool send}) async {
    final problem = _validate();
    if (problem != null) {
      _snack(problem, error: true);
      return;
    }
    if (send) {
      final customer = _list('customers').firstWhere(
        (c) => (c['id'] as num?)?.toInt() == _customerId,
        orElse: () => const {},
      );
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          scrollable: true,
          title: const Text('تأكيد إنشاء الفاتورة وإرسالها'),
          content: Text(
            'العميل: ${textOr(customer['name'], 'العميل')}\n'
            'الإجمالي: ${moneyAr(_total, _currency)}\n'
            'الاستحقاق: ${_date(_dueDate)}\n'
            '${_useInstallments ? 'الدفعة المقدمة: ${moneyAr(_down, _currency)} مع خطة أقساط.\n' : ''}'
            '${_emailCustomer ? 'سيُرسل إشعار بالبريد للعميل إن كان بريده مسجلًا.\n' : 'لن يُرسل بريد للعميل.\n'}'
            'لن تُرحّل الفاتورة محاسبيًا إلا عند أول دفعة.',
            style: const TextStyle(height: 1.7),
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('رجوع')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('تأكيد الإرسال')),
          ],
        ),
      );
      if (ok != true) return;
    }
    setState(() => _saving = true);
    try {
      if (_editing && !send) {
        await ref.read(invoicesRepoProvider).updateDraft(
            widget.editInvoiceId!, _body(send: false));
        if (!mounted) return;
        bumpSurfaces([Surfaces.invoices, Surfaces.customers]);
        _snack('تم حفظ تعديلات المسودة.');
        context.go('/invoices/${widget.editInvoiceId}');
        return;
      }
      if (_editing && send) {
        // أ5 — save + send in ONE guarded request (confirm
        // already shown above); safe fallback inside the repo
        // for an older server.
        await ref.read(invoicesRepoProvider).updateAndSendDraft(
            widget.editInvoiceId!, _body(send: false),
            emailCustomer: _emailCustomer);
        if (!mounted) return;
        bumpSurfaces([Surfaces.invoices, Surfaces.customers,
            Surfaces.myDay, Surfaces.badges]);
        _snack('تم حفظ التعديلات وإرسال الفاتورة.');
        context.go('/invoices/${widget.editInvoiceId}');
        return;
      }
      final r = await ref
          .read(invoicesRepoProvider)
          .createInvoice(_body(send: send));
      final id = ((r['invoice'] as Map?)?['id'] as num?)?.toInt();
      await _clearDraft();
      bumpSurfaces([Surfaces.invoices, Surfaces.customers,
          Surfaces.myDay, Surfaces.badges]);
      if (!mounted) return;
      _snack(send
          ? 'تم إنشاء الفاتورة وإرسالها.'
          : 'تم حفظ الفاتورة كمسودة.');
      if (id != null) {
        context.go('/invoices/$id');
      } else {
        context.go('/invoices');
      }
    } catch (e) {
      _snack(arabicErrorMessage(e), error: true);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Widget _field(TextEditingController c, String label,
          {int lines = 1,
          TextInputType? keyboard,
          ValueChanged<String>? onChanged}) =>
      Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: TextField(
          controller: c,
          minLines: lines,
          maxLines: lines == 1 ? 1 : lines + 2,
          keyboardType: keyboard,
          // ب6 — keyboard chain + draft autosave on typing.
          textInputAction:
              lines == 1 ? TextInputAction.next : TextInputAction.newline,
          onChanged: (v) {
            _touchDraft();
            onChanged?.call(v);
          },
          decoration: InputDecoration(labelText: label),
        ),
      );

  Future<void> _pickDate(
      DateTime initial, ValueChanged<DateTime> onPicked) async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      firstDate: now.subtract(const Duration(days: 365 * 2)),
      lastDate: now.add(const Duration(days: 365 * 5)),
      initialDate: initial,
    );
    if (picked != null) onPicked(picked);
  }

  Widget _dateButton(String label, DateTime value,
          ValueChanged<DateTime> onPicked) =>
      OutlinedButton.icon(
        onPressed: () => _pickDate(value, onPicked),
        icon: const Icon(Icons.calendar_month_outlined),
        label: Text('$label: ${dateAr(value)}'),
      );

  Widget _discountTypeDropdown(
          String value, ValueChanged<String> onChanged) =>
      DropdownButtonFormField<String>(
        isExpanded: true,
        initialValue: value,
        decoration: const InputDecoration(labelText: 'نوع الخصم'),
        items: const [
          DropdownMenuItem(value: 'NONE', child: Text('بدون خصم')),
          DropdownMenuItem(value: 'PERCENT', child: Text('نسبة %')),
          DropdownMenuItem(value: 'FIXED', child: Text('مبلغ ثابت')),
        ],
        onChanged: (v) => onChanged(v ?? 'NONE'),
      );

  Widget _itemCard(int index) {
    final item = _items[index];
    final products = _list('products');
    final centers = _list('cost_centers');
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text('بند ${index + 1}',
                    style: const TextStyle(
                        fontWeight: FontWeight.w800,
                        color: BrandColors.navy900)),
              ),
              if (_items.length > 1)
                IconButton(
                  tooltip: 'حذف البند',
                  icon: const Icon(Icons.delete_outline),
                  onPressed: () => setState(() {
                    _items.removeAt(index).dispose();
                  }),
                ),
            ],
          ),
          if (products.isNotEmpty) ...[
            DropdownButtonFormField<int?>(
              isExpanded: true,
              initialValue: item.productId,
              decoration: const InputDecoration(
                  labelText: 'منتج جاهز (اختياري)'),
              items: [
                const DropdownMenuItem<int?>(
                    value: null, child: Text('بند يدوي')),
                for (final p in products)
                  DropdownMenuItem<int?>(
                    value: (p['id'] as num).toInt(),
                    child: Text(textOr(p['name'], 'منتج')),
                  ),
              ],
              onChanged: (v) => setState(() {
                item.productId = v;
                item.unitId = null;
                if (v != null) {
                  final p = products.firstWhere(
                      (e) => (e['id'] as num).toInt() == v);
                  item.description.text = textOr(p['name']);
                  item.unitPrice.text =
                      ((p['price'] as num?)?.toDouble() ?? 0)
                          .toStringAsFixed(2);
                  final units = ((p['units'] as List?) ?? const [])
                      .cast<Map<String, dynamic>>();
                  if (units.isNotEmpty) {
                    final base = units.firstWhere(
                      (u) => u['is_base'] == true,
                      orElse: () => units.first,
                    );
                    item.unitId = (base['id'] as num).toInt();
                    item.unitPrice.text =
                        ((base['sale_price'] as num?)?.toDouble() ??
                                (p['price'] as num?)?.toDouble() ??
                                0)
                            .toStringAsFixed(2);
                  }
                }
              }),
            ),
            const SizedBox(height: 12),
          ],
          Builder(builder: (context) {
            final product = products.where(
                (e) => (e['id'] as num?)?.toInt() == item.productId);
            final units = product.isEmpty
                ? const <Map<String, dynamic>>[]
                : ((product.first['units'] as List?) ?? const [])
                    .cast<Map<String, dynamic>>();
            if (units.length <= 1) return const SizedBox.shrink();
            return Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: DropdownButtonFormField<int?>(
                isExpanded: true,
                initialValue: item.unitId,
                decoration: const InputDecoration(
                    labelText: 'وحدة البيع'),
                items: [
                  for (final u in units)
                    DropdownMenuItem<int?>(
                      value: (u['id'] as num).toInt(),
                      child: Text(textOr(u['label'], 'وحدة')),
                    ),
                ],
                onChanged: (v) => setState(() {
                  item.unitId = v;
                  final unit = units.where(
                      (u) => (u['id'] as num?)?.toInt() == v);
                  if (unit.isNotEmpty) {
                    item.unitPrice.text =
                        ((unit.first['sale_price'] as num?)
                                    ?.toDouble() ??
                                0)
                            .toStringAsFixed(2);
                  }
                }),
              ),
            );
          }),
          _field(item.description, 'وصف البند *'),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: _field(item.quantity, 'الكمية',
                    keyboard: const TextInputType.numberWithOptions(
                        decimal: true),
                    onChanged: (_) => setState(() {})),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: _field(
                    item.unitPrice,
                    'سعر الوحدة (${currencyNameAr(_currency)})',
                    keyboard: const TextInputType.numberWithOptions(
                        decimal: true),
                    onChanged: (_) => setState(() {})),
              ),
            ],
          ),
          MoreOptionsTile(
            title: 'خصم ومركز تكلفة وأرقام تسلسلية',
            children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: _discountTypeDropdown(item.discountType,
                    (v) => setState(() => item.discountType = v)),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: _field(item.discountValue, 'قيمة خصم البند',
                    keyboard: const TextInputType.numberWithOptions(
                        decimal: true),
                    onChanged: (_) => setState(() {})),
              ),
            ],
          ),
          const SizedBox(height: 12),
          if (centers.isNotEmpty) ...[
            DropdownButtonFormField<int?>(
              isExpanded: true,
              initialValue: item.costCenterId,
              decoration: const InputDecoration(
                  labelText: 'مركز التكلفة (اختياري)'),
              items: [
                const DropdownMenuItem<int?>(
                    value: null, child: Text('بدون مركز تكلفة')),
                for (final c in centers)
                  DropdownMenuItem<int?>(
                    value: (c['id'] as num).toInt(),
                    child: Text(textOr(c['name'], 'مركز تكلفة')),
                  ),
              ],
              onChanged: (v) =>
                  setState(() => item.costCenterId = v),
            ),
            const SizedBox(height: 12),
          ],
          _field(item.serials, 'الأرقام التسلسلية (اختياري)',
              lines: 2),
            ],
          ),
          const SizedBox(height: 8),
          Align(
            alignment: AlignmentDirectional.centerEnd,
            child: Text(
              'إجمالي البند: ${moneyAr(item.lineTotal, _currency)}',
              style: const TextStyle(
                  fontWeight: FontWeight.w800,
                  color: BrandColors.emerald700),
            ),
          ),
        ],
      ),
    );
  }

  Widget _totals() {
    Widget row(String label, double value, {bool bold = false}) =>
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: Row(
            children: [
              Expanded(child: Text(label)),
              Flexible(
                child: Text(moneyAr(value, _currency),
                    textAlign: TextAlign.end,
                    style: TextStyle(
                        fontWeight:
                            bold ? FontWeight.w800 : FontWeight.w600,
                        color: BrandColors.navy900,
                        fontSize: bold ? 16 : 13)),
              ),
            ],
          ),
        );
    return Column(
      children: [
        row('مجموع البنود', _itemsTotal),
        if (_invoiceDiscount > 0)
          row('خصم الفاتورة', -_invoiceDiscount),
        row('الخاضع للضريبة', _taxable),
        row('الضريبة', _tax),
        const Divider(),
        row('الإجمالي', _total, bold: true),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [
          SectionCard(
            icon: Icons.lock_outline,
            title: _editing
                ? 'تعذّر فتح تعديل المسودة'
                : 'تعذّر فتح إنشاء فاتورة',
            subtitle: arabicErrorMessage(_error!),
            child: OutlinedButton.icon(
              onPressed: _load,
              icon: const Icon(Icons.refresh),
              label: const Text('حاول مرة أخرى'),
            ),
          ),
        ],
      );
    }
    final customers = _list('customers');
    final currencies = _list('currencies');
    final methods = _list('payment_methods');
    final base = textOr(_options['base_currency']).toUpperCase();
    // MARSOUD-MOBILE-UX18-01 (item 7) — live total + save
    // actions pinned under the form.
    return PopScope(
      canPop: !_dirty,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop || !_dirty) return;
        if (await confirmLeaveDirty(context) && context.mounted) {
          Navigator.of(context).pop();
        }
      },
      child: Column(
      children: [
        Expanded(
          child: ListView(
      keyboardDismissBehavior:
          ScrollViewKeyboardDismissBehavior.onDrag,
      padding: const EdgeInsets.fromLTRB(14, 14, 14, 24),
      children: [
        if (_pendingDraft != null)
          ResumeDraftBar(
            onResume: () {
              final draft = _pendingDraft!;
              setState(() => _pendingDraft = null);
              _prefill(draft);
              _dirty = true;
            },
            onDiscard: () {
              setState(() => _pendingDraft = null);
              _clearDraft();
            },
          ),
        Text(_editing ? 'تعديل مسودة $_editNumber' : 'فاتورة جديدة',
            style: TextStyle(
                fontSize: 22,
                fontWeight: FontWeight.w800,
                color: BrandColors.navy900)),
        const SizedBox(height: 4),
        Text(
          _editing
              ? 'عدّل البنود والعميل والتواريخ ثم احفظ المسودة '
                  'أو أرسلها بعد مراجعة الملخص. العملة ثابتة '
                  'كما أُنشئت المسودة.'
              : 'احفظها مسودة أو أرسلها بعد مراجعة الملخص. '
                  'الفاتورة المرسلة لا تُرحّل محاسبيًا إلا عند أول دفعة.',
          style: TextStyle(
              color: BrandColors.slate500, height: 1.6, fontSize: 12.5),
        ),
        const SizedBox(height: 16),
        SectionCard(
          icon: Icons.person_outline,
          title: 'العميل والتواريخ',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              DropdownButtonFormField<int>(
                isExpanded: true,
                initialValue: _customerId,
                decoration:
                    const InputDecoration(labelText: 'العميل *'),
                items: [
                  for (final c in customers)
                    DropdownMenuItem<int>(
                      value: (c['id'] as num).toInt(),
                      child: Text(textOr(c['name'], 'عميل')),
                    ),
                ],
                onChanged: (v) => setState(() => _customerId = v),
              ),
              Align(
                alignment: AlignmentDirectional.centerStart,
                child: TextButton.icon(
                  onPressed: _quickAddCustomer,
                  icon: const Icon(Icons.person_add_alt_1),
                  label: const Text('إضافة عميل جديد'),
                ),
              ),
              MoreOptionsTile(
                title: 'التواريخ والعملة والضريبة',
                children: [
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  _dateButton('تاريخ الإصدار', _issueDate,
                      (d) => setState(() => _issueDate = d)),
                  _dateButton('تاريخ الاستحقاق', _dueDate,
                      (d) => setState(() => _dueDate = d)),
                ],
              ),
              const SizedBox(height: 12),
              DropdownButtonFormField<String>(
                isExpanded: true,
                initialValue: _currency,
                decoration:
                    const InputDecoration(labelText: 'عملة الفاتورة'),
                items: [
                  for (final c in currencies)
                    DropdownMenuItem<String>(
                      value: textOr(c['code']).toUpperCase(),
                      child: Text(textOr(c['name_ar'],
                          currencyNameAr(c['code']))),
                    ),
                ],
                onChanged: _editing
                    ? null
                    : (v) => setState(
                        () => _currency = v ?? _currency),
              ),
              const SizedBox(height: 12),
              _field(_taxRate, 'نسبة الضريبة %',
                  keyboard: const TextInputType.numberWithOptions(
                      decimal: true),
                  onChanged: (_) => setState(() {})),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('تذكيرات الاستحقاق للعميل'),
                value: _sendReminders,
                onChanged: (v) =>
                    setState(() => _sendReminders = v),
              ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),
        SectionCard(
          icon: Icons.list_alt_outlined,
          title: 'بنود الفاتورة',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (var i = 0; i < _items.length; i++) _itemCard(i),
              OutlinedButton.icon(
                onPressed: () =>
                    setState(() => _items.add(_ItemDraft())),
                icon: const Icon(Icons.add),
                label: const Text('إضافة بند'),
              ),
              const SizedBox(height: 16),
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: _discountTypeDropdown(
                        _invoiceDiscountType,
                        (v) => setState(
                            () => _invoiceDiscountType = v)),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: _field(
                        _invoiceDiscountValue, 'خصم على الفاتورة',
                        keyboard:
                            const TextInputType.numberWithOptions(
                                decimal: true),
                        onChanged: (_) => setState(() {})),
                  ),
                ],
              ),
              _totals(),
            ],
          ),
        ),
        const SizedBox(height: 14),
        MoreOptionsTile(
          icon: Icons.calendar_month_outlined,
          title: 'الدفعة المقدمة والأقساط (اختياري)',
          subtitle: 'فعّلها لو العميل هيدفع على دفعات',
          children: [
        SectionCard(
          icon: Icons.calendar_month_outlined,
          title: 'الدفعة المقدمة والأقساط',
          subtitle:
              'اختياري. عند الحفظ كمسودة تُحفظ خطة الأقساط المخصصة وتُفعّل عند الإرسال.',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('تفعيل الدفعة المقدمة / الأقساط'),
                value: _useInstallments,
                onChanged: (v) =>
                    setState(() => _useInstallments = v),
              ),
              if (_useInstallments) ...[
                _field(_downPayment,
                    'الدفعة المقدمة (${currencyNameAr(_currency)})',
                    keyboard: const TextInputType.numberWithOptions(
                        decimal: true),
                    onChanged: (_) => setState(() {})),
                DropdownButtonFormField<int>(
                  isExpanded: true,
                  initialValue: _downPaymentMethodId,
                  decoration: const InputDecoration(
                      labelText: 'طريقة دفع الدفعة المقدمة'),
                  items: [
                    for (final m in methods)
                      DropdownMenuItem<int>(
                        value: (m['id'] as num).toInt(),
                        child: Text(textOr(m['name'], 'طريقة دفع')),
                      ),
                  ],
                  onChanged: (v) =>
                      setState(() => _downPaymentMethodId = v),
                ),
                if (_currency != base) ...[
                  const SizedBox(height: 12),
                  _field(_exchangeRate, 'سعر الصرف عند التحصيل',
                      keyboard:
                          const TextInputType.numberWithOptions(
                              decimal: true)),
                ],
                const SizedBox(height: 12),
                SegmentedButton<String>(
                  segments: const [
                    ButtonSegment(
                        value: 'equal',
                        icon: Icon(Icons.balance_outlined),
                        label: Text('أقساط متساوية')),
                    ButtonSegment(
                        value: 'custom',
                        icon: Icon(Icons.tune_outlined),
                        label: Text('جدول مخصص')),
                  ],
                  selected: {_installmentMode},
                  onSelectionChanged: (v) => setState(
                      () => _installmentMode = v.first),
                ),
                const SizedBox(height: 12),
                if (_installmentMode == 'equal') ...[
                  _field(_installmentCount, 'عدد الأقساط',
                      keyboard: TextInputType.number),
                  _dateButton('تاريخ أول قسط', _installmentStart,
                      (d) => setState(() => _installmentStart = d)),
                ] else ...[
                  for (var i = 0; i < _customRows.length; i++)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 10),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(
                            child: _dateButton(
                                'الاستحقاق',
                                _customRows[i].date,
                                (d) => setState(
                                    () => _customRows[i].date = d)),
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: _field(
                                _customRows[i].amount, 'المبلغ',
                                keyboard: const TextInputType
                                    .numberWithOptions(decimal: true),
                                onChanged: (_) => setState(() {})),
                          ),
                          if (_customRows.length > 1)
                            IconButton(
                              tooltip: 'حذف القسط',
                              icon: const Icon(Icons.delete_outline),
                              onPressed: () => setState(() =>
                                  _customRows.removeAt(i).dispose()),
                            ),
                        ],
                      ),
                    ),
                  OutlinedButton.icon(
                    onPressed: () => setState(() => _customRows.add(
                        _InstallmentDraft(_customRows.last.date
                            .add(const Duration(days: 30))))),
                    icon: const Icon(Icons.add),
                    label: const Text('إضافة قسط'),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    'المطلوب توزيعه: '
                    '${moneyAr(_total - _down, _currency)}',
                    style: const TextStyle(
                        fontWeight: FontWeight.w700,
                        color: BrandColors.slate700),
                  ),
                ],
              ],
            ],
          ),
        ),
          ],
        ),
        const SizedBox(height: 14),
        MoreOptionsTile(
          icon: Icons.notes_outlined,
          title: 'ملاحظات وإرسال',
          children: [
        SectionCard(
          icon: Icons.notes_outlined,
          title: 'ملاحظات وإرسال',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _field(_notes, 'ملاحظات تظهر للعميل', lines: 3),
              _field(_internalNotes, 'ملاحظات داخلية', lines: 2),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text(
                    'إرسال إشعار بالبريد عند إرسال الفاتورة'),
                value: _emailCustomer,
                onChanged: (v) =>
                    setState(() => _emailCustomer = v),
              ),
            ],
          ),
        ),
          ],
        ),
      ],
          ),
        ),
        StickySaveBar(
          label: _editing ? 'حفظ وإرسال' : 'إنشاء وإرسال',
          icon: Icons.send_outlined,
          saving: _saving,
          onPressed: () => _submit(send: true),
          secondaryLabel:
              _editing ? 'حفظ التعديلات' : 'حفظ مسودة',
          onSecondary: () => _submit(send: false),
          trailing: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              const Text('الإجمالي',
                  style: TextStyle(
                      color: BrandColors.slate500, fontSize: 11)),
              Text(moneyAr(_total, _currency),
                  style: const TextStyle(
                      color: BrandColors.navy900,
                      fontWeight: FontWeight.w900,
                      fontSize: 15)),
            ],
          ),
        ),
      ],
      ),
    );
  }
}
