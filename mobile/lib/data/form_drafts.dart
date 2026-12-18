// MARSOUD-MOBILE-REALTIME-SCREENS-01 (Abdelhamid 2026-12-18,
// plan ب6) — automatic input drafts so leaving a form never
// silently loses what was typed.
//
// A draft is keyed by user + company + entity (e.g.
// `invoice_new`, `task_new`, `customer_new`, `daily_notes_12`),
// expires after 7 days, and is cleared on successful submit.
// Screens show a «استئناف مسودة» bar when a draft exists and ask
// before leaving a dirty form. Stored in SharedPreferences
// (already a dependency; drafts are the user's own typed text,
// never credentials — login fields are never drafted).
import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../app/theme.dart';

class FormDrafts {
  static const _prefix = 'marsoud_draft_';
  static const expiry = Duration(days: 7);

  static String _key(int? userId, int? companyId, String entity) =>
      '$_prefix${userId ?? 0}_${companyId ?? 0}_$entity';

  /// Save (debounced by callers). Empty drafts are removed.
  static Future<void> save({
    required int? userId,
    required int? companyId,
    required String entity,
    required Map<String, dynamic> fields,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final key = _key(userId, companyId, entity);
    final meaningful = fields.values.any(
        (v) => v != null && '$v'.trim().isNotEmpty && v != false);
    if (!meaningful) {
      await prefs.remove(key);
      return;
    }
    await prefs.setString(
      key,
      jsonEncode({
        'saved_at': DateTime.now().toIso8601String(),
        'fields': fields,
      }),
    );
  }

  /// Load a draft, or null when absent/expired/corrupt.
  static Future<Map<String, dynamic>?> load({
    required int? userId,
    required int? companyId,
    required String entity,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final key = _key(userId, companyId, entity);
    final raw = prefs.getString(key);
    if (raw == null) return null;
    try {
      final decoded = jsonDecode(raw) as Map<String, dynamic>;
      final savedAt = DateTime.tryParse('${decoded['saved_at']}');
      if (savedAt == null ||
          DateTime.now().difference(savedAt) > expiry) {
        await prefs.remove(key);
        return null;
      }
      final fields = decoded['fields'];
      return fields is Map
          ? fields.cast<String, dynamic>()
          : null;
    } catch (_) {
      await prefs.remove(key);
      return null;
    }
  }

  static Future<void> clear({
    required int? userId,
    required int? companyId,
    required String entity,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_key(userId, companyId, entity));
  }
}

/// Small debounce helper for draft autosave on every keystroke.
class DraftAutosaver {
  Timer? _timer;
  void schedule(Future<void> Function() save) {
    _timer?.cancel();
    _timer = Timer(const Duration(milliseconds: 600), () {
      unawaited(save());
    });
  }

  void dispose() => _timer?.cancel();
}

/// «عندك مسودة محفوظة — استئناف / تجاهل» bar shown at the top
/// of a form when a previous draft exists.
class ResumeDraftBar extends StatelessWidget {
  final VoidCallback onResume;
  final VoidCallback onDiscard;
  const ResumeDraftBar({
    super.key,
    required this.onResume,
    required this.onDiscard,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: BrandColors.amber50,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFFDE68A)),
      ),
      child: Row(
        children: [
          const Icon(Icons.drafts_outlined,
              size: 18, color: BrandColors.amber700),
          const SizedBox(width: 8),
          const Expanded(
            child: Text(
              'عندك مسودة محفوظة من مرة فاتت.',
              style: TextStyle(
                color: BrandColors.navy900,
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
          TextButton(
            onPressed: onResume,
            child: const Text('استئناف المسودة'),
          ),
          TextButton(
            onPressed: onDiscard,
            child: const Text('تجاهل'),
          ),
        ],
      ),
    );
  }
}

/// Confirm before leaving a dirty form. Returns true when the
/// user agrees to leave (draft stays saved for resume).
Future<bool> confirmLeaveDirty(BuildContext context) async {
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      scrollable: true,
      title: const Text('تسيب النموذج؟'),
      content: const Text(
        'اللي كتبته محفوظ كمسودة وتقدر تكمله بعدين. '
        'تخرج دلوقتي؟',
        style: TextStyle(height: 1.7),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(ctx, false),
          child: const Text('أكمل الكتابة'),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(ctx, true),
          child: const Text('خروج'),
        ),
      ],
    ),
  );
  return ok ?? false;
}
