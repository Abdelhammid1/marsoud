// MARSOUD-MOBILE-TASK-CREATE-01 (2026-09-17) — /tasks/new on
// mobile.
//
// Abdelhamid's Batch 2 feedback (Image 46): "عاوز اقدر أضيف مهمة
// زي ما بنضيفها ع الجهاز يكون فيها كل حاجة".  Mirrors the shape
// of app/templates/tasks/form.html but scoped to the fields a
// mobile user actually types on a phone; the ambitious extras
// (schedule modes, parent-task picker, milestones) are supported
// on the backend but omitted from the form UI to keep it usable
// on a small screen. Follow-ups can add them once the primary
// flow gets validated.
//
// Fields:
//   · العنوان         (required)
//   · الوصف           (multi-line)
//   · المشروع         (dropdown, optional)
//   · المكلَّفون       (multi-select, at least one)
//   · الأولوية        (chip row: منخفضة / متوسطة / عالية)
//   · الموعد النهائي  (date picker, optional)
//
// On success: pop back to /tasks with a "تم إنشاء المهمة" snackbar
// + invalidate the tasks list provider so the new row shows.
import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/form_drafts.dart';
import '../../data/my_account_repository.dart';
import '../../data/realtime_surfaces.dart';
import '../../utils/format.dart';
import '../../utils/rich_text.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

final _projectsProvider =
    FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(myAccountRepoProvider).projects();
  return (r['projects'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
});

final _optionsProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>(
        (ref) => ref.watch(myAccountRepoProvider).taskCreateOptions());

final _usersProvider =
    FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  final r = await ref.watch(myAccountRepoProvider).companyUsers();
  return (r['users'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
});


class TaskNewScreen extends ConsumerStatefulWidget {
  final int? copyFromId;
  const TaskNewScreen({super.key, this.copyFromId});
  @override
  ConsumerState<TaskNewScreen> createState() => _TaskNewScreenState();
}

class _TaskNewScreenState extends ConsumerState<TaskNewScreen> {
  final _title = TextEditingController();
  final _description = TextEditingController();
  final _notes = TextEditingController();
  final _assigneeSearch = TextEditingController();
  int? _projectId;
  int? _milestoneId;
  int? _parentTaskId;
  int? _templateId;
  final List<PlatformFile> _files = [];
  String _scheduleMode = 'NONE';
  DateTime? _scheduleStart;
  DateTime? _scheduleEnd;
  TimeOfDay? _scheduleTime;
  final Set<int> _excludeWeekdays = {};
  final List<DateTime> _excludeDates = [];
  bool _copyLoaded = false;
  final Set<int> _assigneeIds = {};
  String _priority = 'MEDIUM';
  DateTime? _deadline;
  bool _submitting = false;
  bool _meDefaulted = false;
  // ب6 — new-task draft (never for copy-from: that starts from
  // the copied task, not a stale draft).
  final _draftSaver = DraftAutosaver();
  Map<String, dynamic>? _pendingDraft;
  bool _submitted = false;

  bool get _dirty =>
      _title.text.trim().isNotEmpty ||
      _description.text.trim().isNotEmpty ||
      _notes.text.trim().isNotEmpty ||
      _files.isNotEmpty;

  Map<String, dynamic> _draftData() => {
        'title': _title.text,
        'description': _description.text,
        'notes': _notes.text,
        'priority': _priority,
        'project_id': _projectId,
        'assignee_ids': _assigneeIds.toList(),
        'deadline': _deadline?.toIso8601String(),
      };

  (int?, int?) get _ids {
    final session = ref.read(authProvider).valueOrNull;
    return (session?.user.id, session?.activeCompanyId);
  }

  void _queueDraft() {
    if (widget.copyFromId != null || _submitted) return;
    _draftSaver.schedule(() async {
      final (uid, cid) = _ids;
      await FormDrafts.save(
        userId: uid,
        companyId: cid,
        entity: 'task_new',
        fields: _draftData(),
      );
    });
  }

  Future<void> _clearDraft() async {
    final (uid, cid) = _ids;
    await FormDrafts.clear(
        userId: uid, companyId: cid, entity: 'task_new');
  }
  String? _error;
  String? _titleError;

  @override
  void initState() {
    super.initState();
    if (widget.copyFromId != null) {
      _loadCopy();
    } else {
      () async {
        final (uid, cid) = _ids;
        return FormDrafts.load(
            userId: uid, companyId: cid, entity: 'task_new');
      }()
          .then((d) {
        if (d != null && mounted && !_dirty) {
          setState(() => _pendingDraft = d);
        }
      });
    }
    for (final c in [_title, _description, _notes]) {
      c.addListener(_queueDraft);
    }
  }

  void _applyDraft(Map<String, dynamic> d) {
    setState(() {
      _pendingDraft = null;
      _title.text = (d['title'] ?? '').toString();
      _description.text = (d['description'] ?? '').toString();
      _notes.text = (d['notes'] ?? '').toString();
      _priority = (d['priority'] ?? 'MEDIUM').toString();
      _projectId = (d['project_id'] as num?)?.toInt();
      _assigneeIds
        ..clear()
        ..addAll(((d['assignee_ids'] as List?) ?? const [])
            .map((e) => (e as num?)?.toInt())
            .whereType<int>());
      _deadline = DateTime.tryParse((d['deadline'] ?? '').toString());
      _meDefaulted = _assigneeIds.isNotEmpty;
    });
  }

  Future<void> _loadCopy() async {
    try {
      final r = await ref
          .read(myAccountRepoProvider)
          .taskDetail(widget.copyFromId!);
      final t = (r['task'] as Map?)?.cast<String, dynamic>() ?? r;
      if (!mounted) return;
      setState(() {
        _copyLoaded = true;
        _title.text = textOr(t['title'], '');
        _description.text = stripHtml(t['description']?.toString());
        _notes.text = textOr(t['notes'], '');
        _priority = textOr(t['priority'], 'MEDIUM').toUpperCase();
        _projectId = (t['project_id'] as num?)?.toInt() ??
            ((t['project'] as Map?)?['id'] as num?)?.toInt();
        _milestoneId = (t['milestone_id'] as num?)?.toInt();
        _parentTaskId = (t['parent_task_id'] as num?)?.toInt();
        for (final a in (t['assignees'] as List?) ?? const []) {
          final id = ((a as Map?)?['id'] as num?)?.toInt();
          if (id != null) _assigneeIds.add(id);
        }
      });
    } catch (_) {}
  }

  @override
  void dispose() {
    _title.dispose();
    _description.dispose();
    _notes.dispose();
    _assigneeSearch.dispose();
    _draftSaver.dispose();
    super.dispose();
  }

  Future<void> _pickDate(
      DateTime? initial, ValueChanged<DateTime> onPicked) async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      firstDate: now.subtract(const Duration(days: 365)),
      lastDate: now.add(const Duration(days: 365 * 5)),
      initialDate: initial ?? now,
    );
    if (picked != null) onPicked(picked);
  }

  void _applyTemplate(Map<String, dynamic> template) {
    final p =
        (template['payload'] as Map?)?.cast<String, dynamic>() ?? const {};
    setState(() {
      _templateId = (template['id'] as num?)?.toInt();
      _title.text = textOr(p['title'], '');
      _description.text = stripHtml(p['description']?.toString());
      _notes.text = textOr(p['notes'], '');
      _priority = textOr(p['priority'], 'MEDIUM').toUpperCase();
      _projectId = (p['project_id'] as num?)?.toInt();
      _milestoneId = (p['milestone_id'] as num?)?.toInt();
      _parentTaskId = (p['parent_task_id'] as num?)?.toInt();
      _assigneeIds
        ..clear()
        ..addAll(((p['assignee_ids'] as List?) ?? const [])
            .map((e) => (e as num?)?.toInt())
            .whereType<int>());
      _deadline = null;
    });
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text(
          'بدأت من قالب «${textOr(template['name'], 'قالب')}» — حدّد الموعد وراجع البيانات.'),
    ));
  }

  Future<void> _deleteTemplate(
      List<Map<String, dynamic>> templates) async {
    final id = _templateId;
    if (id == null) return;
    final template = templates.where(
        (t) => (t['id'] as num?)?.toInt() == id);
    final name = template.isEmpty
        ? 'القالب'
        : textOr(template.first['name'], 'القالب');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('حذف قالب المهمة'),
        content: Text(
            'حذف قالب «$name» نهائيًا؟ المهام التي أُنشئت منه لن تتأثر.'),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('إلغاء')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('حذف القالب')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await ref
          .read(myAccountRepoProvider)
          .deleteTaskTemplate(id);
      if (!mounted) return;
      setState(() => _templateId = null);
      ref.invalidate(_optionsProvider);
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('تم حذف القالب.')));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    }
  }

  Future<void> _pickFiles() async {
    try {
      final result = await FilePicker.platform
          .pickFiles(allowMultiple: true, withData: false);
      if (result == null) return;
      setState(() => _files.addAll(result.files
          .where((f) => f.path != null && f.path!.isNotEmpty)));
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تعذّر اختيار الملفات. حاول مرة أخرى.')));
    }
  }

  Future<void> _quickProject(Map<String, dynamic> options) async {
    final customers = ((options['customers'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final managers = ((options['managers'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final types = ((options['project_types'] as List?) ?? const [])
        .map((e) => e.toString())
        .toList();
    final name = TextEditingController();
    final type =
        TextEditingController(text: types.isNotEmpty ? types.first : '');
    int? customerId =
        customers.isEmpty ? null : (customers.first['id'] as num).toInt();
    int? managerId =
        managers.isEmpty ? null : (managers.first['id'] as num).toInt();
    var start = DateTime.now();
    var end = start.add(const Duration(days: 30));
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialog) => AlertDialog(
          scrollable: true,
          title: const Text('مشروع جديد سريع'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                  controller: name,
                  decoration:
                      const InputDecoration(labelText: 'اسم المشروع *')),
              const SizedBox(height: 12),
              TextField(
                  controller: type,
                  decoration:
                      const InputDecoration(labelText: 'نوع المشروع *')),
              const SizedBox(height: 12),
              DropdownButtonFormField<int>(
                isExpanded: true,
                initialValue: customerId,
                decoration: const InputDecoration(labelText: 'العميل *'),
                items: [
                  for (final c in customers)
                    DropdownMenuItem(
                        value: (c['id'] as num).toInt(),
                        child: Text(textOr(c['name'], 'عميل'))),
                ],
                onChanged: (v) => setDialog(() => customerId = v),
              ),
              const SizedBox(height: 12),
              DropdownButtonFormField<int>(
                isExpanded: true,
                initialValue: managerId,
                decoration:
                    const InputDecoration(labelText: 'مدير المشروع *'),
                items: [
                  for (final m in managers)
                    DropdownMenuItem(
                        value: (m['id'] as num).toInt(),
                        child: Text(textOr(m['name'], 'مدير'))),
                ],
                onChanged: (v) => setDialog(() => managerId = v),
              ),
              const SizedBox(height: 12),
              OutlinedButton.icon(
                onPressed: () =>
                    _pickDate(start, (d) => setDialog(() => start = d)),
                icon: const Icon(Icons.event_outlined),
                label: Text('البداية: ${dateAr(start)}'),
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                onPressed: () =>
                    _pickDate(end, (d) => setDialog(() => end = d)),
                icon: const Icon(Icons.event_available_outlined),
                label: Text('النهاية: ${dateAr(end)}'),
              ),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('إلغاء')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('إنشاء المشروع')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    try {
      final r = await ref.read(myAccountRepoProvider).quickCreateProject({
        'name': name.text.trim(),
        'type': type.text.trim(),
        'customer_id': customerId,
        'manager_id': managerId,
        'start_date': _fmtDate(start),
        'end_date': _fmtDate(end),
      });
      final id = ((r['project'] as Map?)?['id'] as num?)?.toInt();
      ref.invalidate(_projectsProvider);
      ref.invalidate(_optionsProvider);
      if (!mounted) return;
      setState(() {
        _projectId = id;
        _milestoneId = null;
        _parentTaskId = null;
      });
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('تم إنشاء المشروع واختياره.')));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    }
  }

  Future<void> _quickMilestone() async {
    if (_projectId == null) return;
    final name = TextEditingController();
    DateTime? target;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialog) => AlertDialog(
          scrollable: true,
          title: const Text('مرحلة جديدة'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                  controller: name,
                  decoration:
                      const InputDecoration(labelText: 'اسم المرحلة *')),
              const SizedBox(height: 12),
              OutlinedButton.icon(
                onPressed: () =>
                    _pickDate(target, (d) => setDialog(() => target = d)),
                icon: const Icon(Icons.event_outlined),
                label: Text(target == null
                    ? 'تاريخ مستهدف (اختياري)'
                    : 'المستهدف: ${dateAr(target!)}'),
              ),
            ],
          ),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('إلغاء')),
            FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: const Text('إضافة المرحلة')),
          ],
        ),
      ),
    );
    if (ok != true || name.text.trim().isEmpty) return;
    try {
      final r =
          await ref.read(myAccountRepoProvider).quickCreateMilestone({
        'project_id': _projectId,
        'name': name.text.trim(),
        if (target != null) 'target_date': _fmtDate(target!),
      });
      final id = ((r['milestone'] as Map?)?['id'] as num?)?.toInt();
      ref.invalidate(_optionsProvider);
      if (!mounted) return;
      setState(() => _milestoneId = id);
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('تمت إضافة المرحلة واختيارها.')));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    }
  }

  @override
  Widget build(BuildContext context) {
    // MARSOUD-MOBILE-UX18-01 (item 7) — quick create: «أنا» is
    // the default assignee so title+save is enough.
    ref.listen(_usersProvider, (_, next) {
      final users = next.valueOrNull;
      if (users == null || _meDefaulted || widget.copyFromId != null) {
        return;
      }
      _meDefaulted = true;
      final me = users.where((u) => u['is_me'] == true);
      if (me.isNotEmpty && _assigneeIds.isEmpty && mounted) {
        setState(() =>
            _assigneeIds.add((me.first['id'] as num).toInt()));
      }
    });
    final projectsAsync = ref.watch(_projectsProvider);
    final usersAsync = ref.watch(_usersProvider);
    final optionsAsync = ref.watch(_optionsProvider);
    final options = optionsAsync.valueOrNull ?? const {};
    final templates = ((options['templates'] as List?) ?? const [])
        .cast<Map<String, dynamic>>();
    final milestonesByProject =
        (options['milestones_by_project'] as Map?)
                ?.cast<String, dynamic>() ??
            const {};
    final milestones = _projectId == null
        ? const <Map<String, dynamic>>[]
        : ((milestonesByProject['$_projectId'] as List?) ?? const [])
            .cast<Map<String, dynamic>>();
    final parents = ((options['parent_tasks'] as List?) ?? const [])
        .cast<Map<String, dynamic>>()
        .where((t) =>
            _projectId == null ||
            (t['project_id'] as num?)?.toInt() == _projectId ||
            (t['id'] as num?)?.toInt() == _parentTaskId)
        .toList();
    return PopScope(
      canPop: !_dirty || _submitted,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        final leave = await confirmLeaveDirty(context);
        if (leave && context.mounted) Navigator.of(context).pop();
      },
      child: Scaffold(
      // MARSOUD-MOBILE-UX18-01 (item 7) — sticky save bar.
      bottomNavigationBar: StickySaveBar(
        label: _scheduleMode == 'NONE' ? 'إنشاء المهمة' : 'جدولة المهمة',
        saving: _submitting,
        onPressed: _submit,
        secondaryLabel: 'إلغاء',
        onSecondary: () => Navigator.of(context).maybePop(),
        trailing: _error == null
            ? null
            : Text(_error!,
                style: const TextStyle(
                    color: BrandColors.red700,
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700)),
      ),
      body: SafeArea(
        child: SingleChildScrollView(
          keyboardDismissBehavior:
              ScrollViewKeyboardDismissBehavior.onDrag,
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'مهمة جديدة',
                style: TextStyle(
                  color: BrandColors.navy900,
                  fontSize: 18,
                  fontWeight: FontWeight.w800,
                ),
              ),
              const SizedBox(height: 4),
              Text(
                _copyLoaded
                    ? 'نسخة من مهمة سابقة — المرفقات والتعليقات والمهام الفرعية لا تُنسخ. راجع الموعد قبل الإنشاء.'
                    : 'اكتب العنوان واضغط إنشاء — أنت المكلَّف افتراضيًا، وباقي الاختيارات في «خيارات إضافية».',
                style: const TextStyle(
                    color: BrandColors.slate500, fontSize: 12, height: 1.6),
              ),
              if (_pendingDraft != null) ...[
                const SizedBox(height: 12),
                ResumeDraftBar(
                  onResume: () => _applyDraft(_pendingDraft!),
                  onDiscard: () {
                    setState(() => _pendingDraft = null);
                    _clearDraft();
                  },
                ),
              ],
              const SizedBox(height: 16),
              if (templates.isNotEmpty) ...[
                SectionCard(
                  icon: Icons.content_copy_outlined,
                  title: 'ابدأ من قالب',
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      DropdownButtonFormField<int?>(
                    isExpanded: true,
                    initialValue: _templateId,
                    decoration: const InputDecoration(
                        labelText: 'اختر قالبًا جاهزًا'),
                    items: [
                      const DropdownMenuItem<int?>(
                          value: null, child: Text('بدون قالب')),
                      for (final t in templates)
                        DropdownMenuItem<int?>(
                          value: (t['id'] as num).toInt(),
                          child: Text(textOr(t['name'], 'قالب')),
                        ),
                    ],
                    onChanged: (v) {
                      if (v == null) {
                        setState(() => _templateId = null);
                        return;
                      }
                      _applyTemplate(templates.firstWhere(
                          (t) => (t['id'] as num).toInt() == v));
                    },
                      ),
                      if (_templateId != null)
                        Align(
                          alignment:
                              AlignmentDirectional.centerStart,
                          child: TextButton.icon(
                            onPressed: () =>
                                _deleteTemplate(templates),
                            icon: const Icon(Icons.delete_outline),
                            label: const Text('حذف هذا القالب'),
                          ),
                        ),
                    ],
                  ),
                ),
                const SizedBox(height: 16),
              ],

              // ── العنوان ────────────────────────────────
              const _FieldLabel(text: 'العنوان *'),
              TextField(
                controller: _title,
                maxLength: 200,
                textInputAction: TextInputAction.next,
                decoration: InputDecoration(
                  hintText: 'اكتب عنوان المهمة…',
                  border: const OutlineInputBorder(),
                  errorText: _titleError,
                ),
                onChanged: (_) {
                  if (_titleError != null) {
                    setState(() => _titleError = null);
                  }
                },
              ),
              const SizedBox(height: 16),

              // ── خيارات إضافية (مطوية) ───────────────────
              MoreOptionsTile(
                subtitle: 'الوصف والمشروع والمرحلة والأولوية',
                children: [
              const _FieldLabel(text: 'الوصف'),
              TextField(
                controller: _description,
                maxLines: 4,
                minLines: 3,
                decoration: const InputDecoration(
                  hintText: 'تفاصيل المهمة، خطوات التنفيذ، أي معلومة إضافية…',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 16),

              // ── المشروع ─────────────────────────────────
              const _FieldLabel(text: 'المشروع (اختياري)'),
              projectsAsync.when(
                loading: () => const LinearProgressIndicator(),
                error: (e, _) => Text(
                    arabicErrorMessage(e),
                    style: const TextStyle(color: BrandColors.red500)),
                data: (list) => DropdownButtonFormField<int?>(
                  isExpanded: true,
                  initialValue: _projectId,
                  decoration: const InputDecoration(
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    const DropdownMenuItem<int?>(
                      value: null,
                      child: Text('— بدون مشروع —'),
                    ),
                    for (final p in list)
                      DropdownMenuItem<int?>(
                        value: p['id'] as int,
                        child: Text((p['name'] ?? '').toString()),
                      ),
                  ],
                  onChanged: (v) => setState(() {
                        _projectId = v;
                        _milestoneId = null;
                        _parentTaskId = null;
                      }),
                ),
              ),
              if (options['can_create_project'] == true)
                Align(
                  alignment: AlignmentDirectional.centerStart,
                  child: TextButton.icon(
                    onPressed: () => _quickProject(options),
                    icon: const Icon(Icons.create_new_folder_outlined),
                    label: const Text('إنشاء مشروع جديد بسرعة'),
                  ),
                ),
              const SizedBox(height: 8),
              const _FieldLabel(text: 'المرحلة (اختياري)'),
              DropdownButtonFormField<int?>(
                isExpanded: true,
                initialValue: _milestoneId,
                decoration: const InputDecoration(
                    border: OutlineInputBorder()),
                items: [
                  const DropdownMenuItem<int?>(
                      value: null, child: Text('بدون مرحلة')),
                  for (final m in milestones)
                    DropdownMenuItem<int?>(
                      value: (m['id'] as num).toInt(),
                      child: Text(textOr(m['name'], 'مرحلة')),
                    ),
                  if (_milestoneId != null &&
                      !milestones.any((m) =>
                          (m['id'] as num?)?.toInt() == _milestoneId))
                    DropdownMenuItem<int?>(
                      value: _milestoneId,
                      child: const Text('المرحلة الحالية'),
                    ),
                ],
                onChanged: _projectId == null
                    ? null
                    : (v) => setState(() => _milestoneId = v),
              ),
              if (_projectId != null &&
                  options['can_manage_projects'] == true)
                Align(
                  alignment: AlignmentDirectional.centerStart,
                  child: TextButton.icon(
                    onPressed: _quickMilestone,
                    icon: const Icon(Icons.add),
                    label: const Text('إضافة مرحلة جديدة'),
                  ),
                ),
              const SizedBox(height: 12),
              const _FieldLabel(text: 'مهمة أب (اختياري)'),
              DropdownButtonFormField<int?>(
                isExpanded: true,
                initialValue: _parentTaskId,
                decoration: const InputDecoration(
                    border: OutlineInputBorder()),
                items: [
                  const DropdownMenuItem<int?>(
                      value: null, child: Text('بدون — مهمة أساسية')),
                  for (final t in parents)
                    DropdownMenuItem<int?>(
                      value: (t['id'] as num).toInt(),
                      child: Text(textOr(t['title'], 'مهمة'),
                          overflow: TextOverflow.ellipsis),
                    ),
                ],
                onChanged: (v) => setState(() => _parentTaskId = v),
              ),
              const SizedBox(height: 6),
              const Text(
                'لو حددت مهمة أب، دي هتبقى مهمة فرعية تابعة لها.',
                style: TextStyle(
                    color: BrandColors.slate500, fontSize: 11.5),
              ),
              const SizedBox(height: 16),

              // ── الأولوية ───────────────────────────────
              const _FieldLabel(text: 'الأولوية'),
              Wrap(
                spacing: 8,
                children: [
                  _PriorityChip(
                    label: 'منخفضة',
                    value: 'LOW',
                    active: _priority == 'LOW',
                    color: BrandColors.slate500,
                    onTap: () => setState(() => _priority = 'LOW'),
                  ),
                  _PriorityChip(
                    label: 'متوسطة',
                    value: 'MEDIUM',
                    active: _priority == 'MEDIUM',
                    color: BrandColors.emerald600,
                    onTap: () => setState(() => _priority = 'MEDIUM'),
                  ),
                  _PriorityChip(
                    label: 'عالية',
                    value: 'HIGH',
                    active: _priority == 'HIGH',
                    color: BrandColors.amber700,
                    onTap: () => setState(() => _priority = 'HIGH'),
                  ),
                  _PriorityChip(
                    label: 'عاجلة',
                    value: 'URGENT',
                    active: _priority == 'URGENT',
                    color: BrandColors.red700,
                    onTap: () => setState(() => _priority = 'URGENT'),
                  ),
                ],
              ),
                ],
              ),
              const SizedBox(height: 16),

              // ── الموعد النهائي ─────────────────────────
              const _FieldLabel(text: 'الموعد النهائي (اختياري)'),
              InkWell(
                onTap: () async {
                  final now = DateTime.now();
                  final picked = await showDatePicker(
                    context: context,
                    firstDate: now,
                    lastDate: now.add(const Duration(days: 365 * 5)),
                    initialDate: _deadline ?? now,
                  );
                  if (picked != null) setState(() => _deadline = picked);
                },
                child: Container(
                  padding: const EdgeInsets.symmetric(
                      horizontal: 12, vertical: 14),
                  decoration: BoxDecoration(
                    border: Border.all(color: BrandColors.slate200),
                    borderRadius: BorderRadius.circular(6),
                  ),
                  child: Row(
                    children: [
                      const Icon(Icons.event,
                          size: 18, color: BrandColors.slate500),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          _deadline == null
                              ? 'اضغط لاختيار تاريخ'
                              : relativeDateAr(_deadline!),
                          style: TextStyle(
                            color: _deadline == null
                                ? BrandColors.slate400
                                : BrandColors.slate700,
                            fontSize: 14,
                          ),
                        ),
                      ),
                      if (_deadline != null)
                        IconButton(
                          icon: const Icon(Icons.clear, size: 16),
                          onPressed: () =>
                              setState(() => _deadline = null),
                        ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 10),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final (label, days) in const [
                    ('النهارده', 0),
                    ('بكرة', 1),
                    ('بعد أسبوع', 7),
                    ('بعد شهر', 30),
                  ])
                    ActionChip(
                      label: Text(label),
                      onPressed: () => setState(() => _deadline =
                          DateTime.now().add(Duration(days: days))),
                    ),
                  ActionChip(
                    label: const Text('آخر الأسبوع'),
                    onPressed: () => setState(() {
                      final now = DateTime.now();
                      var add = (DateTime.thursday - now.weekday) % 7;
                      if (add < 0) add += 7;
                      _deadline = now.add(Duration(days: add));
                    }),
                  ),
                  if (_deadline != null)
                    ActionChip(
                      avatar: const Icon(Icons.clear, size: 15),
                      label: const Text('مسح'),
                      onPressed: () => setState(() => _deadline = null),
                    ),
                ],
              ),
              const SizedBox(height: 16),

              // ── المكلَّفون ───────────────────────────────
              const _FieldLabel(text: 'المكلَّفون *'),
              usersAsync.when(
                loading: () => const Center(
                    child: Padding(
                        padding: EdgeInsets.all(12),
                        child: LinearProgressIndicator())),
                error: (e, _) => Text(
                    e is ApiException
                        ? e.userMessage
                        : 'تعذّر جلب المستخدمين',
                    style: const TextStyle(color: BrandColors.red500)),
                data: (users) {
                  final q = _assigneeSearch.text.trim().toLowerCase();
                  final visible = users
                      .where((u) =>
                          q.isEmpty ||
                          textOr(u['name'], '').toLowerCase().contains(q) ||
                          textOr(u['email'], '').toLowerCase().contains(q))
                      .toList();
                  final me = users.where((u) => u['is_me'] == true);
                  return Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (users.length > 8) ...[
                        TextField(
                          controller: _assigneeSearch,
                          onChanged: (_) => setState(() {}),
                          decoration: const InputDecoration(
                            hintText: 'ابحث بالاسم…',
                            prefixIcon: Icon(Icons.search),
                          ),
                        ),
                        const SizedBox(height: 8),
                      ],
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          ActionChip(
                            avatar: const Icon(Icons.person_outline,
                                size: 16),
                            label: const Text('أنا'),
                            onPressed: me.isEmpty
                                ? null
                                : () => setState(() => _assigneeIds.add(
                                    (me.first['id'] as num).toInt())),
                          ),
                          ActionChip(
                            avatar:
                                const Icon(Icons.clear_all, size: 16),
                            label: const Text('مسح الكل'),
                            onPressed: () => setState(_assigneeIds.clear),
                          ),
                          Chip(
                              label: Text(
                                  'المختارون: ${_assigneeIds.length}')),
                        ],
                      ),
                      const SizedBox(height: 8),
                      Container(
                        constraints:
                            const BoxConstraints(maxHeight: 280),
                        decoration: BoxDecoration(
                          border: Border.all(color: BrandColors.slate200),
                          borderRadius: BorderRadius.circular(14),
                          color: BrandColors.slate50,
                        ),
                        child: ListView(
                          shrinkWrap: true,
                          children: [
                            for (final u in visible)
                              CheckboxListTile(
                                dense: true,
                                controlAffinity:
                                    ListTileControlAffinity.leading,
                                value: _assigneeIds
                                    .contains((u['id'] as num).toInt()),
                                onChanged: (checked) => setState(() {
                                  final id = (u['id'] as num).toInt();
                                  if (checked == true) {
                                    _assigneeIds.add(id);
                                  } else {
                                    _assigneeIds.remove(id);
                                  }
                                }),
                                title: Text(
                                  '${textOr(u['name'], 'عضو الفريق')}'
                                  '${u['is_me'] == true ? ' (أنا)' : ''}',
                                  style: const TextStyle(fontSize: 13),
                                ),
                                subtitle: hasText(u['email'])
                                    ? Text(textOr(u['email']),
                                        style: const TextStyle(
                                            fontSize: 11))
                                    : null,
                              ),
                          ],
                        ),
                      ),
                    ],
                  );
                }              ),
              const SizedBox(height: 20),
              MoreOptionsTile(
                title: 'ملاحظات ومرفقات وجدولة',
                subtitle: 'اختياري — افتحها لو تحتاجها',
                children: [
                    TextField(
                      controller: _notes,
                      minLines: 2,
                      maxLines: 5,
                      decoration: const InputDecoration(
                        labelText: 'ملاحظات (اختياري)',
                        alignLabelWithHint: true,
                      ),
                    ),
                    const SizedBox(height: 14),
                    const _FieldLabel(text: 'المرفقات'),
                    OutlinedButton.icon(
                      onPressed: _pickFiles,
                      icon: const Icon(Icons.attach_file),
                      label: const Text('اختيار ملفات'),
                    ),
                    const SizedBox(height: 6),
                    const Text(
                      'PDF / صور / Word / Excel / ZIP وغيرها — بحد أقصى 50 ميجا لكل ملف. تُرفع بعد إنشاء المهمة.',
                      style: TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 11.5,
                          height: 1.6),
                    ),
                    if (_files.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: [
                          for (var i = 0; i < _files.length; i++)
                            InputChip(
                              avatar: const Icon(
                                  Icons.insert_drive_file_outlined,
                                  size: 16),
                              label: Text(_files[i].name),
                              onDeleted: () =>
                                  setState(() => _files.removeAt(i)),
                            ),
                        ],
                      ),
                    ],
                    const SizedBox(height: 18),
                    const _FieldLabel(text: 'جدولة أو تكرار (اختياري)'),
                    SegmentedButton<String>(
                      segments: const [
                        ButtonSegment(
                            value: 'NONE',
                            icon: Icon(Icons.play_arrow_outlined),
                            label: Text('الآن')),
                        ButtonSegment(
                            value: 'ONCE',
                            icon: Icon(Icons.event_outlined),
                            label: Text('لاحقًا')),
                        ButtonSegment(
                            value: 'DAILY',
                            icon: Icon(Icons.repeat_outlined),
                            label: Text('يومي')),
                      ],
                      selected: {_scheduleMode},
                      onSelectionChanged: (v) =>
                          setState(() => _scheduleMode = v.first),
                    ),
                    if (_scheduleMode != 'NONE') ...[
                      const SizedBox(height: 12),
                      const Text(
                        'المهمة لن تُنشأ الآن؛ ستُنشأ تلقائيًا في التاريخ المحدد، وكل يوم داخل الفترة عند اختيار التكرار اليومي.',
                        style: TextStyle(
                            color: BrandColors.slate500,
                            fontSize: 12,
                            height: 1.65),
                      ),
                      const SizedBox(height: 10),
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          OutlinedButton.icon(
                            onPressed: () => _pickDate(_scheduleStart,
                                (d) => setState(() => _scheduleStart = d)),
                            icon: const Icon(Icons.event_outlined),
                            label: Text(_scheduleStart == null
                                ? 'تاريخ البدء'
                                : 'البدء: ${dateAr(_scheduleStart!)}'),
                          ),
                          if (_scheduleMode == 'DAILY')
                            OutlinedButton.icon(
                              onPressed: () => _pickDate(_scheduleEnd,
                                  (d) => setState(() => _scheduleEnd = d)),
                              icon: const Icon(
                                  Icons.event_available_outlined),
                              label: Text(_scheduleEnd == null
                                  ? 'تاريخ الانتهاء'
                                  : 'الانتهاء: ${dateAr(_scheduleEnd!)}'),
                            ),
                          OutlinedButton.icon(
                            onPressed: () async {
                              final picked = await showTimePicker(
                                context: context,
                                initialTime:
                                    _scheduleTime ?? TimeOfDay.now(),
                              );
                              if (picked != null) {
                                setState(() => _scheduleTime = picked);
                              }
                            },
                            icon: const Icon(Icons.schedule_outlined),
                            label: Text(_scheduleTime == null
                                ? 'الساعة (اختياري)'
                                : 'الساعة: ${_scheduleTime!.format(context)}'),
                          ),
                        ],
                      ),
                      if (_scheduleMode == 'DAILY') ...[
                        const SizedBox(height: 14),
                        const _FieldLabel(
                            text: 'استثناء أيام الأسبوع (اختياري)'),
                        Wrap(
                          spacing: 6,
                          runSpacing: 6,
                          children: [
                            for (final (label, weekday) in const [
                              ('السبت', 5),
                              ('الأحد', 6),
                              ('الإثنين', 0),
                              ('الثلاثاء', 1),
                              ('الأربعاء', 2),
                              ('الخميس', 3),
                              ('الجمعة', 4),
                            ])
                              FilterChip(
                                label: Text(label),
                                selected:
                                    _excludeWeekdays.contains(weekday),
                                onSelected: (v) => setState(() => v
                                    ? _excludeWeekdays.add(weekday)
                                    : _excludeWeekdays.remove(weekday)),
                              ),
                          ],
                        ),
                        const SizedBox(height: 12),
                        OutlinedButton.icon(
                          onPressed: () => _pickDate(null, (d) {
                            if (!_excludeDates.contains(d)) {
                              setState(() => _excludeDates.add(d));
                            }
                          }),
                          icon: const Icon(Icons.event_busy_outlined),
                          label: const Text('استثناء تاريخ معيّن'),
                        ),
                        if (_excludeDates.isNotEmpty) ...[
                          const SizedBox(height: 8),
                          Wrap(
                            spacing: 6,
                            runSpacing: 6,
                            children: [
                              for (var i = 0;
                                  i < _excludeDates.length;
                                  i++)
                                InputChip(
                                  label: Text(dateAr(_excludeDates[i])),
                                  onDeleted: () => setState(
                                      () => _excludeDates.removeAt(i)),
                                ),
                            ],
                          ),
                        ],
                      ],
                    ],
                ],
              ),
              const SizedBox(height: 20),

              // ── الخطأ لو حصل ───────────────────────────
              if (_error != null) ...[
                Container(
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFEE2E2),
                    border: Border.all(color: const Color(0xFFFCA5A5)),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Text(
                    _error!,
                    style: const TextStyle(
                        color: Color(0xFFB91C1C),
                        fontWeight: FontWeight.w600),
                  ),
                ),
                const SizedBox(height: 12),
              ],

            ],
          ),
        ),
      ),
      ),
    );
  }

  Future<void> _submit() async {
    // Client-side validation before the network round-trip.
    if (_title.text.trim().isEmpty) {
      setState(() {
        _titleError = 'العنوان مطلوب.';
        _error = null;
      });
      return;
    }
    if (_assigneeIds.isEmpty) {
      setState(() => _error = 'اختر مكلَّفًا واحدًا على الأقل.');
      return;
    }
    if (_scheduleMode != 'NONE' && _scheduleStart == null) {
      setState(() => _error = 'تاريخ بدء الجدولة مطلوب.');
      return;
    }
    if (_scheduleMode == 'DAILY' && _scheduleEnd == null) {
      setState(() => _error = 'تاريخ انتهاء التكرار اليومي مطلوب.');
      return;
    }
    if (_scheduleMode == 'DAILY' &&
        _scheduleEnd != null &&
        _scheduleStart != null &&
        _scheduleEnd!.isBefore(_scheduleStart!)) {
      setState(() => _error = 'تاريخ الانتهاء قبل تاريخ البدء.');
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    try {
      final r = await ref.read(myAccountRepoProvider).createTask(
            title: _title.text.trim(),
            assigneeIds: _assigneeIds.toList(),
            description: _description.text.trim(),
            projectId: _projectId,
            milestoneId: _milestoneId,
            priority: _priority,
            deadline:
                _deadline == null ? null : _fmtDateIso(_deadline!),
            notes: _notes.text.trim(),
            parentTaskId: _parentTaskId,
            scheduleMode: _scheduleMode,
            scheduleStartDate: _scheduleStart == null
                ? null
                : _fmtDate(_scheduleStart!),
            scheduleEndDate:
                _scheduleEnd == null ? null : _fmtDate(_scheduleEnd!),
            scheduleTime: _scheduleTime == null
                ? null
                : '${_scheduleTime!.hour.toString().padLeft(2, '0')}:${_scheduleTime!.minute.toString().padLeft(2, '0')}',
            scheduleExcludeWeekdays: _excludeWeekdays.toList(),
            scheduleExcludeDates: _excludeDates.map(_fmtDate).toList(),
          );
      if (!mounted) return;
      _submitted = true;
      _clearDraft();
      bumpSurfaces([Surfaces.tasks, Surfaces.myDay, Surfaces.badges],
          detail: {'task_id': r['task_id']});
      if (r['scheduled'] == true) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(textOr(r['message'], 'تمت جدولة المهمة.'))));
        context.go('/tasks');
        return;
      }
      final id = (r['task_id'] as num?)?.toInt();
      // أ5 — close immediately; attachments upload in the
      // background with a follow-up message (root messenger
      // survives navigation). Failure is reported, never silent.
      final messenger = ScaffoldMessenger.of(context);
      final repo = ref.read(myAccountRepoProvider);
      final files = List.of(_files);
      messenger.showSnackBar(SnackBar(
        content: Text(files.isEmpty
            ? 'تم إنشاء المهمة.'
            : 'تم إنشاء المهمة، وجارٍ رفع ${files.length} مرفق في الخلفية…'),
      ));
      if (id != null) {
        context.go('/tasks/$id');
      } else {
        context.go('/tasks');
      }
      if (id != null && files.isNotEmpty) {
        unawaited(() async {
          var failed = 0;
          for (final f in files) {
            try {
              await repo.uploadTaskAttachment(id,
                  filePath: f.path!, filename: f.name);
            } catch (_) {
              failed++;
            }
          }
          messenger.showSnackBar(SnackBar(
            content: Text(failed == 0
                ? 'اكتمل رفع مرفقات المهمة.'
                : 'تعذّر رفع $failed مرفق للمهمة — افتحها وحاول من جديد.'),
            backgroundColor:
                failed == 0 ? null : Colors.red.shade600,
          ));
          bumpSurfaces([Surfaces.tasks]);
        }());
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = arabicErrorMessage(e);
        _submitting = false;
      });
    }
  }

  static String _fmtDate(DateTime d) =>
      '${d.year}-${d.month.toString().padLeft(2, "0")}-${d.day.toString().padLeft(2, "0")}';
  static String _fmtDateIso(DateTime d) => _fmtDate(d);
}


class _FieldLabel extends StatelessWidget {
  final String text;
  const _FieldLabel({required this.text});
  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Text(
        text,
        style: const TextStyle(
          color: BrandColors.slate700,
          fontWeight: FontWeight.w700,
          fontSize: 13,
        ),
      ),
    );
  }
}


class _PriorityChip extends StatelessWidget {
  final String label;
  final String value;
  final bool active;
  final Color color;
  final VoidCallback onTap;
  const _PriorityChip({
    required this.label,
    required this.value,
    required this.active,
    required this.color,
    required this.onTap,
  });
  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(20),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        decoration: BoxDecoration(
          color: active
              ? color.withValues(alpha: 0.15)
              : Colors.transparent,
          border: Border.all(
              color: active ? color : BrandColors.slate200,
              width: active ? 1.5 : 1),
          borderRadius: BorderRadius.circular(20),
        ),
        child: Text(
          label,
          style: TextStyle(
            color: active ? color : BrandColors.slate500,
            fontSize: 12.5,
            fontWeight: active ? FontWeight.w800 : FontWeight.w600,
          ),
        ),
      ),
    );
  }
}
