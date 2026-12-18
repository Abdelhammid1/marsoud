// MARSOUD-MOBILE-FLUTTER — عهدي العينية (mirrors portal_emp/items_list.html).
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../widgets/gradient_button.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';

final _itemsProvider = FutureProvider.autoDispose<Map<String, dynamic>>(
    (ref) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.items);
  return ref.watch(myAccountRepoProvider).items();
});

class ItemsScreen extends ConsumerWidget {
  const ItemsScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(_itemsProvider);
    return async.when(
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_itemsProvider),
        ),
      ),
      data: (data) {
        final custodies = (data['custodies'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final requests = (data['requests'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final available = (data['available'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async => ref.invalidate(_itemsProvider),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
            children: [
              SectionCard(
                icon: Icons.inventory_2_outlined,
                title: 'طلب استلام عنصر',
                child: available.isEmpty
                    ? const EmptyState(
                        icon: Icons.inventory_2_outlined,
                        message: 'مافيش عناصر متاحة للطلب حالياً. لما الإدارة تضيف عناصر للمخزون هتقدر تطلبها من هنا.',
                      )
                    : _NewItemForm(
                        available: available,
                        onSubmit: () => ref.invalidate(_itemsProvider),
                      ),
              ),
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.edit_note_outlined,
                title: 'طلباتي',
                child: requests.isEmpty
                    ? const EmptyState(
                        icon: Icons.mail_outline,
                        message: 'لسه ما طلبتش عناصر. اختر عنصرًا من الأعلى وحالة طلبك هتظهر هنا.',
                      )
                    : Column(
                        children: [
                          for (final r in requests)
                            _ItemRequestRow(r: r),
                        ],
                      ),
              ),
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.archive_outlined,
                title: 'عهدي الحالية والسابقة',
                child: custodies.isEmpty
                    ? const EmptyState(
                        icon: Icons.folder_open,
                        message: 'لا عهد عناصر عليك بعد. بعد اعتماد طلبك هيظهر العنصر هنا حتى ترجّعه.',
                      )
                    : Column(
                        children: [
                          for (final c in custodies)
                            _ItemCustodyRow(c: c),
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

class _NewItemForm extends ConsumerStatefulWidget {
  final List<Map<String, dynamic>> available;
  final VoidCallback onSubmit;
  const _NewItemForm({required this.available, required this.onSubmit});
  @override
  ConsumerState<_NewItemForm> createState() => _NewItemFormState();
}

class _NewItemFormState extends ConsumerState<_NewItemForm> {
  int? _pickedItemId;
  final _purpose = TextEditingController();
  bool _submitting = false;

  @override
  void dispose() {
    _purpose.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_pickedItemId == null || _purpose.text.trim().isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('اختر عنصر واكتب الغرض.'),
      ));
      return;
    }
    setState(() => _submitting = true);
    try {
      await ref.read(myAccountRepoProvider).requestItem(
            itemId: _pickedItemId!,
            purpose: _purpose.text.trim(),
          );
      if (!mounted) return;
      _purpose.clear();
      setState(() => _pickedItemId = null);
      widget.onSubmit();
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('تم إرسال الطلب للاعتماد.'),
      ));
    } on ApiException catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        DropdownButtonFormField<int>(
          isExpanded: true,
          initialValue: _pickedItemId,
          decoration: const InputDecoration(labelText: 'العنصر'),
          items: [
            for (final it in widget.available)
              DropdownMenuItem(
                value: it['id'] as int,
                child: Text(
                  it['serial_number'] != null &&
                          (it['serial_number'] as String).isNotEmpty
                      ? '${it['name']} · SN: ${it['serial_number']}'
                      : (it['name'] ?? '—').toString(),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
          ],
          onChanged: (v) => setState(() => _pickedItemId = v),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _purpose,
          decoration: const InputDecoration(
            labelText: 'الغرض',
            hintText: 'مثلاً: مطلوب للعمل من المنزل',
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

class _ItemRequestRow extends StatelessWidget {
  final Map<String, dynamic> r;
  const _ItemRequestRow({required this.r});
  @override
  Widget build(BuildContext context) {
    final name = textOr(r['item_name'], '—');
    final purpose = textOr(r['purpose'], '—');
    final status = r['status'];
    final statusVal = status is Map ? status['value'] : status;
    late final StatusBadge b;
    switch (statusVal) {
      case 'PENDING':
        b = StatusBadge.pending('قيد الانتظار');
        break;
      case 'APPROVED':
        b = StatusBadge.approved('معتمدة');
        break;
      case 'REJECTED':
        b = StatusBadge.rejected('مرفوضة');
        break;
      default:
        b = StatusBadge.draft(enumLabelAr(statusVal, '—'));
    }
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  name,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w800,
                    fontSize: 13,
                  ),
                ),
              ),
              b,
            ],
          ),
          const SizedBox(height: 3),
          Text(
            purpose,
            style: const TextStyle(
              color: BrandColors.slate500,
              fontSize: 11,
              height: 1.5,
            ),
          ),
        ],
      ),
    );
  }
}

class _ItemCustodyRow extends StatelessWidget {
  final Map<String, dynamic> c;
  const _ItemCustodyRow({required this.c});
  @override
  Widget build(BuildContext context) {
    final name = textOr(c['item_name'], '—');
    final handed =
        relativeDateAr(c['handed_over_on']);
    final settled = relativeDateAr(c['settled_on']);
    final status = c['status'];
    final statusVal = status is Map ? status['value'] : status;
    late final StatusBadge b;
    switch (statusVal) {
      case 'ACTIVE':
        b = StatusBadge.partial('لدي حالياً');
        break;
      case 'RETURNED_GOOD':
        b = StatusBadge.approved('سُلِّمت سليمة');
        break;
      case 'RETURNED_DAMAGED':
        b = StatusBadge.overdue('تالفة');
        break;
      case 'LOST':
        b = StatusBadge.overdue('فقد');
        break;
      case 'TRANSFERRED':
        b = StatusBadge.pending('محوّلة');
        break;
      default:
        b = StatusBadge.draft(enumLabelAr(statusVal, '—'));
    }
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  name,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w800,
                    fontSize: 13,
                  ),
                ),
              ),
              b,
            ],
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 12,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              const Icon(Icons.download,
                  size: 12, color: BrandColors.slate500),
              const SizedBox(width: 4),
              Text('استلمت: ${handed.isEmpty ? '—' : handed}',
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 11,
                    fontFamily: 'Rubik',
                  )),
              const Icon(Icons.check_circle_outline,
                  size: 12, color: BrandColors.slate500),
              const SizedBox(width: 4),
              Text('سُويت: ${settled.isEmpty ? '—' : settled}',
                  style: const TextStyle(
                    color: BrandColors.slate500,
                    fontSize: 11,
                    fontFamily: 'Rubik',
                  )),
            ],
          ),
        ],
      ),
    );
  }
}
