// MARSOUD-MOBILE-TKT-01 (2026-08-18) — lead detail. Basic info +
// status picker + timeline of activities + "add activity" sheet.
//
// MARSOUD-MOBILE-LEAD-FILES-01 (2026-09-17) — Batch 3 tail: the
// two file slots the web /leads/<id>/upload/<kind> endpoint already
// writes (quotation_path, contract_path) are now rendered as a
// "الملفات والمرفقات" section between the sales-action bar and the
// activities feed.  Tapping a chip opens the PDF in the phone
// browser via `url_launcher`.  Section is hidden entirely when the
// tenant has uploaded neither.  Upload from mobile is deferred to
// a follow-up (needs file_picker + a new /api/v1/my endpoint).
//
// MARSOUD-MOBILE-LEADS-DETAIL-02 (2026-09-17) — Abdelhamid's
// feedback on the 1.0.4 build: the screen was showing basic info +
// stage picker + a bare activities list. Missing (per screenshot):
//   · وصف طلب العميل  (backend already returns request_description)
//   · الملاحظات       (backend already returns notes + meeting_notes)
//   · السجل           (backend already returns history events)
//   · Activity body / result / precise time — the endpoint sends
//     `body` + `activity_date` (iso with time), the old tile only
//     used the subject + a truncated date, so a "مكالمة" tile with
//     zero context of what happened on the call
//
// All the data is on the wire already — this rewrite just adds the
// sections + polishes the activity tile.  Nothing on the backend
// changes.  Files-per-activity, contracts, and quotes require new
// endpoints; those are deferred to Batch 3.
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/theme.dart';
import '../../utils/format.dart';
import '../../data/api_client.dart';
import '../../data/mobile_extras_repository.dart';
import '../../data/realtime.dart';
import '../../utils/rich_text.dart';
import '../../widgets/section_card.dart';
import '../../widgets/error_card.dart';
import 'lead_actions_panel.dart';

final _leadProvider = FutureProvider.autoDispose
    .family<Map<String, dynamic>, int>((ref, id) {
  ref.keepAliveFor();
  watchSurface(ref, Surface.leads);
  return ref.watch(mobileExtrasRepoProvider).leadDetail(id);
});

/// أ3 (merge completion) — optimistic lead activity: the new
/// row appears in the timeline the moment the user saves, with
/// a «جارٍ الحفظ» mark, and is removed if the server refuses.
/// Cleared when the real list lands (onCreated invalidate).
final _pendingActivitiesProvider = StateProvider.autoDispose
    .family<List<Map<String, dynamic>>, int>((ref, id) => const []);

final _stagesProvider = FutureProvider.autoDispose<List<Map<String, dynamic>>>(
    (ref) async {
  ref.keepAliveFor(const Duration(minutes: 5));
  final r = await ref.watch(mobileExtrasRepoProvider).leadStages();
  return (r['stages'] as List).cast<Map<String, dynamic>>();
});

class LeadDetailScreen extends ConsumerWidget {
  final int leadId;
  const LeadDetailScreen({super.key, required this.leadId});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final async = ref.watch(_leadProvider(leadId));
    return async.when(
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => Padding(
        padding: const EdgeInsets.all(16),
        // Item 15 — every error gets «حاول مرة أخرى».
        child: ErrorCard(
          error: e,
          onRetry: () => ref.invalidate(_leadProvider(leadId)),
        ),
      ),
      data: (data) {
        final lead = data['lead'] as Map<String, dynamic>;
        final pending =
            ref.watch(_pendingActivitiesProvider(leadId));
        final activities = [
          ...pending,
          ...(lead['activities'] as List?)
                  ?.cast<Map<String, dynamic>>() ??
              const <Map<String, dynamic>>[],
        ];
        final history = (lead['history'] as List?)
                ?.cast<Map<String, dynamic>>() ??
            const [];
        // MARSOUD-MOBILE-STRIP-HTML-01 (2026-09-20) — these four free-
        // text fields can be edited from the web via the rich-text
        // editor and come back as HTML; strip so the mobile doesn't
        // render literal `<p><strong>...` tags.  Empty/plain-text
        // input passes through unchanged.
        final requestDesc = stripHtml(
            lead['request_description']?.toString());
        final notes = stripHtml(lead['notes']?.toString());
        final meetingNotes = stripHtml(
            lead['meeting_notes']?.toString());
        final salesAction = stripHtml(
            lead['sales_action_required']?.toString());
        final quotationUrl =
            (lead['quotation_url'] ?? '').toString().trim();
        final contractUrl =
            (lead['contract_url'] ?? '').toString().trim();
        final hasFiles =
            quotationUrl.isNotEmpty || contractUrl.isNotEmpty;
        // MARSOUD-MOBILE-UX18-01 (item 8) — tabs instead of one
        // long wall: نظرة عامة / النشاط / الملفات.
        return DefaultTabController(
          length: 3,
          child: Column(
            children: [
              const Material(
                color: Colors.white,
                child: TabBar(
                  labelColor: BrandColors.emerald700,
                  unselectedLabelColor: BrandColors.slate500,
                  indicatorColor: BrandColors.emerald600,
                  tabs: [
                    Tab(icon: Icon(Icons.visibility_outlined, size: 18),
                        text: 'نظرة عامة'),
                    Tab(icon: Icon(Icons.timeline_outlined, size: 18),
                        text: 'النشاط'),
                    Tab(icon: Icon(Icons.folder_outlined, size: 18),
                        text: 'الملفات'),
                  ],
                ),
              ),
              Expanded(
                child: TabBarView(
                  children: [
                    RefreshIndicator(
                      color: BrandColors.emerald600,
                      onRefresh: () async =>
                          ref.invalidate(_leadProvider(leadId)),
                      child: ListView(
                        padding:
                            const EdgeInsets.fromLTRB(12, 12, 12, 32),
                        children: [
              // ── Basic identity card ─────────────────────────
              SectionCard(
                icon: Icons.track_changes_outlined,
                title: lead['client_name']?.toString() ?? '',
                subtitle: lead['service_needed']?.toString() ?? '',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    _InfoRow(icon: Icons.phone,
                        text: lead['phone']?.toString() ?? '—'),
                    if (hasText(lead['email']))
                      _InfoRow(icon: Icons.email,
                          text: textOr(lead['email'])),
                    if (lead['next_meeting'] != null)
                      _InfoRow(icon: Icons.event,
                          text:
                              'الاجتماع التالي: ${relativeDateTimeAr(lead['next_meeting'])}'),
                    if (lead['expected_value'] != null)
                      _InfoRow(icon: Icons.attach_money,
                          text:
                              '${moneyAr(lead['expected_value'], lead['currency'])} (متوقّع)'),
                  ],
                ),
              ),
              const SizedBox(height: 12),

              // ── Status picker ───────────────────────────────
              _StatusPicker(
                leadId: leadId,
                currentStatus: lead['status']?.toString() ?? '',
                currentLabel:
                    lead['status_label_ar']?.toString() ?? '',
                onChanged: () => ref.invalidate(_leadProvider(leadId)),
              ),
              const SizedBox(height: 12),
              LeadActionsPanel(
                lead: lead,
                onChanged: () => ref.invalidate(_leadProvider(leadId)),
              ),
              const SizedBox(height: 12),

              // ── وصف طلب العميل ─────────────────────────────
              // MARSOUD-MOBILE-LEADS-DETAIL-02 — new section. The
              // subtitle above shows a one-liner `service_needed`;
              // the FULL request lives in `request_description`
              // and used to be invisible on mobile.
              if (requestDesc.isNotEmpty) ...[
                SectionCard(
                  icon: Icons.assignment_outlined,
                  title: 'وصف طلب العميل',
                  child: SelectableText(
                    requestDesc,
                    style: const TextStyle(
                      color: BrandColors.slate700,
                      fontSize: 13,
                      height: 1.7,
                    ),
                  ),
                ),
                const SizedBox(height: 12),
              ],

              // ── الملاحظات ───────────────────────────────────
              if (notes.isNotEmpty || meetingNotes.isNotEmpty) ...[
                SectionCard(
                  icon: Icons.edit_note_outlined,
                  title: 'الملاحظات',
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (notes.isNotEmpty)
                        _NotesBlock(
                            label: 'ملاحظات عامة', body: notes),
                      if (notes.isNotEmpty && meetingNotes.isNotEmpty)
                        const SizedBox(height: 8),
                      if (meetingNotes.isNotEmpty)
                        _NotesBlock(
                            label: 'ملاحظات آخر اجتماع',
                            body: meetingNotes),
                    ],
                  ),
                ),
                const SizedBox(height: 12),
              ],

              // ── الإجراء المطلوب من المبيعات ─────────────────
              if (salesAction.isNotEmpty) ...[
                SectionCard(
                  icon: Icons.bolt_outlined,
                  title: 'إجراء مطلوب',
                  child: SelectableText(
                    salesAction,
                    style: const TextStyle(
                      color: Color(0xFFB45309),
                      fontSize: 13,
                      height: 1.6,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                const SizedBox(height: 12),
              ],

                        ],
                      ),
                    ),
                    RefreshIndicator(
                      color: BrandColors.emerald600,
                      onRefresh: () async =>
                          ref.invalidate(_leadProvider(leadId)),
                      child: ListView(
                        padding:
                            const EdgeInsets.fromLTRB(12, 12, 12, 32),
                        children: [
              // ── الأنشطة / التعليقات ────────────────────────
              SectionCard(
                icon: Icons.calendar_month_outlined,
                title: 'الأنشطة والتعليقات',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Align(
                      alignment: Alignment.centerLeft,
                      child: TextButton.icon(
                        onPressed: () => _openAddActivity(context, ref),
                        icon: const Icon(Icons.add, size: 16),
                        label: const Text('إضافة نشاط / تعليق'),
                      ),
                    ),
                    if (activities.isEmpty)
                      const EmptyState(
                        icon: Icons.timeline,
                        message: 'لا يوجد أنشطة أو تعليقات بعد.',
                      )
                    else
                      for (final a in activities)
                        _ActivityCard(activity: a),
                  ],
                ),
              ),
              const SizedBox(height: 12),

              // ── السجل (Status change log) ──────────────────
              // MARSOUD-MOBILE-LEADS-DETAIL-02 — new section.  The
              // backend already sends `history`; this is a plain
              // read-only list of stage changes with the note the
              // user typed at each move.
              SectionCard(
                icon: Icons.history_outlined,
                title: 'السجل',
                child: history.isEmpty
                    ? const EmptyState(
                        icon: Icons.history,
                        message: 'لم تُنقل الحالة بعد.',
                      )
                    : Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          for (final ev in history)
                            _HistoryTile(event: ev),
                        ],
                      ),
              ),
                        ],
                      ),
                    ),
                    RefreshIndicator(
                      color: BrandColors.emerald600,
                      onRefresh: () async =>
                          ref.invalidate(_leadProvider(leadId)),
                      child: ListView(
                        padding:
                            const EdgeInsets.fromLTRB(12, 12, 12, 32),
                        children: [
              // ── الملفات والمرفقات ───────────────────────────
              // MARSOUD-MOBILE-LEAD-FILES-01 (2026-09-17) — عرض
              // السعر والعقد من الويب.  Hidden when the tenant has
              // neither so the section doesn't add noise to an
              // empty lead.
              if (hasFiles) ...[
                SectionCard(
                  icon: Icons.attach_file,
                  title: 'الملفات والمرفقات',
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (quotationUrl.isNotEmpty)
                        _FileChip(
                          label: 'عرض السعر',
                          icon: Icons.description_outlined,
                          url: quotationUrl,
                        ),
                      if (quotationUrl.isNotEmpty &&
                          contractUrl.isNotEmpty)
                        const SizedBox(height: 8),
                      if (contractUrl.isNotEmpty)
                        _FileChip(
                          label: 'العقد',
                          icon: Icons.description_outlined,
                          url: contractUrl,
                        ),
                      const SizedBox(height: 8),
                      Text(
                        'الرفع بيتم من نسخة الويب حالياً.',
                        style: const TextStyle(
                          fontSize: 11,
                          color: BrandColors.slate500,
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 12),
              ],

                          if (!hasFiles)
                            const SectionCard(
                              icon: Icons.folder_outlined,
                              title: 'الملفات والمرفقات',
                              child: EmptyState(
                                icon: Icons.folder_open_outlined,
                                message:
                                    'لا ملفات بعد — عرض السعر والعقد '
                                    'يظهران هنا بعد رفعهما من الويب.',
                              ),
                            ),
                        ],
                      ),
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

  void _openAddActivity(BuildContext context, WidgetRef ref) {
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      builder: (_) => _AddActivitySheet(
        leadId: leadId,
        onOptimistic: (local) => ref
            .read(_pendingActivitiesProvider(leadId).notifier)
            .state = [
          local,
          ...ref.read(_pendingActivitiesProvider(leadId)),
        ],
        onOptimisticFailed: (local) => ref
            .read(_pendingActivitiesProvider(leadId).notifier)
            .state = ref
            .read(_pendingActivitiesProvider(leadId))
            .where((a) => !identical(a, local))
            .toList(),
        onCreated: () {
          ref
              .read(_pendingActivitiesProvider(leadId).notifier)
              .state = const [];
          ref.invalidate(_leadProvider(leadId));
        },
      ),
    );
  }
}


// ══════ Helpers ═══════════════════════════════════════════════════
// MARSOUD-MOBILE-UX18-01 (item 12) — relative Arabic dates.
String _fmtDateOnly(String iso) => relativeDateAr(iso);

String _fmtActivityWhen(String? iso) =>
    (iso == null || iso.isEmpty) ? '—' : relativeDateTimeAr(iso);


// ══════ Small widgets ═════════════════════════════════════════════
class _InfoRow extends StatelessWidget {
  final IconData icon;
  final String text;
  const _InfoRow({required this.icon, required this.text});
  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        children: [
          Icon(icon, size: 14, color: BrandColors.slate400),
          const SizedBox(width: 6),
          Expanded(child: Text(text,
              style: const TextStyle(
                  color: BrandColors.slate700, fontSize: 12))),
        ],
      ),
    );
  }
}

/// MARSOUD-MOBILE-LEAD-FILES-01 (2026-09-17) — tappable chip that
/// opens the PDF (or any file the server serves) in the phone
/// browser via url_launcher.  A failed launch shows a snack bar
/// with the raw URL so the user can copy it manually — never
/// silently swallows.
class _FileChip extends StatelessWidget {
  final String label;
  final IconData icon;
  final String url;
  const _FileChip({
    required this.label,
    required this.icon,
    required this.url,
  });

  Future<void> _open(BuildContext context) async {
    final uri = Uri.tryParse(url);
    if (uri == null) return;
    final messenger = ScaffoldMessenger.of(context);
    try {
      final ok = await launchUrl(
        uri,
        mode: LaunchMode.externalApplication,
      );
      if (!ok) {
        messenger.showSnackBar(
          SnackBar(content: Text('تعذّر فتح الملف. $url')),
        );
      }
    } catch (_) {
      messenger.showSnackBar(
        SnackBar(content: Text('تعذّر فتح الملف. $url')),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: () => _open(context),
      borderRadius: BorderRadius.circular(8),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          color: BrandColors.slate50,
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: BrandColors.slate200),
        ),
        child: Row(
          children: [
            Icon(icon, size: 18, color: BrandColors.emerald700),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                label,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                  color: BrandColors.navy900,
                ),
              ),
            ),
            const Icon(
              Icons.open_in_new,
              size: 16,
              color: BrandColors.slate500,
            ),
          ],
        ),
      ),
    );
  }
}

class _NotesBlock extends StatelessWidget {
  final String label;
  final String body;
  const _NotesBlock({required this.label, required this.body});
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: BrandColors.slate200),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label,
              style: const TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w700,
                color: BrandColors.slate500,
              )),
          const SizedBox(height: 4),
          SelectableText(body,
              style: const TextStyle(
                color: BrandColors.slate700,
                fontSize: 13,
                height: 1.7,
              )),
        ],
      ),
    );
  }
}


class _StatusPicker extends ConsumerStatefulWidget {
  final int leadId;
  final String currentStatus;
  final String currentLabel;
  final VoidCallback onChanged;
  const _StatusPicker({
    required this.leadId,
    required this.currentStatus,
    required this.currentLabel,
    required this.onChanged,
  });
  @override
  ConsumerState<_StatusPicker> createState() => _StatusPickerState();
}

class _StatusPickerState extends ConsumerState<_StatusPicker> {
  String? _overrideCode;
  String? _overrideLabel;

  @override
  Widget build(BuildContext context) {
    final stagesAsync = ref.watch(_stagesProvider);
    final currentStatus = _overrideCode ?? widget.currentStatus;
    final currentLabel = _overrideLabel ?? widget.currentLabel;
    return SectionCard(
      icon: Icons.push_pin_outlined,
      title: 'الحالة الحالية: $currentLabel',
      child: stagesAsync.maybeWhen(
        data: (stages) => Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            for (final s in stages)
              if (s['code'] != currentStatus)
                OutlinedButton(
                  onPressed: () async {
                    // أ3: status moves instantly; failure
                    // restores. Surface bump refreshes list/
                    // CRM/يومي behind it.
                    final messenger = ScaffoldMessenger.of(context);
                    final prevCode = _overrideCode;
                    final prevLabel = _overrideLabel;
                    setState(() {
                      _overrideCode = s['code']?.toString();
                      _overrideLabel = s['label_ar']?.toString();
                    });
                    try {
                      await ref.read(mobileExtrasRepoProvider)
                          .changeLeadStatus(widget.leadId,
                              newStatus: s['code']?.toString() ?? '');
                      messenger.showSnackBar(SnackBar(
                          content: Text('تم النقل إلى ${s['label_ar']}')));
                    } on ApiException catch (e) {
                      if (mounted) {
                        setState(() {
                          _overrideCode = prevCode;
                          _overrideLabel = prevLabel;
                        });
                      }
                      messenger.showSnackBar(
                          SnackBar(content: Text(e.userMessage)));
                    }
                  },
                  child: Text(s['label_ar']?.toString() ?? ''),
                ),
          ],
        ),
        orElse: () => const SizedBox(),
      ),
    );
  }
}


class _ActivityCard extends StatelessWidget {
  final Map<String, dynamic> activity;
  const _ActivityCard({required this.activity});
  @override
  Widget build(BuildContext context) {
    // MARSOUD-MOBILE-LEADS-DETAIL-02 — was a dense ListTile that
    // showed the subject + a truncated date.  Now shows:
    //   · type icon + type label (مكالمة / اجتماع / …)
    //   · subject (bold)
    //   · body — the "نتيجة النشاط" the user reported missing
    //   · date · time in a subdued row
    //   · follow-up chip when set
    final typeIcon = (activity['type_icon'] ?? '').toString();
    final typeLabel = (activity['type_label_ar'] ?? '').toString();
    final subject = (activity['subject'] ?? '').toString().trim();
    final body = stripHtml(activity['body']?.toString());
    final when = _fmtActivityWhen(
        activity['activity_date']?.toString());
    final followUp = activity['follow_up_date']?.toString();
    final attachments = (activity['attachments'] as List?)
            ?.cast<Map<String, dynamic>>() ??
        const [];
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: Colors.white,
        border: Border.all(color: BrandColors.slate200),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Text(typeIcon, style: const TextStyle(fontSize: 18)),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  typeLabel.isEmpty ? '—' : typeLabel,
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                    color: BrandColors.emerald700,
                  ),
                ),
              ),
              Text(when,
                  style: const TextStyle(
                    fontSize: 10.5,
                    color: BrandColors.slate500,
                    fontFamily: 'Rubik',
                  )),
            ],
          ),
          if (subject.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              subject,
              style: const TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w700,
                color: BrandColors.navy900,
              ),
            ),
          ],
          if (body.isNotEmpty) ...[
            const SizedBox(height: 4),
            SelectableText(
              body,
              style: const TextStyle(
                fontSize: 12.5,
                color: BrandColors.slate700,
                height: 1.6,
              ),
            ),
          ],
          if (hasText(activity['outcome'])) ...[
            const SizedBox(height: 6),
            Align(
              alignment: AlignmentDirectional.centerStart,
              child: Chip(
                avatar: const Icon(Icons.track_changes_outlined, size: 16),
                label: Text('النتيجة: ${textOr(activity['outcome'])}'),
              ),
            ),
          ],
          if (activity['_pending'] == true) ...[
            const SizedBox(height: 6),
            const Align(
              alignment: AlignmentDirectional.centerStart,
              child: Chip(
                avatar: SizedBox(
                  width: 14,
                  height: 14,
                  child:
                      CircularProgressIndicator(strokeWidth: 2),
                ),
                label: Text('جارٍ الحفظ…'),
              ),
            ),
          ],
          if (followUp != null && followUp.isNotEmpty) ...[
            const SizedBox(height: 6),
            Container(
              padding: const EdgeInsets.symmetric(
                  horizontal: 8, vertical: 3),
              decoration: BoxDecoration(
                color: const Color(0xFFFEF3C7),
                borderRadius: BorderRadius.circular(6),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.event_note,
                      size: 12, color: Color(0xFFB45309)),
                  const SizedBox(width: 4),
                  Text(
                    'متابعة: ${_fmtDateOnly(followUp)}',
                    style: const TextStyle(
                      fontSize: 10.5,
                      color: Color(0xFFB45309),
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ],
              ),
            ),
          ],
          // MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) — per-activity
          // attachments (proof of a WhatsApp send, delivery note,
          // scanned receipt).  Each renders as a compact chip that
          // opens the file in the OS browser.
          if (attachments.isNotEmpty) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final att in attachments)
                  _AttachmentPill(attachment: att),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

/// MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) — one attached file
/// as a compact pill; tapping opens it in the OS handler.
class _AttachmentPill extends StatelessWidget {
  final Map<String, dynamic> attachment;
  const _AttachmentPill({required this.attachment});

  Future<void> _open(BuildContext context) async {
    final url = (attachment['url'] ?? '').toString();
    if (url.isEmpty) return;
    final uri = Uri.tryParse(url);
    if (uri == null) return;
    final messenger = ScaffoldMessenger.of(context);
    try {
      final ok = await launchUrl(uri,
          mode: LaunchMode.externalApplication);
      if (!ok) {
        messenger.showSnackBar(
          SnackBar(content: Text('تعذّر فتح المرفق. $url')),
        );
      }
    } catch (_) {
      messenger.showSnackBar(
        SnackBar(content: Text('تعذّر فتح المرفق. $url')),
      );
    }
  }

  IconData _iconFor(String? mime) {
    final m = (mime ?? '').toLowerCase();
    if (m.startsWith('image/')) return Icons.image_outlined;
    if (m == 'application/pdf') return Icons.picture_as_pdf_outlined;
    return Icons.insert_drive_file_outlined;
  }

  @override
  Widget build(BuildContext context) {
    final name = (attachment['name'] ?? 'ملف').toString();
    return InkWell(
      onTap: () => _open(context),
      borderRadius: BorderRadius.circular(999),
      child: Container(
        padding:
            const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        decoration: BoxDecoration(
          color: BrandColors.emerald50,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: BrandColors.emerald100),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(_iconFor(attachment['mimetype']?.toString()),
                size: 14, color: BrandColors.emerald700),
            const SizedBox(width: 6),
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 160),
              child: Text(
                name,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 11,
                  color: BrandColors.emerald700,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}


class _HistoryTile extends StatelessWidget {
  final Map<String, dynamic> event;
  const _HistoryTile({required this.event});
  @override
  Widget build(BuildContext context) {
    final label = (event['to_status_label_ar'] ?? '').toString();
    final note = (event['note'] ?? '').toString().trim();
    final when = _fmtActivityWhen(event['created_at']?.toString());
    return Container(
      margin: const EdgeInsets.only(top: 6),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: BrandColors.slate50,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Icon(Icons.arrow_forward,
                  size: 13, color: BrandColors.emerald600),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  'نقل إلى: ${label.isEmpty ? "—" : label}',
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                    color: BrandColors.navy900,
                  ),
                ),
              ),
              Text(when,
                  style: const TextStyle(
                    fontSize: 10,
                    color: BrandColors.slate500,
                    fontFamily: 'Rubik',
                  )),
            ],
          ),
          if (note.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(note,
                style: const TextStyle(
                  fontSize: 11.5,
                  color: BrandColors.slate500,
                  height: 1.5,
                )),
          ],
        ],
      ),
    );
  }
}


class _AddActivitySheet extends ConsumerStatefulWidget {
  final int leadId;
  final VoidCallback onCreated;
  final void Function(Map<String, dynamic> local)? onOptimistic;
  final void Function(Map<String, dynamic> local)?
      onOptimisticFailed;
  const _AddActivitySheet({
    required this.leadId,
    required this.onCreated,
    this.onOptimistic,
    this.onOptimisticFailed,
  });
  @override
  ConsumerState<_AddActivitySheet> createState() =>
      _AddActivitySheetState();
}

class _AddActivitySheetState extends ConsumerState<_AddActivitySheet> {
  String _type = 'CALL';
  String? _outcome;
  Map<String, dynamic> _outcomesByType = const {};
  final _subject = TextEditingController();
  final _body = TextEditingController();
  bool _submitting = false;
  // MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) — files staged for
  // upload AFTER the activity row is created (need its id).  Cleared
  // on submit success.
  final List<PlatformFile> _stagedFiles = [];

  @override
  void initState() {
    super.initState();
    _loadOutcomes();
  }

  Future<void> _loadOutcomes() async {
    try {
      final actions = await ref
          .read(mobileExtrasRepoProvider)
          .leadActions(widget.leadId);
      if (!mounted) return;
      setState(() => _outcomesByType =
          ((actions['activity_outcomes'] as Map?) ?? const {})
              .cast<String, dynamic>());
    } catch (_) {}
  }

  @override
  void dispose() {
    _subject.dispose();
    _body.dispose();
    super.dispose();
  }

  Future<void> _pickFile() async {
    try {
      final result = await FilePicker.platform.pickFiles(
        allowMultiple: true,
        withData: false,
      );
      if (result == null) return;
      setState(() {
        _stagedFiles.addAll(
          result.files.where((f) => f.path != null && f.path!.isNotEmpty),
        );
      });
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('تعذّر اختيار الملف. حاول مرة أخرى.')),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.only(
        left: 16, right: 16, top: 16,
        bottom: MediaQuery.of(context).viewInsets.bottom + 16,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text('إضافة نشاط',
              style: TextStyle(
                  fontSize: 15, fontWeight: FontWeight.w700)),
          const SizedBox(height: 12),
          DropdownButtonFormField<String>(
            isExpanded: true,
            initialValue: _type,
            decoration: const InputDecoration(labelText: 'النوع'),
            items: const [
              DropdownMenuItem(value: 'CALL', child: Text('مكالمة')),
              DropdownMenuItem(value: 'EMAIL', child: Text('إيميل')),
              DropdownMenuItem(value: 'MEETING', child: Text('اجتماع')),
              DropdownMenuItem(value: 'NOTE', child: Text('ملاحظة')),
              DropdownMenuItem(value: 'WHATSAPP',
                  child: Text('واتساب')),
              DropdownMenuItem(value: 'VISIT', child: Text('زيارة')),
              // MARSOUD-MOBILE-ACTIVITY-FILES-01 (2026-09-17) — now
              // that files-per-activity is wired, expose the
              // taxonomy the web uses for sending quotes/files/
              // contracts so reporting stays consistent between
              // the two clients.
              DropdownMenuItem(value: 'FILE_SENT',
                  child: Text('إرسال ملف')),
              DropdownMenuItem(value: 'QUOTE_SENT',
                  child: Text('إرسال عرض سعر')),
              DropdownMenuItem(value: 'CONTRACT_SIGNED',
                  child: Text('توقيع عقد')),
            ],
            onChanged: (v) => setState(() {
              _type = v ?? 'CALL';
              _outcome = null;
            }),
          ),
          Builder(builder: (context) {
            final outcomes =
                ((_outcomesByType[_type] as List?) ?? const [])
                    .map((e) => e.toString())
                    .toList();
            if (outcomes.isEmpty) return const SizedBox.shrink();
            return Padding(
              padding: const EdgeInsets.only(top: 8),
              child: DropdownButtonFormField<String?>(
                isExpanded: true,
                initialValue: _outcome,
                decoration: const InputDecoration(
                    labelText: 'نتيجة النشاط'),
                items: [
                  const DropdownMenuItem<String?>(
                      value: null,
                      child: Text('بدون نتيجة محددة')),
                  for (final o in outcomes)
                    DropdownMenuItem<String?>(
                        value: o, child: Text(o)),
                ],
                onChanged: (v) => setState(() => _outcome = v),
              ),
            );
          }),
          const SizedBox(height: 8),
          TextField(
            controller: _subject,
            decoration: const InputDecoration(labelText: 'الموضوع'),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _body,
            decoration: const InputDecoration(
                labelText: 'النتيجة / التعليق'),
            maxLines: 4,
          ),
          const SizedBox(height: 8),
          // MARSOUD-MOBILE-ACTIVITY-FILES-01 — pick multiple files to
          // attach.  They stage locally and upload only after the
          // activity row is created (needs its id), so the note is
          // never lost when an upload fails mid-flight.
          Align(
            alignment: Alignment.centerRight,
            child: OutlinedButton.icon(
              onPressed: _submitting ? null : _pickFile,
              icon: const Icon(Icons.attach_file, size: 16),
              label: const Text('إرفاق ملف'),
            ),
          ),
          if (_stagedFiles.isNotEmpty) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (var i = 0; i < _stagedFiles.length; i++)
                  InputChip(
                    label: Text(_stagedFiles[i].name,
                        style: const TextStyle(fontSize: 11)),
                    onDeleted: _submitting
                        ? null
                        : () => setState(() => _stagedFiles.removeAt(i)),
                  ),
              ],
            ),
          ],
          const SizedBox(height: 12),
          FilledButton(
            onPressed: _submitting ? null : _submit,
            child: _submitting
                ? const SizedBox(
                    height: 16, width: 16,
                    child: CircularProgressIndicator(strokeWidth: 2))
                : const Text('حفظ'),
          ),
        ],
      ),
    );
  }

  Future<void> _submit() async {
    setState(() => _submitting = true);
    final messenger = ScaffoldMessenger.of(context);
    final repo = ref.read(mobileExtrasRepoProvider);
    // أ3: show the activity in the timeline immediately.
    const typeLabels = {
      'CALL': 'مكالمة',
      'EMAIL': 'إيميل',
      'MEETING': 'اجتماع',
      'NOTE': 'ملاحظة',
      'WHATSAPP': 'واتساب',
      'VISIT': 'زيارة',
      'FILE_SENT': 'إرسال ملف',
      'QUOTE_SENT': 'إرسال عرض سعر',
      'CONTRACT_SIGNED': 'توقيع عقد',
    };
    final local = <String, dynamic>{
      '_pending': true,
      'type_label_ar': typeLabels[_type] ?? _type,
      'subject': _subject.text.trim(),
      'body': _body.text.trim(),
      if (_outcome != null) 'outcome': _outcome,
      'activity_date': DateTime.now().toUtc().toIso8601String(),
    };
    widget.onOptimistic?.call(local);
    var created = false;
    try {
      final res = await repo.addLeadActivity(
        widget.leadId,
        type: _type,
        subject: _subject.text.trim().isEmpty
            ? null : _subject.text.trim(),
        body: _body.text.trim().isEmpty ? null : _body.text.trim(),
        outcome: _outcome,
      );
      // MARSOUD-MOBILE-ACTIVITY-FILES-01 — upload each staged file
      // AFTER the activity exists.  Failures per-file surface as
      // snack bars but never lose the activity itself.
      final aid = (res['activity'] as Map?)?['id'];
      if (aid is int && _stagedFiles.isNotEmpty) {
        for (final f in _stagedFiles) {
          final path = f.path;
          if (path == null || path.isEmpty) continue;
          try {
            await repo.uploadActivityAttachment(
              widget.leadId,
              aid,
              filePath: path,
              filename: f.name,
            );
          } on ApiException catch (e) {
            messenger.showSnackBar(SnackBar(
              content: Text('${f.name}: ${e.userMessage}'),
            ));
          }
        }
      }
      final suggestion =
          (res['status_suggestion'] as Map?)?.cast<String, dynamic>();
      if (suggestion != null && mounted) {
        final label = textOr(suggestion['label_ar'], 'حالة جديدة');
        final apply = await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            scrollable: true,
            title: const Text('تحديث حالة العميل المحتمل؟'),
            content: Text(
              'بناءً على نتيجة النشاط، نقترح نقل العميل إلى «$label». '
              'لن تتغير الحالة إلا بتأكيدك.',
              style: const TextStyle(height: 1.65),
            ),
            actions: [
              TextButton(
                  onPressed: () => Navigator.pop(ctx, false),
                  child: const Text('لا، اتركها كما هي')),
              FilledButton(
                  onPressed: () => Navigator.pop(ctx, true),
                  child: const Text('نعم، حدّث الحالة')),
            ],
          ),
        );
        if (apply == true) {
          await repo.changeLeadStatus(
            widget.leadId,
            newStatus: textOr(suggestion['status']),
            note: 'تحديث مقترح من نتيجة نشاط في التطبيق',
          );
        }
      }
      created = true;
      widget.onCreated();
      if (mounted) Navigator.of(context).pop();
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.userMessage)));
    } finally {
      if (!created) widget.onOptimisticFailed?.call(local);
      if (mounted) setState(() => _submitting = false);
    }
  }
}
