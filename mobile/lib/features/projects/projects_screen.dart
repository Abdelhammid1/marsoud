// MARSOUD-MOBILE-FLUTTER — المشاريع (mirrors projects/index.html).
import 'package:flutter/material.dart';
import '../../data/realtime.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';
import '../../widgets/ux_helpers.dart';

// MARSOUD-MOBILE-UX18-01 (items 1+2+4) — instant search,
// previous data stays during refresh, load-more paging.
final _projectsProvider = FutureProvider.autoDispose
    .family<Map<String, dynamic>, String>(
        (ref, q) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.projects);
  return ref.watch(myAccountRepoProvider).projects(q: q);
});

class ProjectsScreen extends ConsumerStatefulWidget {
  const ProjectsScreen({super.key});
  @override
  ConsumerState<ProjectsScreen> createState() => _ProjectsState();
}

class _ProjectsState extends ConsumerState<ProjectsScreen> {
  String _q = '';
  Map<String, dynamic>? _lastData;
  final List<Map<String, dynamic>> _extra = [];
  bool _loadingMore = false;

  Future<void> _loadMore(int shown) async {
    if (_loadingMore) return;
    setState(() => _loadingMore = true);
    try {
      final r = await ref
          .read(myAccountRepoProvider)
          .projects(q: _q, offset: shown);
      final rows = (r['projects'] as List?)
              ?.cast<Map<String, dynamic>>() ??
          const [];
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
    final async = ref.watch(_projectsProvider(_q));
    if (async.hasValue) _lastData = async.value;
    final data = async.valueOrNull ?? _lastData;
    if (data == null) {
      if (async.hasError) {
        return Padding(
          padding: const EdgeInsets.all(16),
          child: ErrorCard(
            error: async.error,
            onRetry: () =>
                ref.invalidate(_projectsProvider(_q)),
          ),
        );
      }
      return const SkeletonList();
    }
    {
        final baseProjects = (data['projects'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const <Map<String, dynamic>>[];
        final projects = [...baseProjects, ..._extra];
        final total =
            (data['total'] as num?)?.toInt() ?? projects.length;
        return RefreshIndicator(
          color: BrandColors.emerald600,
          onRefresh: () async {
            setState(() => _extra.clear());
            ref.invalidate(_projectsProvider(_q));
          },
          child: ListView(
            key: const PageStorageKey('projects-list'),
            padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
            children: [
              RefreshingBar(visible: async.isLoading),
              InstantSearchField(
                hint: 'ابحث في المشاريع…',
                onSearch: (v) => setState(() {
                  _q = v;
                  _extra.clear();
                }),
              ),
              const SizedBox(height: 12),
              SectionCard(
                icon: Icons.folder_outlined,
                title: 'المشاريع',
                subtitle:
                    'كل مشاريع الشركة النشطة. اضغط أي واحد لتشوف مهامه.',
                child: projects.isEmpty
                    ? EmptyState(
                        icon: Icons.folder_open,
                        message: _q.isNotEmpty
                            ? 'لا نتائج لبحثك «$_q» في المشاريع.'
                            : 'لا يوجد مشاريع بعد. المشاريع '
                                'تُنشأ من العقود أو من الويب، '
                                'ومهامها تظهر هنا.',
                        actionLabel: _q.isNotEmpty
                            ? 'مسح البحث'
                            : 'عقود الشركة',
                        actionIcon: _q.isNotEmpty
                            ? Icons.close
                            : Icons.description_outlined,
                        onAction: () {
                          if (_q.isNotEmpty) {
                            setState(() {
                              _q = '';
                              _extra.clear();
                            });
                          } else {
                            context.go('/contracts');
                          }
                        },
                      )
                    : Column(
                        children: [
                          for (final p in projects)
                            _ProjectRow(p: p),
                        ],
                      ),
              ),
              LoadMoreFooter(
                shown: projects.length,
                total: total,
                loading: _loadingMore,
                onLoadMore: () => _loadMore(projects.length),
              ),
            ],
          ),
        );
    }
  }
}

class _ProjectRow extends StatelessWidget {
  final Map<String, dynamic> p;
  const _ProjectRow({required this.p});
  @override
  Widget build(BuildContext context) {
    final name = p['name']?.toString() ?? '—';
    final status = p['status']?.toString() ?? 'ACTIVE';
    final progress = (p['progress_pct'] as num?)?.toDouble() ?? 0;
    final counts = (p['task_counts'] as Map?) ?? const {};
    final done = (counts['done'] as num?)?.toInt() ?? 0;
    final todo = (counts['todo'] as num?)?.toInt() ?? 0;
    final progresss = (counts['in_progress'] as num?)?.toInt() ?? 0;
    final total = done + todo + progresss;
    final endDate = relativeDateAr(p['end_date']);
    return Material(
      color: Colors.transparent,
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: () => context.push('/projects/${p['id']}'),
        child: Container(
          margin: const EdgeInsets.only(bottom: 10),
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: BrandColors.slate200),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(name,
                        style: const TextStyle(
                          color: BrandColors.navy900,
                          fontWeight: FontWeight.w800,
                          fontSize: 14,
                        )),
                  ),
                  _statusBadge(status),
                ],
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Text('${progress.toStringAsFixed(0)}%',
                      style: const TextStyle(
                        color: BrandColors.emerald700,
                        fontWeight: FontWeight.w800,
                        fontFamily: 'Rubik',
                        fontSize: 13,
                      )),
                  const SizedBox(width: 10),
                  Expanded(
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(999),
                      child: LinearProgressIndicator(
                        value: progress / 100,
                        minHeight: 6,
                        backgroundColor: BrandColors.slate100,
                        valueColor: const AlwaysStoppedAnimation(
                            BrandColors.emerald500),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Icon(Icons.task, size: 12, color: BrandColors.slate500),
                  const SizedBox(width: 4),
                  Text('$done / $total مهمة منجزة',
                      style: const TextStyle(
                        color: BrandColors.slate500,
                        fontSize: 11,
                      )),
                  const Spacer(),
                  if (endDate.isNotEmpty) ...[
                    const Icon(Icons.calendar_month,
                        size: 12, color: BrandColors.slate500),
                    const SizedBox(width: 4),
                    Text(endDate,
                        style: const TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 11,
                          fontFamily: 'Rubik',
                        )),
                  ],
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  static Widget _statusBadge(String s) {
    switch (s) {
      case 'PLANNING':
        return StatusBadge.draft('تخطيط');
      case 'IN_PROGRESS':
        return StatusBadge.pending('قيد التنفيذ');
      case 'REVIEW':
        return StatusBadge.partial('مراجعة');
      case 'DELIVERED':
        return StatusBadge.approved('مُسلَّم');
      case 'CLIENT_FEEDBACK':
        return StatusBadge.partial('تعليق العميل');
      case 'CLOSED':
        return StatusBadge.approved('مُغلق');
      default:
        return StatusBadge.draft(enumLabelAr(s));
    }
  }
}
