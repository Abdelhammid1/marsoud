// MARSOUD-MOBILE-TRIAL-FIXES-01 (2026-12-18, item 8) — @mention
// comment field: typing @ suggests company members; picking one
// inserts the same `@[Name](user:ID)` token the web stores, so the
// server notifies the mentioned member exactly like web comments.
// The visible text keeps the readable @Name; the token is what is
// sent. Display of stored comments strips the token back to @Name.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme.dart';
import '../data/my_account_repository.dart';
import '../data/realtime.dart';

final _mentionUsersProvider =
    FutureProvider.autoDispose<List<Map<String, dynamic>>>((ref) async {
  // ب3: members list cached 5 minutes once fetched.
  ref.keepAliveFor(const Duration(minutes: 5));
  final r = await ref.watch(myAccountRepoProvider).companyUsers();
  return (r['users'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
});

/// `@[Name](user:12)` → `@Name` for display.
String stripMentionTokens(String text) =>
    text.replaceAllMapped(
        RegExp(r'@\[([^\]]+)\]\(user:\d+\)'), (m) => '@${m.group(1)}');

class MentionField extends ConsumerStatefulWidget {
  final TextEditingController controller;
  final String hintText;
  final int maxLines;
  const MentionField({
    super.key,
    required this.controller,
    this.hintText = 'اكتب تعليقك… واستخدم @ لمنشن زميل',
    this.maxLines = 3,
  });

  @override
  ConsumerState<MentionField> createState() => _MentionFieldState();
}

class _MentionFieldState extends ConsumerState<MentionField> {
  String? _query; // text after the last @ being typed

  void _onChanged(String value) {
    final sel = widget.controller.selection;
    final cursor = sel.isValid ? sel.baseOffset : value.length;
    final before = value.substring(0, cursor.clamp(0, value.length));
    final at = before.lastIndexOf('@');
    if (at < 0) {
      setState(() => _query = null);
      return;
    }
    final tail = before.substring(at + 1);
    // A mention query has no spaces/newlines and isn't a stored token.
    if (tail.contains(' ') ||
        tail.contains('\n') ||
        tail.startsWith('[')) {
      setState(() => _query = null);
      return;
    }
    setState(() => _query = tail);
  }

  void _pick(Map<String, dynamic> user) {
    final name = (user['name'] ?? '').toString();
    final id = user['id'];
    final text = widget.controller.text;
    final sel = widget.controller.selection;
    final cursor =
        sel.isValid ? sel.baseOffset : text.length;
    final before = text.substring(0, cursor.clamp(0, text.length));
    final at = before.lastIndexOf('@');
    if (at < 0) return;
    final token = '@[$name](user:$id) ';
    final next = text.replaceRange(at, cursor, token);
    widget.controller.value = TextEditingValue(
      text: next,
      selection: TextSelection.collapsed(offset: at + token.length),
    );
    setState(() => _query = null);
  }

  @override
  Widget build(BuildContext context) {
    final q = _query;
    // ب3: users are fetched only after the first '@' is typed,
    // never on screen open.
    final usersAsync =
        q == null ? null : ref.watch(_mentionUsersProvider);
    final suggestions = q == null
        ? const <Map<String, dynamic>>[]
        : (usersAsync?.valueOrNull ?? const [])
            .where((u) => (u['name'] ?? '')
                .toString()
                .toLowerCase()
                .contains(q.toLowerCase()))
            .take(6)
            .toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (suggestions.isNotEmpty)
          Container(
            margin: const EdgeInsets.only(bottom: 8),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: BrandColors.slate200),
              boxShadow: [
                BoxShadow(
                  color: BrandColors.navy900.withValues(alpha: 0.08),
                  blurRadius: 16,
                  offset: const Offset(0, 6),
                ),
              ],
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                for (final u in suggestions)
                  ListTile(
                    dense: true,
                    leading: CircleAvatar(
                      radius: 15,
                      backgroundColor: BrandColors.emerald50,
                      child: Text(
                        (u['name'] ?? '؟').toString().characters.first,
                        style: const TextStyle(
                            color: BrandColors.emerald700,
                            fontWeight: FontWeight.w800,
                            fontSize: 13),
                      ),
                    ),
                    title: Text((u['name'] ?? '').toString(),
                        style: const TextStyle(
                            fontSize: 13.5,
                            fontWeight: FontWeight.w700,
                            color: BrandColors.navy900)),
                    onTap: () => _pick(u),
                  ),
              ],
            ),
          ),
        TextField(
          controller: widget.controller,
          maxLines: widget.maxLines,
          minLines: 1,
          onChanged: _onChanged,
          decoration: InputDecoration(
            hintText: widget.hintText,
            prefixIcon: const Icon(Icons.alternate_email, size: 19),
          ),
        ),
      ],
    );
  }
}
