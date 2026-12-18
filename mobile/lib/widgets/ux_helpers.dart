// MARSOUD-MOBILE-UX18-01 (Abdelhamid 2026-12-18, items 1+2+4) —
// shared UX primitives so every list behaves the same:
//  - InstantSearchField: debounced live search + clear (×)
//    button, never Enter-only.
//  - RefreshingBar: thin top indicator while stale data stays
//    on screen (refresh never blanks the screen).
//  - SkeletonList: first-load placeholder instead of a spinner.
//  - LoadMoreFooter: «عرض X من Y» + load-more, so no list
//    stops silently at 50.
import 'dart:async';

import 'package:flutter/material.dart';

import '../app/theme.dart';

class InstantSearchField extends StatefulWidget {
  final String hint;
  final String initial;
  final ValueChanged<String> onSearch;
  const InstantSearchField({
    super.key,
    required this.hint,
    required this.onSearch,
    this.initial = '',
  });

  @override
  State<InstantSearchField> createState() => _InstantSearchFieldState();
}

class _InstantSearchFieldState extends State<InstantSearchField> {
  late final TextEditingController _ctl =
      TextEditingController(text: widget.initial);
  Timer? _debounce;

  @override
  void dispose() {
    _debounce?.cancel();
    _ctl.dispose();
    super.dispose();
  }

  void _changed(String v) {
    setState(() {}); // show/hide the clear button
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 350), () {
      if (mounted) widget.onSearch(v.trim());
    });
  }

  @override
  Widget build(BuildContext context) {
    return TextField(
      controller: _ctl,
      onChanged: _changed,
      textInputAction: TextInputAction.search,
      onSubmitted: (v) {
        _debounce?.cancel();
        widget.onSearch(v.trim());
      },
      decoration: InputDecoration(
        hintText: widget.hint,
        prefixIcon: const Icon(Icons.search, size: 20),
        suffixIcon: _ctl.text.isEmpty
            ? null
            : IconButton(
                icon: const Icon(Icons.close, size: 18),
                tooltip: 'مسح البحث',
                onPressed: () {
                  _ctl.clear();
                  _debounce?.cancel();
                  setState(() {});
                  widget.onSearch('');
                },
              ),
        filled: true,
        fillColor: Colors.white,
        isDense: true,
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: BrandColors.slate200),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: BrandColors.slate200),
        ),
      ),
    );
  }
}

/// Thin progress line shown while a background refresh runs and
/// the previous data stays visible (item 1).
class RefreshingBar extends StatelessWidget {
  final bool visible;
  const RefreshingBar({super.key, required this.visible});

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 3,
      child: visible
          ? const LinearProgressIndicator(
              minHeight: 3,
              color: BrandColors.emerald600,
              backgroundColor: BrandColors.emerald50,
            )
          : const SizedBox.shrink(),
    );
  }
}

/// First-load skeleton cards (item 1) — only when there is no
/// data at all yet; refreshes keep the real content.
class SkeletonList extends StatelessWidget {
  final int rows;
  const SkeletonList({super.key, this.rows = 6});

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
      physics: const NeverScrollableScrollPhysics(),
      children: [
        for (var i = 0; i < rows; i++)
          Container(
            margin: const EdgeInsets.only(bottom: 10),
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: BrandColors.slate200),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _bar(0.65),
                const SizedBox(height: 8),
                _bar(0.4),
              ],
            ),
          ),
      ],
    );
  }

  Widget _bar(double frac) => FractionallySizedBox(
        widthFactor: frac,
        child: Container(
          height: 12,
          decoration: BoxDecoration(
            color: BrandColors.slate100,
            borderRadius: BorderRadius.circular(6),
          ),
        ),
      );
}

/// «عرض X من Y» + «تحميل المزيد» (item 4). Renders nothing but
/// the honest count when everything is already loaded.
class LoadMoreFooter extends StatelessWidget {
  final int shown;
  final int total;
  final bool loading;
  final VoidCallback? onLoadMore;
  const LoadMoreFooter({
    super.key,
    required this.shown,
    required this.total,
    this.loading = false,
    this.onLoadMore,
  });

  @override
  Widget build(BuildContext context) {
    if (total <= 0) return const SizedBox.shrink();
    final hasMore = shown < total;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 14),
      child: Column(
        children: [
          Text(
            'عرض $shown من $total',
            style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 12,
                fontWeight: FontWeight.w600),
          ),
          if (hasMore) ...[
            const SizedBox(height: 8),
            OutlinedButton.icon(
              onPressed: loading ? null : onLoadMore,
              icon: loading
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.expand_more, size: 18),
              label: const Text('تحميل المزيد'),
            ),
          ],
        ],
      ),
    );
  }
}
