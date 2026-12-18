// MARSOUD-MOBILE-FLUTTER — task detail (title / description / assignees /
// status changer / comments). Uses /api/v1/tasks/<id>.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../utils/rich_text.dart';
import '../../widgets/gradient_button.dart';
import '../../widgets/mention_field.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

class TaskDetailScreen extends ConsumerStatefulWidget {
  final int taskId;
  final int? companyId;
  const TaskDetailScreen({
    super.key,
    required this.taskId,
    this.companyId,
  });
  @override
  ConsumerState<TaskDetailScreen> createState() => _TaskDetailScreenState();
}

class _TaskDetailScreenState extends ConsumerState<TaskDetailScreen> {
  late Future<Map<String, dynamic>> _future;
  final _commentCtrl = TextEditingController();
  bool _busy = false;
  // أ2: optimistic status + comments (pending offline visible).
  String? _statusOverride;
  bool _statusPending = false;
  final List<Map<String, dynamic>> _localComments = [];

  @override
  void initState() {
    super.initState();
    _reload();
  }

  void _reload() {
    _future = ref.read(myAccountRepoProvider).taskDetail(
        widget.taskId,
        companyId: widget.companyId,
      );
  }

  @override
  void dispose() {
    _commentCtrl.dispose();
    super.dispose();
  }

  Future<void> _changeStatus(String status) async {
    final previous = _statusOverride;
    if (status == 'DONE') hapticLight();
    setState(() {
      _busy = true;
      _statusOverride = status;
      _statusPending = false;
    });
    try {
      final result = await ref
          .read(myAccountRepoProvider)
          .setTaskStatus(
            widget.taskId,
            status,
            companyId: widget.companyId,
          );
      if (!mounted) return;
      // Merge locally — no full reload (أ2). Queued offline
      // stays marked «في الانتظار» instead of vanishing.
      setState(() => _statusPending = result['queued'] == true);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(result['queued'] == true
            ? 'تم تحديث الحالة — في الانتظار حتى عودة الاتصال'
            : 'تم تحديث الحالة.'),
      ));
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _statusOverride = previous);
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _postComment() async {
    final text = _commentCtrl.text.trim();
    if (text.isEmpty) return;
    final local = <String, dynamic>{
      'id': -DateTime.now().microsecondsSinceEpoch,
      'body': text,
      'content': text,
      'created_at': DateTime.now().toUtc().toIso8601String(),
      'author': {'name': 'أنت'},
      '_pending': true,
    };
    setState(() {
      _busy = true;
      _localComments.add(local);
    });
    _commentCtrl.clear();
    try {
      final result = await ref
          .read(myAccountRepoProvider)
          .addTaskComment(
            widget.taskId,
            text,
            companyId: widget.companyId,
          );
      if (!mounted) return;
      setState(() {
        local['_pending'] = result['queued'] == true;
        local['_queued'] = result['queued'] == true;
      });
      if (result['queued'] == true) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text(
              'التعليق في الانتظار حتى عودة الاتصال.'),
        ));
      }
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _localComments.remove(local));
      _commentCtrl.text = text;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _saveTemplate(String title) async {
    final name = TextEditingController(text: title);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: const Text('حفظ كقالب مهمة'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              'سيُحفظ العنوان والوصف والأولوية والمشروع والمرحلة '
              'والمكلَّفون كقالب لاستخدامه عند إنشاء مهام جديدة.',
              style: TextStyle(height: 1.65),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: name,
              maxLength: 120,
              decoration:
                  const InputDecoration(labelText: 'اسم القالب'),
            ),
          ],
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('إلغاء')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('حفظ القالب')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() => _busy = true);
    try {
      await ref.read(myAccountRepoProvider).saveTaskTemplate(
            widget.taskId,
            name: name.text.trim(),
            companyId: widget.companyId,
          );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تم حفظ القالب. هتلاقيه عند إنشاء مهمة جديدة.')));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(arabicErrorMessage(e)),
          backgroundColor: Colors.red.shade600));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<Map<String, dynamic>>(
      future: _future,
      builder: (context, snap) {
        if (!snap.hasData && !snap.hasError) {
          return const Center(child: CircularProgressIndicator());
        }
        if (snap.hasError) {
          return Padding(
            padding: const EdgeInsets.all(16),
            child: ErrorCard(
              error: snap.error,
              onRetry: () => setState(_reload),
            ),
          );
        }
        final t = snap.data!['task'] as Map<String, dynamic>;
        final status = _statusOverride ?? t['status']?.toString() ?? 'TODO';
        // MARSOUD-MOBILE-STRIP-HTML-01 (2026-09-20) — the web's
        // rich-text editor writes descriptions as HTML (`<p>`,
        // `<strong>`, `<code>`, `<span class="ql-ui">`...).  A plain
        // Text widget rendered that as literal tags — Abdelhamid saw
        // his own ticket description as a wall of markup on his
        // iPhone.  Strip to readable plain text; formatting loss is
        // acceptable here since the mobile display is a single
        // paragraph anyway.
        final desc = stripHtml(t['description']?.toString());
        final assignees = (t['assignees'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        final serverComments = (t['comments'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const <Map<String, dynamic>>[];
        final comments = [
          ...serverComments,
          for (final c in _localComments)
            if (!serverComments.any((x) =>
                '${x['body'] ?? x['content']}' ==
                '${c['body']}'))
              c,
        ];
        final project = t['project'];
        final _dl = t['deadline']?.toString();
    final deadline = _dl == null ? null : relativeDateAr(_dl);
        // أ8: pull-to-refresh on task detail.
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async {
            setState(_reload);
            await _future;
          },
          child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
          children: [
            SectionCard(
              icon: Icons.check_circle_outline,
              title: t['title']?.toString() ?? '—',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (project is Map)
                    Row(
                      children: [
                        const Icon(Icons.folder_outlined,
                            size: 14, color: BrandColors.slate500),
                        const SizedBox(width: 4),
                        Text(
                          project['name']?.toString() ?? '',
                          style: const TextStyle(
                            color: BrandColors.slate700,
                            fontWeight: FontWeight.w700,
                            fontSize: 12,
                          ),
                        ),
                      ],
                    ),
                  if (deadline != null) ...[
                    const SizedBox(height: 4),
                    Row(
                      children: [
                        Icon(
                            t['is_overdue'] == true
                                ? Icons.warning_amber
                                : Icons.event,
                            size: 14,
                            color: t['is_overdue'] == true
                                ? BrandColors.red700
                                : BrandColors.slate500),
                        const SizedBox(width: 4),
                        Text(deadline,
                            style: TextStyle(
                              color: t['is_overdue'] == true
                                  ? BrandColors.red700
                                  : BrandColors.slate500,
                              fontSize: 12,
                              fontFamily: 'Rubik',
                              fontWeight: FontWeight.w700,
                            )),
                      ],
                    ),
                  ],
                  if (desc.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    const Divider(color: BrandColors.slate100),
                    const SizedBox(height: 10),
                    Text(desc,
                        style: const TextStyle(
                          color: BrandColors.slate700,
                          fontSize: 13,
                          height: 1.7,
                        )),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 12),
            OutlinedButton.icon(
              onPressed: _busy
                  ? null
                  : () => _saveTemplate(
                      textOr(t['title'], 'قالب مهمة')),
              icon: const Icon(Icons.bookmark_add_outlined),
              label: const Text('حفظ هذه المهمة كقالب'),
            ),
            const SizedBox(height: 12),
            SectionCard(
              icon: Icons.flag_outlined,
              title: 'الحالة',
              child: Column(
                children: [
                  if (_statusPending)
                    const Padding(
                      padding: EdgeInsets.only(bottom: 8),
                      child: Text(
                          'الحالة الجديدة في الانتظار حتى عودة الاتصال',
                          style: TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 12,
                              fontWeight: FontWeight.w700)),
                    ),
                  for (final s in const [
                    'TODO',
                    'IN_PROGRESS',
                    'REVIEW',
                    'BLOCKED',
                    'DONE'
                  ])
                    _StatusOption(
                      status: s,
                      active: s == status,
                      disabled: _busy,
                      onTap: () => _changeStatus(s),
                    ),
                ],
              ),
            ),
            if (assignees.isNotEmpty) ...[
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.people_outline,
                title: 'المكلَّفون',
                child: Wrap(
                  spacing: 6, runSpacing: 6,
                  children: [
                    for (final a in assignees)
                      _AssigneeChip(name: (a['name'] ?? '—').toString()),
                  ],
                ),
              ),
            ],
            const SizedBox(height: 12),
            SectionCard(
              icon: Icons.chat_bubble_outline,
              title: 'التعليقات',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (comments.isEmpty)
                    const EmptyState(
                      icon: Icons.chat_bubble_outline,
                      message: 'لا توجد تعليقات بعد.',
                    )
                  else
                    for (final c in comments) _CommentRow(c: c),
                  const SizedBox(height: 8),
                  MentionField(controller: _commentCtrl, maxLines: 5),
                  const SizedBox(height: 10),
                  GradientButton(
                    label: 'أرسل التعليق',
                    icon: Icons.send,
                    loading: _busy,
                    onPressed: _busy ? null : _postComment,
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

class _StatusOption extends StatelessWidget {
  final String status;
  final bool active;
  final bool disabled;
  final VoidCallback onTap;
  const _StatusOption({
    required this.status,
    required this.active,
    required this.disabled,
    required this.onTap,
  });
  @override
  Widget build(BuildContext context) {
    final (bg, fg, label) = switch (status) {
      'TODO' => (BrandColors.slate100, BrandColors.slate700, 'جديد'),
      'IN_PROGRESS' =>
        (BrandColors.blue100, BrandColors.blue700, 'قيد التنفيذ'),
      'REVIEW' => (BrandColors.amber50, BrandColors.amber700, 'مراجعة'),
      'BLOCKED' => (BrandColors.red50, BrandColors.red700, 'متوقفة'),
      'DONE' =>
        (BrandColors.emerald100, BrandColors.emerald700, 'منجزة'),
      _ => (BrandColors.slate100, BrandColors.slate700, 'حالة أخرى'),
    };
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Material(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: disabled ? null : onTap,
          child: Container(
            padding:
                const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            decoration: BoxDecoration(
              color: active ? bg : Colors.white,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(
                color: active ? fg.withValues(alpha: 0.4) : BrandColors.slate200,
                width: active ? 1.5 : 1,
              ),
            ),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    label,
                    style: TextStyle(
                      color: fg,
                      fontWeight:
                          active ? FontWeight.w800 : FontWeight.w600,
                      fontSize: 13,
                    ),
                  ),
                ),
                if (active)
                  Icon(Icons.check_circle, color: fg, size: 18),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _AssigneeChip extends StatelessWidget {
  final String name;
  const _AssigneeChip({required this.name});
  @override
  Widget build(BuildContext context) {
    final initial = name.isNotEmpty ? name.characters.first : '?';
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: BrandColors.emerald50,
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: BrandColors.emerald100),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          CircleAvatar(
            radius: 10,
            backgroundColor: BrandColors.emerald700,
            child: Text(initial,
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 10,
                  fontWeight: FontWeight.w800,
                )),
          ),
          const SizedBox(width: 6),
          Text(name,
              style: const TextStyle(
                color: BrandColors.emerald700,
                fontSize: 11,
                fontWeight: FontWeight.w700,
              )),
        ],
      ),
    );
  }
}

class _CommentRow extends StatelessWidget {
  final Map<String, dynamic> c;
  const _CommentRow({required this.c});
  @override
  Widget build(BuildContext context) {
    final userName = (c['user'] is Map)
        ? (c['user']['name'] ?? '—').toString()
        : (c['author'] is Map)
            ? (c['author']['name'] ?? '—').toString()
            : '—';
    final content = stripMentionTokens(c['content']?.toString() ?? '');
    final at = relativeDateTimeAr(c['created_at']);
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text(userName,
                  style: const TextStyle(
                    color: BrandColors.navy900,
                    fontWeight: FontWeight.w800,
                    fontSize: 12,
                  )),
              const Spacer(),
              Text(
                  c['_queued'] == true
                      ? 'في الانتظار'
                      : c['_pending'] == true
                          ? 'جارٍ الإرسال…'
                          : at,
                  style: const TextStyle(
                    color: BrandColors.slate400,
                    fontSize: 10,
                    fontFamily: 'Rubik',
                  )),
            ],
          ),
          const SizedBox(height: 4),
          Text(content,
              style: const TextStyle(
                color: BrandColors.slate700,
                fontSize: 13,
                height: 1.6,
              )),
        ],
      ),
    );
  }
}
