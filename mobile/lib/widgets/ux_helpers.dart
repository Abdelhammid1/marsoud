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
import 'package:flutter/services.dart' show HapticFeedback;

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
    // MARSOUD-MOBILE-REALTIME-SCREENS-01 (Abdelhamid 2026-12-18)
    // — ROOT CAUSE of «الفواتير/العملاء لا تفتح ولا تستجيب»: this
    // skeleton was a ListView nested inside each screen's own
    // ListView, which throws «Vertical viewport was given
    // unbounded height» and breaks layout for as long as the
    // first load runs. Invoices/customers are the slowest list
    // endpoints (overdue sweep + counts / balance rollup), so
    // the broken skeleton stayed longest there and the screen
    // looked frozen. A Column works nested and standalone.
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 16, 12, 32),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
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
      ),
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

/// MARSOUD-MOBILE-UX18-01 (item 7) — «خيارات إضافية» folded
/// section: the essentials stay visible, everything else lives
/// behind one clear tap. Children keep their state while folded
/// (ExpansionTile keeps them mounted once opened; form
/// controllers live in the parent either way).
class MoreOptionsTile extends StatelessWidget {
  final String title;
  final String? subtitle;
  final IconData icon;
  final bool initiallyExpanded;
  final List<Widget> children;
  const MoreOptionsTile({
    super.key,
    this.title = 'خيارات إضافية',
    this.subtitle,
    this.icon = Icons.tune_outlined,
    this.initiallyExpanded = false,
    required this.children,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: ExpansionTile(
        initiallyExpanded: initiallyExpanded,
        shape: const Border(),
        collapsedShape: const Border(),
        leading: Icon(icon, color: BrandColors.emerald600, size: 20),
        title: Text(title,
            style: const TextStyle(
                color: BrandColors.navy900,
                fontWeight: FontWeight.w800,
                fontSize: 13.5)),
        subtitle: subtitle == null
            ? null
            : Text(subtitle!,
                style: const TextStyle(
                    color: BrandColors.slate500, fontSize: 11.5)),
        childrenPadding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
        expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
        children: children,
      ),
    );
  }
}

/// MARSOUD-MOBILE-UX18-01 (item 7) — save bar pinned to the
/// bottom of a create screen (Scaffold.bottomNavigationBar), so
/// the primary action is always one tap away instead of at the
/// end of a long scroll. [trailing] carries a live total for
/// invoices. Sits above the keyboard / safe area.
class StickySaveBar extends StatelessWidget {
  final String label;
  final IconData icon;
  final bool saving;
  final VoidCallback? onPressed;
  final Widget? trailing;
  final String? secondaryLabel;
  final VoidCallback? onSecondary;
  const StickySaveBar({
    super.key,
    required this.label,
    this.icon = Icons.check,
    this.saving = false,
    required this.onPressed,
    this.trailing,
    this.secondaryLabel,
    this.onSecondary,
  });

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      top: false,
      child: Container(
        padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
        decoration: const BoxDecoration(
          color: Colors.white,
          border: Border(top: BorderSide(color: BrandColors.slate200)),
        ),
        child: Row(
          children: [
            if (trailing != null) ...[
              Expanded(child: trailing!),
              const SizedBox(width: 10),
            ],
            if (secondaryLabel != null) ...[
              Expanded(
                child: OutlinedButton(
                  onPressed: saving ? null : onSecondary,
                  child: Text(secondaryLabel!),
                ),
              ),
              const SizedBox(width: 10),
            ],
            Expanded(
              flex: trailing == null && secondaryLabel == null ? 1 : 2,
              child: FilledButton.icon(
                onPressed: saving ? null : onPressed,
                icon: saving
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(
                            strokeWidth: 2, color: Colors.white))
                    : Icon(icon, size: 18),
                label: Text(saving ? 'جاري الحفظ…' : label,
                    style: const TextStyle(fontWeight: FontWeight.w800)),
                style: FilledButton.styleFrom(
                  minimumSize: const Size.fromHeight(48),
                  backgroundColor: BrandColors.emerald600,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// MARSOUD-MOBILE-UX18-01 (item 15, 2026-12-18) — «حاول مرة
/// أخرى» button for every error state; pull-to-refresh alone
/// is not discoverable enough.
class RetryButton extends StatelessWidget {
  final VoidCallback onRetry;
  const RetryButton({super.key, required this.onRetry});
  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: OutlinedButton.icon(
        onPressed: onRetry,
        icon: const Icon(Icons.refresh, size: 18),
        label: const Text('حاول مرة أخرى',
            style: TextStyle(fontWeight: FontWeight.w800)),
        style: OutlinedButton.styleFrom(minimumSize: const Size.fromHeight(44)),
      ),
    );
  }
}

// ─── MARSOUD-MOBILE-REALTIME-01 (أ7/أ8/ب2/ج2) ──────────────────

/// Light tap for complete/approve/attend; medium before a
/// destructive swipe. Never a substitute for the confirm guard
/// on external/financial actions.
void hapticLight() => HapticFeedback.lightImpact();
void hapticMedium() => HapticFeedback.mediumImpact();

/// Undo snackbar (أ7): 5 seconds, one clear «تراجع» action.
/// Used only for reversible optimistic actions (complete,
/// archive, mark-all-read) — never approvals or money.
void showUndoSnackBar(
  BuildContext context, {
  required String message,
  required VoidCallback onUndo,
}) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(
      content: Text(message),
      backgroundColor: BrandColors.emerald600,
      duration: const Duration(seconds: 5),
      action: SnackBarAction(
        label: 'تراجع',
        textColor: Colors.white,
        onPressed: onUndo,
      ),
    ));
}

/// «جديد» chip (ج2): remote changes arrived while the user is
/// scrolling/typing — offer the refresh, never yank the list.
class NewDataChip extends StatelessWidget {
  final VoidCallback onTap;
  const NewDataChip({super.key, required this.onTap});
  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Center(
        child: FilledButton.icon(
          onPressed: onTap,
          icon: const Icon(Icons.arrow_upward, size: 16),
          label: const Text('فيه جديد — حدّث',
              style: TextStyle(fontWeight: FontWeight.w800)),
          style: FilledButton.styleFrom(
            backgroundColor: BrandColors.emerald600,
            foregroundColor: Colors.white,
            visualDensity: VisualDensity.compact,
          ),
        ),
      ),
    );
  }
}

/// «آخر تحديث» stamp for SWR/cached paints (ب2). [savedAt] is
/// the cache fetch time; renders nothing without one.
class LastUpdatedStamp extends StatelessWidget {
  final DateTime? savedAt;
  final bool cached;
  const LastUpdatedStamp(
      {super.key, required this.savedAt, this.cached = false});
  @override
  Widget build(BuildContext context) {
    final at = savedAt;
    if (at == null) return const SizedBox.shrink();
    final hh = at.hour % 12 == 0 ? 12 : at.hour % 12;
    final mm = at.minute.toString().padLeft(2, '0');
    final suffix = at.hour < 12 ? 'ص' : 'م';
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(cached ? Icons.cloud_off_outlined : Icons.schedule,
              size: 13, color: BrandColors.slate400),
          const SizedBox(width: 4),
          Flexible(
            child: Text(
              cached
                  ? 'بيانات محفوظة — آخر تحديث $hh:$mm $suffix'
                  : 'آخر تحديث $hh:$mm $suffix',
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                  color: BrandColors.slate400,
                  fontSize: 11,
                  fontWeight: FontWeight.w600),
            ),
          ),
        ],
      ),
    );
  }
}

/// Extract the SWR stamp from a getCached/peekCache payload.
(DateTime?, bool) cacheStampOf(Map<String, dynamic>? data) {
  final meta = data?['_offline'];
  if (meta is! Map) return (null, false);
  final saved = DateTime.tryParse('${meta['saved_at'] ?? ''}');
  return (saved?.toLocal(), meta['cached'] == true);
}
