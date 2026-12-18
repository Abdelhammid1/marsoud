// MARSOUD-MOBILE-UX18-01 (Abdelhamid 2026-12-18, item 2) —
// one global search from the top bar: tasks / leads /
// customers / projects / invoices in grouped results, each
// row opens its real place. The server applies the same
// company scope + visibility + plan/permission gate as each
// list, so nothing unopenable can appear. Recent opened
// items are kept on-device only.
import 'dart:convert';

import 'package:dio/dio.dart' show CancelToken;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/my_account_repository.dart';
import '../../utils/format.dart';
import '../../widgets/ux_helpers.dart';

const _recentKey = 'marsoud.search.recent.v1';

const _typeIcons = <String, IconData>{
  'task': Icons.check_circle_outline,
  'lead': Icons.track_changes_outlined,
  'customer': Icons.person_outline,
  'project': Icons.folder_outlined,
  'invoice': Icons.receipt_long_outlined,
};

class SearchScreen extends ConsumerStatefulWidget {
  const SearchScreen({super.key});
  @override
  ConsumerState<SearchScreen> createState() => _SearchScreenState();
}

class _SearchScreenState extends ConsumerState<SearchScreen> {
  String _q = '';
  bool _loading = false;
  String? _error;
  List<Map<String, dynamic>> _groups = const [];
  List<Map<String, dynamic>> _recent = const [];
  int _seq = 0;
  CancelToken? _cancel;

  @override
  void initState() {
    super.initState();
    _loadRecent();
  }

  Future<void> _loadRecent() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_recentKey);
      if (raw == null) return;
      final rows = (json.decode(raw) as List)
          .cast<Map<String, dynamic>>();
      if (mounted) setState(() => _recent = rows);
    } catch (_) {
      // Recent is a convenience; never block search on it.
    }
  }

  Future<void> _remember(Map<String, dynamic> item) async {
    final route = '${item['route'] ?? ''}';
    if (route.isEmpty) return;
    final next = [
      {
        'route': route,
        'title': item['title'],
        'type': item['type'],
        'type_label_ar': item['type_label_ar'],
        'subtitle': item['subtitle'],
      },
      for (final r in _recent)
        if (r['route'] != route) r,
    ].take(8).toList();
    if (mounted) setState(() => _recent = next);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_recentKey, json.encode(next));
    } catch (_) {}
  }

  Future<void> _search(String q) async {
    setState(() => _q = q);
    if (q.trim().length < 2) {
      setState(() {
        _groups = const [];
        _error = null;
        _loading = false;
      });
      return;
    }
    // ب3: cancel the previous in-flight search outright.
    _cancel?.cancel('superseded');
    _cancel = CancelToken();
    final seq = ++_seq;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final r =
          await ref.read(myAccountRepoProvider).globalSearch(q.trim(),
              cancelToken: _cancel);
      if (!mounted || seq != _seq) return;
      setState(() {
        _groups = (r['groups'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        _loading = false;
      });
    } catch (e) {
      if (!mounted || seq != _seq) return;
      setState(() {
        _loading = false;
        _error = arabicErrorMessage(e);
      });
    }
  }

  Widget _row(Map<String, dynamic> item) {
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: ListTile(
        leading: Icon(
          _typeIcons['${item['type']}'] ?? Icons.search,
          color: BrandColors.emerald700,
        ),
        title: Text(textOr(item['title'], 'عنصر'),
            style: const TextStyle(
                fontWeight: FontWeight.w700,
                color: BrandColors.navy900)),
        subtitle: hasText(item['subtitle'])
            ? Text(textOr(item['subtitle'], ''))
            : null,
        trailing: Text(textOr(item['type_label_ar'], ''),
            style: const TextStyle(
                color: BrandColors.slate500, fontSize: 11.5)),
        onTap: () async {
          await _remember(item);
          if (mounted) context.push('${item['route']}');
        },
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final searching = _q.trim().length >= 2;
    // أ8: pull-to-refresh re-runs the current search.
    return RefreshIndicator(
      color: BrandColors.emerald600,
      onRefresh: () async {
        if (searching) await _search(_q);
      },
      child: ListView(
      key: const PageStorageKey('global-search'),
      padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
      children: [
        const Text('بحث',
            style: TextStyle(
                fontSize: 18,
                fontWeight: FontWeight.w800,
                color: BrandColors.navy900)),
        const SizedBox(height: 4),
        const Text(
          'ابحث مرة واحدة في المهام والعملاء المحتملين والعملاء والمشاريع والفواتير.',
          style:
              TextStyle(color: BrandColors.slate500, fontSize: 12.5),
        ),
        const SizedBox(height: 12),
        InstantSearchField(
          hint: 'اكتب اسمًا أو رقم فاتورة أو هاتفًا…',
          onSearch: _search,
        ),
        RefreshingBar(visible: _loading),
        const SizedBox(height: 12),
        if (_error != null)
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(_error!,
                      style: const TextStyle(
                          color: BrandColors.red700)),
                  const SizedBox(height: 8),
                  OutlinedButton(
                    onPressed: () => _search(_q),
                    child: const Text('حاول مرة أخرى'),
                  ),
                ],
              ),
            ),
          )
        else if (!searching) ...[
          if (_recent.isNotEmpty) ...[
            const Text('آخر ما فتحته',
                style: TextStyle(
                    fontWeight: FontWeight.w800,
                    color: BrandColors.navy900)),
            const SizedBox(height: 8),
            for (final r in _recent) _row(r),
          ] else
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 32),
              child: Text(
                'ابدأ بكتابة حرفين على الأقل.',
                textAlign: TextAlign.center,
                style: TextStyle(color: BrandColors.slate500),
              ),
            ),
        ] else if (!_loading && _groups.isEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 32),
            child: Text(
              'ما لقيناش نتائج عن «$_q». جرّب كلمة تانية.',
              textAlign: TextAlign.center,
              style: const TextStyle(color: BrandColors.slate500),
            ),
          )
        else
          for (final g in _groups) ...[
            Padding(
              padding: const EdgeInsets.only(top: 6, bottom: 8),
              child: Text(
                '${textOr(g['label_ar'], 'نتائج')} · ${g['total'] ?? 0}',
                style: const TextStyle(
                    fontWeight: FontWeight.w800,
                    color: BrandColors.navy900),
              ),
            ),
            for (final item in (g['items'] as List? ?? const [])
                .cast<Map<String, dynamic>>())
              _row(item),
          ],
      ],
      ),
    );
  }
}
