// MARSOUD-MOBILE-TKT-01 (2026-08-18) — عملائي المحتملين. Reads
// /api/v1/my/leads. Shows a filter chip row (stages from
// /api/v1/my/leads/stages) + a card per lead. Tap → detail.
// MARSOUD-MOBILE-LEAD-CREATE-01 (2026-09-03) — floating "+" now
// opens an in-page bottom sheet to add a new prospect straight
// from the phone (hits POST /api/v1/my/leads, same web pipeline).
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/mobile_extras_repository.dart';
import '../../data/realtime.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

final _stagesProvider =
    FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  ref.keepAliveFor(const Duration(minutes: 5));
  final r = await ref.watch(mobileExtrasRepoProvider).leadStages();
  return (r['stages'] as List).cast<Map<String, dynamic>>();
});

final _leadOptionsProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) {
  ref.keepAliveFor(const Duration(minutes: 5));
  return ref.watch(mobileExtrasRepoProvider).leadOptions();
});

// MARSOUD-MOBILE-UX18-01 (items 1+2+4+6) — family key is
// "status|q"; previous data stays on screen during refresh,
// paging appends, cards carry call/WhatsApp quick actions.
final _leadsProvider =
    FutureProvider.autoDispose.family<Map<String, dynamic>, String>((ref, key) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.leads);
  final parts = key.split('|');
  return ref.watch(mobileExtrasRepoProvider).leads(
        status: parts[0].isEmpty ? null : parts[0],
        q: parts.length > 1 ? parts[1] : null,
      );
});

class LeadsScreen extends ConsumerStatefulWidget {
  final bool openCreate;
  const LeadsScreen({super.key, this.openCreate = false});
  @override
  ConsumerState<LeadsScreen> createState() => _LeadsScreenState();
}

class _LeadsScreenState extends ConsumerState<LeadsScreen> {
  String? _status;
  String _q = '';
  Map<String, dynamic>? _lastData;
  final List<Map<String, dynamic>> _extra = [];
  bool _loadingMore = false;
  // أ3: contacted leads leave «الجداد» instantly.
  final Set<int> _contactedLocally = {};

  String get _key => '${_status ?? ''}|$_q';

  @override
  void initState() {
    super.initState();
    // Item 3: «عميل محتمل جديد» from home opens the form
    // directly, not just the list.
    ref
        .read(apiClientProvider)
        .peekCache('leads', query: {'limit': 50, 'offset': 0})
        .then((cached) {
      if (mounted && cached != null && _lastData == null) {
        setState(() => _lastData = cached);
      }
    });
    if (widget.openCreate) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _openCreateSheet(context);
      });
    }
  }

  Future<void> _loadMore(int shown) async {
    if (_loadingMore) return;
    setState(() => _loadingMore = true);
    try {
      final r = await ref
          .read(mobileExtrasRepoProvider)
          .leads(status: _status, q: _q, offset: shown);
      final rows =
          (r['leads'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
      if (mounted) setState(() => _extra.addAll(rows));
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(arabicErrorMessage(e)),
            backgroundColor: Colors.red.shade600));
      }
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final leadsAsync = ref.watch(_leadsProvider(_key));
    if (leadsAsync.hasValue) _lastData = leadsAsync.value;
    final stagesAsync = ref.watch(_stagesProvider);
    return Stack(
      children: [
        Builder(builder: (context) {
          final data = leadsAsync.valueOrNull ?? _lastData;
          if (data == null) {
            if (leadsAsync.hasError) {
              return Padding(
                padding: const EdgeInsets.all(16),
                child: ErrorCard(
                  error: leadsAsync.error,
                  onRetry: () =>
                      ref.invalidate(_leadsProvider(_key)),
                ),
              );
            }
            return const SkeletonList();
          }
          {
            final baseLeads =
                (data['leads'] as List?)?.cast<Map<String, dynamic>>() ??
                    const <Map<String, dynamic>>[];
            final leads = [
              for (final l in [...baseLeads, ..._extra])
                if (!(_status == 'NEW_LEAD' &&
                    _contactedLocally
                        .contains((l['id'] as num?)?.toInt())))
                  if (_contactedLocally
                      .contains((l['id'] as num?)?.toInt()))
                    {
                      ...l,
                      'status': 'CONTACTED',
                      'status_label_ar': 'تم التواصل',
                    }
                  else
                    l,
            ];
            final total = ((data['total'] as num?)?.toInt() ??
                    leads.length) -
                (_status == 'NEW_LEAD'
                    ? _contactedLocally.length
                    : 0);
            // ب4: lazy builder entries.
            final stamp = cacheStampOf(data);
            final entries = <Widget Function()>[
              () => RefreshingBar(visible: leadsAsync.isLoading),
              () => LastUpdatedStamp(
                  savedAt: stamp.$1, cached: stamp.$2),
              if (ref.watch(surfaceProvider
                  .select((s) => s.hasNew(Surface.leads))))
                () => NewDataChip(
                    onTap: () => ref
                        .read(surfaceProvider.notifier)
                        .bump([Surface.leads])),
              () => InstantSearchField(
                    hint: 'ابحث باسم العميل أو الهاتف…',
                    onSearch: (v) => setState(() {
                      _q = v;
                      _extra.clear();
                    }),
                  ),
              () => const SizedBox(height: 10),
              () => stagesAsync.maybeWhen(
                    data: (stages) => _StageChips(
                      stages: stages,
                      selected: _status,
                      onChanged: (s) => setState(() {
                        _status = s;
                        _extra.clear();
                      }),
                    ),
                    orElse: () => const SizedBox.shrink(),
                  ),
              () => const SizedBox(height: 8),
              if (leads.isEmpty)
                () => SectionCard(
                      child: EmptyState(
                        icon: Icons.person_search,
                        message: _q.isNotEmpty
                            ? 'لا نتائج لبحثك «$_q».'
                            : 'ما فيش عملاء محتملين حالياً. '
                                'أضف أول عميل محتمل وابدأ متابعته.',
                        actionLabel: _q.isNotEmpty
                            ? 'مسح البحث'
                            : 'عميل محتمل جديد',
                        actionIcon: _q.isNotEmpty
                            ? Icons.close
                            : Icons.person_add_alt_1,
                        onAction: () {
                          if (_q.isNotEmpty) {
                            setState(() {
                              _q = '';
                              _extra.clear();
                            });
                          } else {
                            _openCreateSheet(context);
                          }
                        },
                      ),
                    )
              else
                for (final l in leads)
                  () => _LeadCard(
                        lead: l,
                        onContacted: () => setState(() =>
                            _contactedLocally
                                .add((l['id'] as num).toInt())),
                      ),
              () => LoadMoreFooter(
                    shown: leads.length,
                    total: total,
                    loading: _loadingMore,
                    onLoadMore: () => _loadMore(leads.length),
                  ),
            ];
            return RefreshIndicator(
              color: BrandColors.emerald600,
              onRefresh: () async {
                setState(() => _extra.clear());
                ref.invalidate(_leadsProvider(_key));
              },
              child: ListView.builder(
                key: const PageStorageKey('leads-list'),
                padding: const EdgeInsets.fromLTRB(12, 12, 12, 96),
                itemCount: entries.length,
                itemBuilder: (_, i) => entries[i](),
              ),
            );
          }
        }),
        // MARSOUD-MOBILE-LEAD-CREATE-01 — anchored bottom-left in RTL
        // (LTR-adjusted by Directionality). Positioned instead of a
        // Scaffold.floatingActionButton because LeadsScreen is
        // embedded inside HomeShell's own Scaffold body.
        Positioned(
          right: 16,
          bottom: 16,
          child: FloatingActionButton.extended(
            heroTag: 'leads_add_fab',
            backgroundColor: BrandColors.emerald600,
            foregroundColor: Colors.white,
            icon: const Icon(Icons.person_add_alt_1),
            label: const Text('عميل جديد',
                style: TextStyle(fontWeight: FontWeight.w700)),
            onPressed: () => _openCreateSheet(context),
          ),
        ),
      ],
    );
  }

  Future<void> _openCreateSheet(BuildContext context) async {
    final created = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => Padding(
        padding: EdgeInsets.only(
          bottom: MediaQuery.of(ctx).viewInsets.bottom,
        ),
        child: const _AddLeadSheet(),
      ),
    );
    if (created == true && mounted) {
      ref.invalidate(_leadsProvider(_key));
    }
  }
}

class _AddLeadSheet extends ConsumerStatefulWidget {
  const _AddLeadSheet();
  @override
  ConsumerState<_AddLeadSheet> createState() => _AddLeadSheetState();
}

class _AddLeadSheetState extends ConsumerState<_AddLeadSheet> {
  final _formKey = GlobalKey<FormState>();
  final _clientNameCtl = TextEditingController();
  final _phoneCtl = TextEditingController();
  final _emailCtl = TextEditingController();
  final _waCtl = TextEditingController();
  final _serviceCtl = TextEditingController();
  final _expectedCtl = TextEditingController();
  final _requestCtl = TextEditingController();
  final _notesCtl = TextEditingController();
  final _meetingNotesCtl = TextEditingController();
  final _salesCtl = TextEditingController();
  final Set<String> _systems = {};
  String? _industry;
  String? _ideaStage;
  String? _leadType;
  String? _source;
  int? _campaignId;
  int? _assignedToId;
  DateTime? _nextMeeting;
  bool _saving = false;

  @override
  void dispose() {
    for (final c in [
      _clientNameCtl,
      _phoneCtl,
      _emailCtl,
      _waCtl,
      _serviceCtl,
      _expectedCtl,
      _requestCtl,
      _notesCtl,
      _meetingNotesCtl,
      _salesCtl,
    ]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _submit({bool dupOk = false}) async {
    if (!_formKey.currentState!.validate()) return;
    if (_serviceCtl.text.trim().isEmpty && _systems.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('اختر نظامًا مطلوبًا أو اكتب الخدمة المطلوبة.'),
        backgroundColor: Colors.red,
      ));
      return;
    }
    setState(() => _saving = true);
    try {
      await ref.read(mobileExtrasRepoProvider).createLead(
            clientName: _clientNameCtl.text.trim(),
            phone: _phoneCtl.text.trim(),
            serviceNeeded: _serviceCtl.text.trim(),
            email: _emailCtl.text.trim(),
            whatsappUsername: _waCtl.text.trim(),
            systemsNeeded: _systems.toList(),
            industry: _industry,
            ideaStage: _ideaStage,
            expectedValue: parseArabicNumber(_expectedCtl.text),
            leadType: _leadType,
            source: _source,
            campaignId: _campaignId,
            assignedToId: _assignedToId,
            requestDescription: _requestCtl.text.trim(),
            notes: _notesCtl.text.trim(),
            meetingNotes: _meetingNotesCtl.text.trim(),
            salesActionRequired: _salesCtl.text.trim(),
            nextMeeting: _nextMeeting?.toIso8601String(),
            dupOk: dupOk,
          );
      if (!mounted) return;
      Navigator.of(context).pop(true);
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('تمت إضافة العميل المحتمل'),
          backgroundColor: BrandColors.emerald600,
        ),
      );
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      final body = (e.body as Map?)?.cast<String, dynamic>() ?? const {};
      if (e.status == 409 && body['code'] == 'duplicate_lead' && !dupOk) {
        final dup =
            (body['duplicate'] as Map?)?.cast<String, dynamic>() ?? const {};
        final ok = await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            scrollable: true,
            title: const Text('يوجد عميل محتمل مشابه'),
            content: Text(
              'يوجد بالفعل «${textOr(dup['client_name'], 'عميل محتمل')}» '
              'بنفس الهاتف أو البريد'
              '${hasText(dup['status_label_ar']) ? ' وحالته: ${textOr(dup['status_label_ar'])}' : ''}.\n'
              'هل تريد إنشاء عميل محتمل جديد رغم ذلك؟',
              style: const TextStyle(height: 1.7),
            ),
            actions: [
              TextButton(
                  onPressed: () => Navigator.pop(ctx, false),
                  child: const Text('إلغاء')),
              FilledButton(
                  onPressed: () => Navigator.pop(ctx, true),
                  child: const Text('إنشاء رغم التكرار')),
            ],
          ),
        );
        if (ok == true && mounted) await _submit(dupOk: true);
        return;
      }
      final msg = e.status == 403
          ? 'ما عندكش صلاحية إضافة عميل محتمل — كلّم مدير المبيعات.'
          : e.userMessage;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(msg), backgroundColor: Colors.red.shade600),
      );
    } catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
            content: Text(arabicErrorMessage(e)),
            backgroundColor: Colors.red.shade600),
      );
    }
  }

  Widget _field(TextEditingController c, String label,
          {IconData? icon,
          TextInputType? keyboard,
          int lines = 1,
          bool required = false}) =>
      Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: TextFormField(
          controller: c,
          keyboardType: keyboard,
          minLines: lines,
          maxLines: lines == 1 ? 1 : lines + 2,
          decoration: InputDecoration(
            labelText: label,
            prefixIcon: icon == null ? null : Icon(icon),
            alignLabelWithHint: lines > 1,
          ),
          validator: required
              ? (v) => (v == null || v.trim().isEmpty) ? 'حقل مطلوب' : null
              : null,
        ),
      );

  Widget _label(String text) => Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: Text(text,
            style: const TextStyle(
                fontWeight: FontWeight.w800,
                color: BrandColors.navy900,
                fontSize: 13.5)),
      );

  Widget _stringDropdown(String label, String? value, List<String> items,
      ValueChanged<String?> onChanged) {
    if (items.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: DropdownButtonFormField<String?>(
        isExpanded: true,
        initialValue: value,
        decoration: InputDecoration(labelText: label),
        items: [
          const DropdownMenuItem<String?>(value: null, child: Text('غير محدد')),
          for (final item in items)
            DropdownMenuItem<String?>(value: item, child: Text(item)),
        ],
        onChanged: onChanged,
      ),
    );
  }

  Widget _codeDropdown(String label, String? value,
      List<Map<String, dynamic>> items, ValueChanged<String?> onChanged) {
    if (items.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: DropdownButtonFormField<String?>(
        isExpanded: true,
        initialValue: value,
        decoration: InputDecoration(labelText: label),
        items: [
          const DropdownMenuItem<String?>(value: null, child: Text('غير محدد')),
          for (final item in items)
            DropdownMenuItem<String?>(
              value: textOr(item['code'], ''),
              child: Text(textOr(item['label_ar'], 'اختيار')),
            ),
        ],
        onChanged: onChanged,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final optionsAsync = ref.watch(_leadOptionsProvider);
    final options = optionsAsync.valueOrNull ?? const {};
    List<String> labels(String key) => ((options[key] as List?) ?? const [])
        .map((e) => e.toString())
        .where((e) => e.isNotEmpty)
        .toList();
    List<Map<String, dynamic>> maps(String key) =>
        ((options[key] as List?) ?? const []).cast<Map<String, dynamic>>();
    // MARSOUD-MOBILE-UX18-01 (item 7) — essentials visible,
    // the rest folded, save pinned to the sheet bottom.
    return SizedBox(
      height: MediaQuery.of(context).size.height * 0.88,
      child: Form(
        key: _formKey,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Expanded(
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 24),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
            const Text('إضافة عميل محتمل جديد',
                textAlign: TextAlign.center,
                style: TextStyle(
                    fontSize: 17,
                    fontWeight: FontWeight.w800,
                    color: BrandColors.navy900)),
            const SizedBox(height: 6),
            const Text(
              'نفس اختيارات نموذج الويب. الاسم والهاتف والخدمة أو النظام المطلوب هي الأساس.',
              textAlign: TextAlign.center,
              style: TextStyle(
                  color: BrandColors.slate500, fontSize: 12, height: 1.6),
            ),
            const SizedBox(height: 16),
            if (optionsAsync.isLoading)
              const Padding(
                padding: EdgeInsets.only(bottom: 12),
                child: LinearProgressIndicator(),
              ),
            _field(_clientNameCtl, 'اسم العميل *',
                icon: Icons.person_outline, required: true),
            _field(_phoneCtl, 'رقم الجوال *',
                icon: Icons.phone_outlined,
                keyboard: TextInputType.phone,
                required: true),
            if (labels('systems').isNotEmpty) ...[
              _label('الأنظمة المطلوبة'),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final system in labels('systems'))
                    FilterChip(
                      label: Text(system),
                      selected: _systems.contains(system),
                      onSelected: (v) => setState(() =>
                          v ? _systems.add(system) : _systems.remove(system)),
                    ),
                ],
              ),
              const SizedBox(height: 12),
            ],
            _field(_serviceCtl, 'الخدمة المطلوبة (أو اختر نظامًا بالأعلى)',
                icon: Icons.work_outline),
            MoreOptionsTile(
              subtitle: 'البريد والمجال والمصدر والمسؤول والملاحظات',
              children: [
            _field(_emailCtl, 'البريد الإلكتروني',
                icon: Icons.email_outlined,
                keyboard: TextInputType.emailAddress),
            _field(_waCtl, 'اسم مستخدم واتساب (بدون @)',
                icon: Icons.chat_bubble_outline),
            _stringDropdown('المجال', _industry, labels('industries'),
                (v) => setState(() => _industry = v)),
            _stringDropdown('مرحلة الفكرة', _ideaStage, labels('idea_stages'),
                (v) => setState(() => _ideaStage = v)),
            _codeDropdown('نوع العميل المحتمل', _leadType, maps('lead_types'),
                (v) => setState(() => _leadType = v)),
            _codeDropdown('مصدر العميل', _source, maps('sources'),
                (v) => setState(() => _source = v)),
            if (maps('campaigns').isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: DropdownButtonFormField<int?>(
                  isExpanded: true,
                  initialValue: _campaignId,
                  decoration: const InputDecoration(labelText: 'الحملة'),
                  items: [
                    const DropdownMenuItem<int?>(
                        value: null, child: Text('بدون حملة')),
                    for (final c in maps('campaigns'))
                      DropdownMenuItem<int?>(
                        value: (c['id'] as num).toInt(),
                        child: Text(textOr(c['name'], 'حملة')),
                      ),
                  ],
                  onChanged: (v) => setState(() => _campaignId = v),
                ),
              ),
            if (maps('reps').isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: DropdownButtonFormField<int?>(
                  isExpanded: true,
                  initialValue: _assignedToId,
                  decoration:
                      const InputDecoration(labelText: 'مسؤول المبيعات'),
                  items: [
                    const DropdownMenuItem<int?>(
                        value: null, child: Text('أنا')),
                    for (final r in maps('reps'))
                      DropdownMenuItem<int?>(
                        value: (r['id'] as num).toInt(),
                        child: Text(textOr(r['name'], 'مسؤول')),
                      ),
                  ],
                  onChanged: (v) => setState(() => _assignedToId = v),
                ),
              ),
            _field(_expectedCtl, 'القيمة المتوقعة',
                icon: Icons.payments_outlined,
                keyboard: const TextInputType.numberWithOptions(decimal: true)),
            OutlinedButton.icon(
              onPressed: () async {
                final now = DateTime.now();
                final date = await showDatePicker(
                  context: context,
                  firstDate: now.subtract(const Duration(days: 365)),
                  lastDate: now.add(const Duration(days: 365 * 3)),
                  initialDate: _nextMeeting ?? now,
                );
                if (date == null || !mounted || !context.mounted) {
                  return;
                }
                final time = await showTimePicker(
                  context: context,
                  initialTime: _nextMeeting == null
                      ? const TimeOfDay(hour: 10, minute: 0)
                      : TimeOfDay.fromDateTime(_nextMeeting!),
                );
                if (!mounted) return;
                setState(() => _nextMeeting = DateTime(
                      date.year,
                      date.month,
                      date.day,
                      time?.hour ?? 10,
                      time?.minute ?? 0,
                    ));
              },
              icon: const Icon(Icons.event_outlined),
              label: Text(_nextMeeting == null
                  ? 'موعد الاجتماع التالي (اختياري)'
                  : 'الاجتماع: ${relativeDateTimeAr(_nextMeeting)}'),
            ),
            if (_nextMeeting != null)
              Align(
                alignment: AlignmentDirectional.centerStart,
                child: TextButton.icon(
                  onPressed: () => setState(() => _nextMeeting = null),
                  icon: const Icon(Icons.clear),
                  label: const Text('مسح موعد الاجتماع'),
                ),
              ),
            const SizedBox(height: 12),
            _field(_requestCtl, 'وصف طلب العميل', lines: 3),
            _field(_notesCtl, 'ملاحظات عامة', lines: 3),
            _field(_meetingNotesCtl, 'ملاحظات الاجتماع', lines: 3),
            _field(_salesCtl, 'إجراء مطلوب من المبيعات', lines: 2),
              ],
            ),
                  ],
                ),
              ),
            ),
            StickySaveBar(
              label: 'حفظ العميل المحتمل',
              saving: _saving,
              onPressed: () => _submit(),
            ),
          ],
        ),
      ),
    );
  }
}

class _StageChips extends StatelessWidget {
  final List<Map<String, dynamic>> stages;
  final String? selected;
  final ValueChanged<String?> onChanged;
  const _StageChips({
    required this.stages,
    required this.selected,
    required this.onChanged,
  });
  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: Row(
        children: [
          ChoiceChip(
            label: const Text('الكل'),
            selected: selected == null,
            onSelected: (_) => onChanged(null),
          ),
          const SizedBox(width: 6),
          for (final s in stages) ...[
            ChoiceChip(
              label: Text(textOr(s['label_ar'], 'مرحلة')),
              selected: selected == s['code'],
              onSelected: (_) => onChanged(s['code']?.toString()),
            ),
            const SizedBox(width: 6),
          ],
        ],
      ),
    );
  }
}

class _LeadCard extends ConsumerWidget {
  final Map<String, dynamic> lead;
  final VoidCallback? onContacted;
  const _LeadCard({required this.lead, this.onContacted});

  bool get _followupMissed {
    final dt = parseServerDateTime(lead['next_meeting']);
    if (dt == null) return false;
    final now = DateTime.now();
    return DateTime(dt.year, dt.month, dt.day)
        .isBefore(DateTime(now.year, now.month, now.day));
  }

  String get _digits =>
      '${lead['phone'] ?? ''}'.replaceAll(RegExp(r'[^0-9]'), '');

  Future<void> _call(BuildContext context, WidgetRef ref) async {
    final ok = await launchUrl(Uri.parse('tel:${lead['phone']}'),
        mode: LaunchMode.externalApplication);
    if (!ok && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('تعذّر بدء المكالمة على هذا الجهاز.')));
    }
  }

  Future<void> _whatsapp(BuildContext context, WidgetRef ref) async {
    final target = hasText(lead['whatsapp_username'])
        ? textOr(lead['whatsapp_username'], '').replaceAll('@', '')
        : _digits;
    if (target.isEmpty) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('فتح واتساب؟'),
        content: Text(
            'سيُفتح واتساب مع «${textOr(lead['client_name'], 'العميل المحتمل')}». '
            'لن تُرسل أي رسالة إلا إذا كتبتها وأرسلتها بنفسك.'),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('إلغاء')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('فتح واتساب')),
        ],
      ),
    );
    if (confirmed != true) return;
    // أ3: contact is logged (NEW_LEAD → CONTACTED server-side)
    // and the card leaves «الجداد» instantly, before WhatsApp
    // even opens. Guard dialog above stays as-is.
    onContacted?.call();
    final leadId = (lead['id'] as num?)?.toInt();
    if (leadId != null) {
      unawaited(ref
          .read(mobileExtrasRepoProvider)
          .leadWhatsappClick(leadId)
          .catchError((_) => <String, dynamic>{}));
    }
    final ok = await launchUrl(Uri.parse('https://wa.me/$target'),
        mode: LaunchMode.externalApplication);
    if (!ok && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('تعذّر فتح واتساب على هذا الجهاز.')));
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final id = lead['id'];
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: InkWell(
        onTap: () => context.push('/leads/$id'),
        borderRadius: BorderRadius.circular(12),
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      textOr(lead['client_name'], 'عميل محتمل'),
                      style: const TextStyle(
                          fontWeight: FontWeight.w700,
                          fontSize: 14,
                          color: BrandColors.navy900),
                    ),
                  ),
                  _StatusBadge(
                    label: textOr(lead['status_label_ar'], 'حالة أخرى'),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              if (hasText(lead['service_needed']))
                Text(
                  textOr(lead['service_needed']),
                  style: const TextStyle(
                      color: BrandColors.slate500, fontSize: 12),
                ),
              const SizedBox(height: 6),
              Row(
                children: [
                  const Icon(Icons.phone,
                      size: 14, color: BrandColors.slate400),
                  const SizedBox(width: 4),
                  Text(textOr(lead['phone'], 'لا يوجد هاتف'),
                      style: const TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 12,
                          fontFamily: 'Rubik')),
                  const Spacer(),
                  if (lead['next_meeting'] != null) ...[
                    Icon(Icons.event,
                        size: 14,
                        color: _followupMissed
                            ? BrandColors.red700
                            : BrandColors.slate400),
                    const SizedBox(width: 4),
                    Text(
                      relativeDateAr(lead['next_meeting'],
                          overdueWord: 'متابعة فاتت'),
                      style: TextStyle(
                          color: _followupMissed
                              ? BrandColors.red700
                              : BrandColors.slate500,
                          fontSize: 12,
                          fontWeight: _followupMissed
                              ? FontWeight.w800
                              : FontWeight.w500),
                    ),
                  ],
                ],
              ),
              // Item 6: call / WhatsApp straight from the card.
              // WhatsApp only OPENS the chat after an explicit
              // confirmation — nothing is sent by the app.
              if (hasText(lead['phone']) || hasText(lead['whatsapp_username']))
                Row(
                  children: [
                    if (hasText(lead['phone']))
                      TextButton.icon(
                        onPressed: () => _call(context, ref),
                        icon: const Icon(Icons.call, size: 16),
                        label: const Text('اتصال'),
                      ),
                    TextButton.icon(
                      onPressed: () => _whatsapp(context, ref),
                      icon: const Icon(Icons.chat_bubble_outline, size: 16),
                      label: const Text('واتساب'),
                    ),
                  ],
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _StatusBadge extends StatelessWidget {
  final String label;
  const _StatusBadge({required this.label});
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: BrandColors.slate100,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        label,
        style: const TextStyle(
            color: BrandColors.slate700,
            fontSize: 11,
            fontWeight: FontWeight.w600),
      ),
    );
  }
}
