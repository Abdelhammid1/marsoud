// MARSOUD-MOBILE-WHATSAPP-01 — WhatsApp inbox (batch 2).
//
// Approved prototype identity: emerald/navy, Cairo, search +
// filter chips (الكل / غير مقروءة / مسندة لي / بلا رد / منتهية
// النافذة), chat cards with unread badge and 24-hour window tag,
// AI draft card (إرسال الرد / تعديل / تجاهل), Material icons
// only (no emoji). Every card opens a real screen. Nothing is
// sent to a customer without the explicit confirmation dialog;
// a free-text reply outside the 24-hour window is refused by
// the server and the UI steers to an approved template. Before
// a real number is linked, guided empty states explain the web
// setup instead of showing fake data.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/api_client.dart';
import '../../data/auth_state.dart';
import '../../data/realtime.dart';
import '../../data/whatsapp_repository.dart';
import '../../utils/format.dart';
import '../../widgets/gradient_button.dart';
import '../../widgets/module_card.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

// MARSOUD-MOBILE-UX18-01 (item 12) — relative Arabic time.
String _when(Object? v) => relativeDateTimeAr(v);

Map<String, dynamic> _map(Object? v) =>
    (v as Map?)?.cast<String, dynamic>() ?? const {};

List<Map<String, dynamic>> _maps(Object? v) =>
    ((v as List?) ?? const []).cast<Map<String, dynamic>>();

String _windowTag(Map<String, dynamic> conv) {
  final w = _map(conv['window']);
  if (w['open'] != true) return 'منتهية النافذة — قالب معتمد';
  final left = (w['seconds_left'] as num?)?.toInt() ?? 0;
  if (left >= 3600) {
    return 'نافذة الرد: باقي ${left ~/ 3600} ساعة';
  }
  return 'نافذة الرد: باقي ${(left / 60).ceil()} دقيقة';
}

Widget _tag(String label, Color bg, Color fg) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(label,
          style: TextStyle(
            color: fg,
            fontSize: 10.5,
            fontWeight: FontWeight.w800,
          )),
    );

Widget _title(String text, String sub) => Padding(
      padding: const EdgeInsets.only(bottom: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(text,
              style: const TextStyle(
                color: BrandColors.navy900,
                fontSize: 21,
                fontWeight: FontWeight.w800,
              )),
          const SizedBox(height: 4),
          Text(sub,
              style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 12.5,
                height: 1.6,
              )),
        ],
      ),
    );

String _errorText(Object? e, String fallback) {
  if (e is ApiException && e.message.isNotEmpty) return e.userMessage;
  return fallback;
}

// ─── Conversation list ───────────────────────────────────────────
const _filters = <(String, String)>[
  ('all', 'الكل'),
  ('unread', 'غير مقروءة'),
  ('mine', 'مسندة لي'),
  ('unanswered', 'بلا رد'),
  ('window_expired', 'منتهية النافذة'),
];

class WhatsAppScreen extends ConsumerStatefulWidget {
  const WhatsAppScreen({super.key});
  @override
  ConsumerState<WhatsAppScreen> createState() => _WhatsAppState();
}

class _WhatsAppState extends ConsumerState<WhatsAppScreen> {
  String _filter = 'all';
  String _q = '';
  bool _loading = true;
  bool _hasData = false;
  bool _loadingMore = false;
  Object? _error;
  Map<String, dynamic> _data = const {};
  final List<Map<String, dynamic>> _extra = [];
  final Set<int> _readLocally = {};

  @override
  void initState() {
    super.initState();
    // ب2 SWR paint for the default inbox view.
    ref
        .read(apiClientProvider)
        .peekCache('whatsapp',
            query: {'filter': 'all', 'limit': 50, 'offset': 0})
        .then((cached) {
      if (!mounted || cached == null || _hasData) return;
      setState(() {
        _data = cached;
        _hasData = true;
      });
    });
    _load();
  }

  // MARSOUD-MOBILE-UX18-01 (item 1) — refresh/filter/search
  // keep the previous conversations on screen; only the very
  // first load shows a skeleton.
  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
      _extra.clear();
    });
    try {
      final data = await ref.read(whatsappRepoProvider).conversations(
            filter: _filter,
            q: _q,
          );
      if (!mounted) return;
      setState(() {
        _data = data;
        _hasData = true;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  Future<void> _loadMore(int shown) async {
    if (_loadingMore) return;
    setState(() => _loadingMore = true);
    try {
      final data = await ref.read(whatsappRepoProvider).conversations(
            filter: _filter,
            q: _q,
            offset: shown,
          );
      if (!mounted) return;
      setState(() => _extra.addAll(_maps(data['conversations'])));
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(_errorText(e, 'تعذّر تحميل المزيد.')),
            backgroundColor: Colors.red.shade600));
      }
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  Widget _integrationBanner(Map<String, dynamic> integration) {
    final ready = integration['ready'] == true;
    final testMode = integration['test_mode'] == true;
    if (ready && !testMode) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: ModuleCard(
        icon: testMode
            ? Icons.science_outlined
            : Icons.link_off_outlined,
        title: testMode
            ? 'وضع التجربة مفعّل'
            : 'رقم واتساب غير مربوط بعد',
        subtitle: (integration['label_ar'] ?? '').toString(),
        onTap: () => context.go('/module/settings'),
      ),
    );
  }

  Widget _chatCard(Map<String, dynamic> conv) {
    final name = (conv['display_name'] ?? '').toString();
    final latest = _map(conv['last_message']);
    final unread = (conv['unread_count'] as num?)?.toInt() ?? 0;
    final window = _map(conv['window']);
    final lead = _map(conv['lead']);
    final customer = _map(conv['customer']);
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(18),
      child: InkWell(
        onTap: () {
          // أ4: badge clears locally the moment it opens.
          setState(() =>
              _readLocally.add((conv['id'] as num).toInt()));
          context.push('/whatsapp/${conv['id']}');
        },
        borderRadius: BorderRadius.circular(18),
        child: Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            border: Border.all(color: BrandColors.slate200),
            borderRadius: BorderRadius.circular(18),
          ),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              CircleAvatar(
                radius: 23,
                backgroundColor: BrandColors.emerald600,
                child: Text(
                  name.isEmpty ? '؟' : name.characters.first,
                  style: const TextStyle(
                    color: Colors.white,
                    fontWeight: FontWeight.w800,
                    fontSize: 16,
                  ),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(name,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                color: BrandColors.navy900,
                                fontSize: 14.5,
                                fontWeight: FontWeight.w800,
                              )),
                        ),
                        Text(_when(conv['last_message_at']),
                            style: const TextStyle(
                              color: BrandColors.slate400,
                              fontSize: 11,
                            )),
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      (latest['body'] ?? 'لا رسائل بعد').toString(),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        color: BrandColors.slate500,
                        fontSize: 12.5,
                      ),
                    ),
                    const SizedBox(height: 8),
                    // Item 5: at most two tags on the card —
                    // the most decision-relevant ones.
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        if (conv['needs_reply'] == true)
                          _tag('بلا رد', BrandColors.red50,
                              BrandColors.red700)
                        else if (conv['opted_out'] == true)
                          _tag('أوقف الرسائل', BrandColors.slate100,
                              BrandColors.slate500)
                        else if (customer.isNotEmpty)
                          _tag('عميل', BrandColors.blue100,
                              BrandColors.blue700)
                        else if (lead.isNotEmpty)
                          _tag('عميل محتمل', BrandColors.emerald100,
                              BrandColors.emerald700),
                        _tag(
                          _windowTag(conv),
                          window['open'] == true
                              ? BrandColors.amber50
                              : BrandColors.red50,
                          window['open'] == true
                              ? BrandColors.amber700
                              : BrandColors.red700,
                        ),
                      ],
                    ),
                  ],
                ),
              ),
              if (unread > 0) ...[
                const SizedBox(width: 8),
                Container(
                  constraints: const BoxConstraints(minWidth: 20),
                  height: 20,
                  padding: const EdgeInsets.symmetric(horizontal: 5),
                  decoration: BoxDecoration(
                    color: BrandColors.emerald500,
                    borderRadius: BorderRadius.circular(999),
                  ),
                  alignment: Alignment.center,
                  child: Text('$unread',
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 10.5,
                        fontWeight: FontWeight.w800,
                      )),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _emptyState(Map<String, dynamic> integration) {
    final connected = integration['connected'] == true;
    final ready = integration['ready'] == true;
    if (!ready && _filter == 'all' && _q.isEmpty) {
      return SectionCard(
        icon: Icons.chat_bubble_outline,
        title: connected
            ? 'أكمل ربط رقم واتساب'
            : 'اربط رقم واتساب شركتك أولًا',
        subtitle: 'المحادثات تظهر هنا بعد ربط رقم واتساب الأعمال '
            'من إعدادات واتساب على الويب وإكمال إعداد Meta. '
            'بعدها تقدر ترد من التطبيق داخل مهلة الـ24 ساعة، '
            'وترسل قوالب معتمدة خارجها، وتعتمد مسودات الرد الذكي '
            'قبل إرسالها.',
        child: Column(
          children: [
            ModuleCard(
              icon: Icons.settings_outlined,
              title: 'الإعدادات والصلاحيات',
              subtitle: 'خطوات ربط الرقم وإعدادات الشركة على الويب',
              onTap: () => context.go('/module/settings'),
            ),
            const SizedBox(height: 10),
            ModuleCard(
              icon: Icons.people_outline,
              title: 'العملاء',
              subtitle: 'عملاء شركتك وبيانات تواصلهم',
              onTap: () => context.go('/customers'),
            ),
          ],
        ),
      );
    }
    return SectionCard(
      icon: Icons.chat_bubble_outline,
      title: 'لا محادثات هنا بعد',
      subtitle: _q.isNotEmpty
          ? 'لا نتائج لبحثك. جرّب اسمًا أو رقمًا آخر.'
          : _filter == 'all'
              ? 'عندما يراسلك عميل على رقم الشركة ستظهر محادثته '
                  'هنا، مربوطة بالليد أو العميل إن وُجد.'
              : 'لا محادثات بهذا الفلتر الآن. جرّب فلترًا آخر.',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_q.isNotEmpty || _filter != 'all') ...[
            FilledButton.icon(
              onPressed: () {
                _q = '';
                _filter = 'all';
                _load();
              },
              icon: const Icon(Icons.clear_all),
              label: const Text('عرض كل المحادثات'),
            ),
            const SizedBox(height: 10),
          ],
          ModuleCard(
            icon: Icons.track_changes_outlined,
            title: 'العملاء المحتملون',
            subtitle: 'متابعات وأنشطة الليدز',
            onTap: () => context.go('/leads'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(
        surfaceProvider.select((s) => s.versionOf(Surface.whatsapp)),
        (_, __) => _load());
    final counts = _map(_data['filter_counts']);
    final rows = [
      for (final r in [..._maps(_data['conversations']), ..._extra])
        if (_readLocally.contains((r['id'] as num?)?.toInt()))
          {...r, 'unread_count': 0}
        else
          r,
    ];
    final total = (_data['total'] as num?)?.toInt() ?? rows.length;
    final integration = _map(_data['integration']);
    final unanswered =
        (counts['unanswered'] as num?)?.toInt() ?? 0;
    final number =
        (integration['display_phone_number'] ?? '').toString();
    // ب4 (merge completion) — lazy sliver builder for the
    // conversation rows; header stays a fixed sliver list.
    Widget stateSliver(Widget child) => SliverPadding(
          padding: const EdgeInsets.fromLTRB(14, 0, 14, 28),
          sliver: SliverToBoxAdapter(child: child),
        );
    return RefreshIndicator(
      onRefresh: _load,
      child: CustomScrollView(
        key: const PageStorageKey('whatsapp-list'),
        physics: const AlwaysScrollableScrollPhysics(),
        slivers: [
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(14, 14, 14, 0),
            sliver: SliverList.list(children: [
          RefreshingBar(visible: _loading && _hasData),
          Builder(builder: (context) {
            final stamp = cacheStampOf(_data);
            return LastUpdatedStamp(
                savedAt: stamp.$1, cached: stamp.$2);
          }),
          if (ref.watch(surfaceProvider
              .select((s) => s.hasNew(Surface.whatsapp))))
            NewDataChip(
                onTap: () => ref
                    .read(surfaceProvider.notifier)
                    .bump([Surface.whatsapp])),
          _title(
            'واتساب الأعمال',
            number.isNotEmpty
                ? 'رقم الشركة $number · $unanswered محادثة تحتاج ردًا'
                : 'محادثات عملائك مربوطة بالليد والعميل، '
                    'مع قوالب ورد ذكي باعتمادك.',
          ),
          if (_hasData) _integrationBanner(integration),
          InstantSearchField(
            hint: 'ابحث باسم العميل أو الرقم',
            onSearch: (v) {
              _q = v;
              _load();
            },
          ),
          const SizedBox(height: 12),
          SizedBox(
            height: 36,
            child: ListView(
              scrollDirection: Axis.horizontal,
              children: [
                for (final f in _filters) ...[
                  ChoiceChip(
                    label: Text(counts[f.$1] == null
                        ? f.$2
                        : '${f.$2} (${counts[f.$1]})'),
                    selected: _filter == f.$1,
                    selectedColor: BrandColors.emerald600,
                    labelStyle: TextStyle(
                      color: _filter == f.$1
                          ? Colors.white
                          : BrandColors.slate500,
                      fontWeight: FontWeight.w700,
                      fontSize: 12.5,
                    ),
                    backgroundColor: Colors.white,
                    side:
                        const BorderSide(color: BrandColors.slate200),
                    showCheckmark: false,
                    onSelected: (_) {
                      _filter = f.$1;
                      _load();
                    },
                  ),
                  const SizedBox(width: 8),
                ],
              ],
            ),
          ),
          const SizedBox(height: 14),
            ]),
          ),
          if (_loading && !_hasData)
            stateSliver(const SkeletonList(rows: 5))
          else if (_error != null && !_hasData)
            stateSliver(SectionCard(
              icon: Icons.lock_outline,
              title: 'واتساب غير متاح لحسابك الآن',
              subtitle: _error is ApiException &&
                      (_error as ApiException).status == 403
                  ? 'صلاحيتك أو باقة شركتك لا تشمل واتساب الأعمال. '
                      'اطلب تفعيلها من مدير الشركة.'
                  : _errorText(_error,
                      'تعذّر تحميل المحادثات.'),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
    ModuleCard(
                    icon: Icons.people_outline,
                    title: 'العملاء',
                    subtitle: 'بيانات عملائك الحالية',
                    onTap: () => context.go('/customers'),
                  ),
                  RetryButton(onRetry: _load),
                ],
              ),
            ))
          else if (rows.isEmpty)
            stateSliver(_emptyState(integration))
          else ...[
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(14, 0, 14, 0),
              sliver: SliverList.builder(
                itemCount: rows.length,
                itemBuilder: (context, i) {
                  final conv = rows[i];
                  // أ8: swipe (RTL) to assign — opens the
                  // conversation's assignee picker directly.
                  return Padding(
                    padding: const EdgeInsets.only(bottom: 10),
                    child: Dismissible(
                      key: ValueKey('wa-${conv['id']}'),
                      direction: DismissDirection.horizontal,
                      background: _waSwipeBg(
                          AlignmentDirectional.centerStart),
                      secondaryBackground: _waSwipeBg(
                          AlignmentDirectional.centerEnd),
                      confirmDismiss: (_) async {
                        context
                            .push('/whatsapp/${conv['id']}?assign=1');
                        return false;
                      },
                      child: _chatCard(conv),
                    ),
                  );
                },
              ),
            ),
            stateSliver(LoadMoreFooter(
              shown: rows.length,
              total: total,
              loading: _loadingMore,
              onLoadMore: () => _loadMore(rows.length),
            )),
          ],
        ],
      ),
    );
  }
}

Widget _waSwipeBg(AlignmentDirectional align) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 18),
      alignment: align,
      decoration: BoxDecoration(
        color: BrandColors.blue700,
        borderRadius: BorderRadius.circular(18),
      ),
      child: const Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.assignment_ind_outlined, color: Colors.white),
          SizedBox(width: 6),
          Text('إسناد',
              style: TextStyle(
                  color: Colors.white,
                  fontWeight: FontWeight.w800)),
        ],
      ),
    );

// ─── Conversation detail: thread, draft, template, assign ───────
class WhatsAppConversationScreen extends ConsumerStatefulWidget {
  final int conversationId;
  final bool openAssign;
  const WhatsAppConversationScreen(
      {super.key, required this.conversationId, this.openAssign = false});
  @override
  ConsumerState<WhatsAppConversationScreen> createState() =>
      _WhatsAppConversationState();
}

class _WhatsAppConversationState
    extends ConsumerState<WhatsAppConversationScreen> {
  bool _loading = true;
  bool _hasData = false;
  bool _busy = false;
  Object? _error;
  Map<String, dynamic> _data = const {};
  // أ4 optimistic bubbles: sending / sent / failed+retry.
  final List<Map<String, dynamic>> _localMessages = [];
  final Set<int> _hiddenDraftIds = {};
  final List<Map<String, dynamic>> _localNotes = [];
  bool _assignOpened = false;
  final _replyCtrl = TextEditingController();
  final _noteCtrl = TextEditingController();
  final _scrollCtrl = ScrollController();

  @override
  void initState() {
    super.initState();
    ref
        .read(apiClientProvider)
        .peekCache('whatsapp_${widget.conversationId}')
        .then((cached) {
      if (!mounted || cached == null || _hasData) return;
      setState(() {
        _data = cached;
        _hasData = true;
      });
    });
    _load();
  }

  @override
  void dispose() {
    _replyCtrl.dispose();
    _scrollCtrl.dispose();
    _noteCtrl.dispose();
    super.dispose();
  }

  // Item 1+5: refresh keeps the thread (and scroll place);
  // first open lands at the last message.
  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await ref
          .read(whatsappRepoProvider)
          .conversation(widget.conversationId);
      if (!mounted) return;
      final first = !_hasData;
      setState(() {
        _data = data;
        _hasData = true;
        _loading = false;
      });
      if (first) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (_scrollCtrl.hasClients) {
            _scrollCtrl.jumpTo(
                _scrollCtrl.position.maxScrollExtent);
          }
          if (widget.openAssign && !_assignOpened && mounted) {
            _assignOpened = true;
            _pickAssignee();
          }
        });
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  // Item 5: quick replies only FILL the field — sending still
  // goes through the explicit confirmation dialog.
  static const _quickReplies = [
    'أهلاً بيك، تحت أمرك.',
    'تمام، وصلت رسالتك وهنرد عليك قريب.',
    'ممكن تبعتلنا التفاصيل؟',
    'شكرًا لتواصلك معانا.',
  ];

  Widget _composer({
    required bool canReply,
    required bool windowOpen,
  }) {
    return Container(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 10),
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(
            top: BorderSide(color: BrandColors.slate200)),
      ),
      child: SafeArea(
        top: false,
        child: !canReply
            ? const Row(
                children: [
                  Icon(Icons.lock_outline,
                      size: 18, color: BrandColors.slate500),
                  SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'عرض فقط — صلاحيتك لا تشمل الرد.',
                      style: TextStyle(
                          color: BrandColors.slate500,
                          fontSize: 12.5),
                    ),
                  ),
                ],
              )
            : !windowOpen
                ? Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      const Text(
                        'مهلة الرد الحر منتهية — أرسل قالبًا معتمدًا، '
                        'وبعد رد العميل تقدر ترد بنص حر.',
                        style: TextStyle(
                            color: BrandColors.slate500,
                            fontSize: 12,
                            height: 1.6),
                      ),
                      const SizedBox(height: 8),
                      GradientButton(
                        label: 'إرسال قالب معتمد',
                        icon: Icons.description_outlined,
                        onPressed: _busy ? null : _pickTemplate,
                      ),
                    ],
                  )
                : Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      SingleChildScrollView(
                        scrollDirection: Axis.horizontal,
                        child: Row(
                          children: [
                            for (final q in _quickReplies) ...[
                              ActionChip(
                                label: Text(q),
                                onPressed: _busy
                                    ? null
                                    : () {
                                        final cur =
                                            _replyCtrl.text.trim();
                                        _replyCtrl.text = cur.isEmpty
                                            ? q
                                            : '$cur $q';
                                        _replyCtrl.selection =
                                            TextSelection.collapsed(
                                                offset: _replyCtrl
                                                    .text.length);
                                      },
                              ),
                              const SizedBox(width: 8),
                            ],
                          ],
                        ),
                      ),
                      const SizedBox(height: 8),
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          Expanded(
                            child: TextField(
                              controller: _replyCtrl,
                              maxLines: 3,
                              minLines: 1,
                              decoration: const InputDecoration(
                                hintText: 'اكتب ردك للعميل…',
                                isDense: true,
                              ),
                            ),
                          ),
                          const SizedBox(width: 8),
                          IconButton(
                            tooltip: 'قالب معتمد',
                            onPressed:
                                _busy ? null : _pickTemplate,
                            icon: const Icon(
                                Icons.description_outlined),
                          ),
                          FilledButton.icon(
                            onPressed: _busy ? null : _sendReply,
                            icon: const Icon(Icons.send_outlined,
                                size: 18),
                            label: const Text('مراجعة وإرسال'),
                          ),
                        ],
                      ),
                    ],
                  ),
      ),
    );
  }

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(text)));
  }

  /// Explicit confirmation before ANY external send: shows the
  /// exact recipient + text; the repository call (confirm:true)
  /// only happens after «تأكيد الإرسال».
  Future<bool> _confirmSend({
    required String title,
    required String body,
  }) async {
    final conv = _map(_data['conversation']);
    final ok = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        scrollable: true,
        title: Text(title),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'إلى: ${textOr(conv['display_name'], 'عميل')} (${textOr(conv['wa_id'], 'رقم غير متاح')})',
              style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 10),
            Text(body,
                style: const TextStyle(
                  color: BrandColors.navy900,
                  fontSize: 14,
                  height: 1.7,
                )),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext, false),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialogContext, true),
            child: const Text('تأكيد الإرسال'),
          ),
        ],
      ),
    );
    return ok == true;
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await action();
    } catch (e) {
      _snack(_errorText(e, 'تعذّر تنفيذ الإجراء. حاول مرة أخرى.'));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// أ4: optimistic bubble lifecycle. [send] runs only after
  /// the confirm guard; bubble shows «جارٍ الإرسال» instantly,
  /// then «تم الإرسال» or «فشل — إعادة المحاولة» (retry goes
  /// through the confirm guard again). No conversation refetch.
  Future<void> _optimisticSend(
    String body,
    Future<dynamic> Function() send, {
    String success = 'تم الإرسال.',
  }) async {
    final local = <String, dynamic>{
      'id': -DateTime.now().microsecondsSinceEpoch,
      'direction': 'out',
      'body': body,
      'created_at': DateTime.now().toUtc().toIso8601String(),
      '_state': 'sending',
    };
    setState(() => _localMessages.add(local));
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scrollCtrl.hasClients) {
        _scrollCtrl.animateTo(
            _scrollCtrl.position.maxScrollExtent,
            duration: const Duration(milliseconds: 250),
            curve: Curves.easeOut);
      }
    });
    try {
      await send();
      if (!mounted) return;
      setState(() => local['_state'] = 'sent');
      hapticLight();
      _snack(success);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        local['_state'] = 'failed';
        local['_retry'] = () async {
          if (!await _confirmSend(
              title: 'تأكيد إعادة الإرسال', body: body)) {
            return;
          }
          setState(() => local['_state'] = 'sending');
          try {
            await send();
            if (mounted) {
              setState(() => local['_state'] = 'sent');
            }
          } catch (e2) {
            if (mounted) {
              setState(() => local['_state'] = 'failed');
              _snack(_errorText(
                  e2, 'تعذّر الإرسال. حاول مرة أخرى.'));
            }
          }
        };
      });
      _snack(_errorText(e, 'تعذّر الإرسال. حاول مرة أخرى.'));
    }
  }

  Future<void> _sendReply() async {
    final text = _replyCtrl.text.trim();
    if (text.isEmpty) {
      _snack('اكتب الرسالة أولًا.');
      return;
    }
    if (!await _confirmSend(title: 'تأكيد إرسال الرد', body: text)) {
      return;
    }
    _replyCtrl.clear();
    await _optimisticSend(
      text,
      () => ref
          .read(whatsappRepoProvider)
          .reply(widget.conversationId, body: text),
      success: 'تم إرسال الرد.',
    );
  }

  Future<void> _approveDraft(Map<String, dynamic> draft,
      {String? editedBody}) async {
    final text = (editedBody ?? draft['body'] ?? '').toString();
    if (!await _confirmSend(
        title: 'اعتماد وإرسال مسودة الرد', body: text)) {
      return;
    }
    setState(
        () => _hiddenDraftIds.add((draft['id'] as num).toInt()));
    await _optimisticSend(
      text,
      () => ref.read(whatsappRepoProvider).approveDraft(
            widget.conversationId,
            (draft['id'] as num).toInt(),
            editedBody: editedBody,
          ),
      success: 'تم اعتماد المسودة وإرسالها.',
    );
  }

  Future<void> _editDraft(Map<String, dynamic> draft) async {
    final ctrl =
        TextEditingController(text: (draft['body'] ?? '').toString());
    final edited = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        scrollable: true,
        title: const Text('تعديل مسودة الرد'),
        content: TextField(
          controller: ctrl,
          maxLines: 6,
          decoration: const InputDecoration(
            hintText: 'نص الرد بعد التعديل',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            onPressed: () =>
                Navigator.pop(dialogContext, ctrl.text.trim()),
            child: const Text('مراجعة وتأكيد'),
          ),
        ],
      ),
    );
    if (edited == null || edited.isEmpty) return;
    await _approveDraft(draft, editedBody: edited);
  }

  Future<void> _rejectDraft(Map<String, dynamic> draft) async {
    setState(
        () => _hiddenDraftIds.add((draft['id'] as num).toInt()));
    await _run(() async {
      await ref.read(whatsappRepoProvider).rejectDraft(
            widget.conversationId,
            (draft['id'] as num).toInt(),
          );
      _snack('تم تجاهل المسودة. لم يُرسل شيء للعميل.');
    });
  }

  Future<void> _pickTemplate() async {
    final templates = _maps(_data['templates']);
    if (templates.isEmpty) {
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          scrollable: true,
          title: const Text('لا قوالب معتمدة بعد'),
          content: const Text(
            'إرسال قالب يحتاج قالبًا معتمدًا من Meta. أنشئ '
            'القوالب أو أضف الأساسيات الجاهزة من شاشة قوالب '
            'واتساب على الويب، وبعد اعتمادها تظهر هنا.',
            style: TextStyle(height: 1.7),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: const Text('فهمت'),
            ),
          ],
        ),
      );
      return;
    }
    final picked = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      builder: (sheetContext) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
          children: [
            _title('اختر قالبًا معتمدًا',
                'القوالب المعتمدة فقط تُرسل خارج مهلة الـ24 ساعة.'),
            for (final t in templates) ...[
              ModuleCard(
                icon: Icons.description_outlined,
                title: (t['title_ar'] ?? t['name'] ?? '').toString(),
                subtitle: [
                  (t['usage_ar'] ?? '').toString(),
                  (t['body_text'] ?? '').toString(),
                ].where((s) => s.isNotEmpty).join('\n'),
                badge: (t['category_label_ar'] ?? '').toString(),
                onTap: () => Navigator.pop(sheetContext, t),
              ),
              const SizedBox(height: 10),
            ],
          ],
        ),
      ),
    );
    if (picked == null || !mounted) return;
    await _fillTemplate(picked);
  }

  Future<void> _fillTemplate(Map<String, dynamic> template) async {
    final variables = _maps(template['variables']);
    final buttons = _maps(template['buttons']);
    // MARSOUD-MOBILE-UX18-01 (item 10) — prefill the customer
    // name variable from the conversation; validation stays
    // inside the dialog so typed values are never lost.
    final conv = _map(_data['conversation']);
    final customerName = textOr(
        _map(conv['customer'])['name'] ??
            _map(conv['lead'])['client_name'] ??
            conv['display_name'],
        '');
    final ctrls = [
      for (final v in variables)
        TextEditingController(
          text: (textOr(v['label_ar'], '').contains('اسم') &&
                  customerName.isNotEmpty)
              ? customerName
              : '',
        ),
    ];
    final errors = List<String?>.filled(variables.length, null);
    final params = await showDialog<List<String>>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialog) => AlertDialog(
        scrollable: true,
        title: Text(
            (template['title_ar'] ?? template['name'] ?? '').toString()),
        content: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text((template['body_text'] ?? '').toString(),
                  style: const TextStyle(height: 1.7)),
              if (buttons.isNotEmpty) ...[
                const SizedBox(height: 10),
                Wrap(
                  spacing: 6,
                  children: [
                    for (final b in buttons)
                      _tag((b['text'] ?? '').toString(),
                          BrandColors.blue100, BrandColors.blue700),
                  ],
                ),
              ],
              for (var i = 0; i < variables.length; i++) ...[
                const SizedBox(height: 12),
                TextField(
                  controller: ctrls[i],
                  decoration: InputDecoration(
                    labelText: (variables[i]['label_ar'] ??
                            'قيمة ${i + 1}')
                        .toString(),
                    errorText: errors[i],
                  ),
                  onChanged: (_) =>
                      setDialog(() => errors[i] = null),
                ),
              ],
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('إلغاء'),
          ),
          FilledButton(
            onPressed: () {
              var valid = true;
              for (var i = 0; i < ctrls.length; i++) {
                if (ctrls[i].text.trim().isEmpty) {
                  errors[i] = 'القيمة مطلوبة.';
                  valid = false;
                }
              }
              if (!valid) {
                setDialog(() {});
                return;
              }
              Navigator.pop(dialogContext,
                  ctrls.map((c) => c.text.trim()).toList());
            },
            child: const Text('مراجعة وتأكيد'),
          ),
        ],
        ),
      ),
    );
    if (params == null || !mounted) return;
    var rendered = (template['body_text'] ?? '').toString();
    for (var i = 0; i < params.length; i++) {
      rendered = rendered.replaceAll('{{${i + 1}}}', params[i]);
    }
    if (!await _confirmSend(
        title: 'تأكيد إرسال القالب', body: rendered)) {
      return;
    }
    await _optimisticSend(
      rendered,
      () => ref.read(whatsappRepoProvider).sendTemplate(
            widget.conversationId,
            templateId: (template['id'] as num).toInt(),
            params: params,
          ),
      success: 'تم إرسال القالب.',
    );
  }

  Future<void> _pickAssignee() async {
    final members = _maps(_data['members']);
    final picked = await showModalBottomSheet<int?>(
      context: context,
      builder: (sheetContext) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
          children: [
            _title('تعيين المحادثة لموظف',
                'سيصله إشعار داخلي بالمحادثة.'),
            ModuleCard(
              icon: Icons.person_off_outlined,
              title: 'بدون تعيين',
              subtitle: 'إلغاء المسؤول الحالي',
              onTap: () => Navigator.pop(sheetContext, -1),
            ),
            const SizedBox(height: 10),
            for (final m in members) ...[
              ModuleCard(
                icon: Icons.person_outline,
                title: (m['name'] ?? '').toString(),
                subtitle: (m['email'] ?? '').toString(),
                onTap: () => Navigator.pop(
                    sheetContext, (m['id'] as num).toInt()),
              ),
              const SizedBox(height: 10),
            ],
          ],
        ),
      ),
    );
    if (picked == null) return;
    // أ4: assignee updates locally from the members list.
    final member = picked == -1
        ? null
        : members.firstWhere(
            (m) => (m['id'] as num?)?.toInt() == picked,
            orElse: () => const {});
    setState(() {
      final conv = {..._map(_data['conversation'])};
      conv['assigned_to'] = member;
      _data = {..._data, 'conversation': conv};
    });
    await _run(() async {
      await ref.read(whatsappRepoProvider).assign(
            widget.conversationId,
            picked == -1 ? null : picked,
          );
      _snack('تم تحديث المسؤول عن المحادثة.');
    });
  }

  Future<void> _addNote() async {
    final text = _noteCtrl.text.trim();
    if (text.isEmpty) {
      _snack('اكتب الملاحظة أولًا.');
      return;
    }
    final local = <String, dynamic>{
      'body': text,
      'author': {'name': 'أنت'},
      'created_at': DateTime.now().toUtc().toIso8601String(),
      '_pending': true,
    };
    setState(() => _localNotes.add(local));
    _noteCtrl.clear();
    await _run(() async {
      final result = await ref
          .read(whatsappRepoProvider)
          .addNote(widget.conversationId, text);
      if (mounted) {
        setState(() {
          local['_pending'] = result['queued'] == true;
          local['_queued'] = result['queued'] == true;
        });
      }
      _snack(result['queued'] == true
          ? 'الملاحظة في الانتظار حتى عودة الاتصال.'
          : 'تمت إضافة ملاحظة داخلية (لا تصل للعميل).');
    });
  }

  Widget _draftCard(Map<String, dynamic> draft) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          begin: Alignment.topRight,
          end: Alignment.bottomLeft,
          colors: [BrandColors.emerald50, BrandColors.blue100],
        ),
        border: Border.all(color: BrandColors.emerald100),
        borderRadius: BorderRadius.circular(18),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Row(
            children: [
              Icon(Icons.auto_awesome_outlined,
                  color: BrandColors.emerald700, size: 18),
              SizedBox(width: 7),
              Text('مسودة رد مقترحة — باعتمادك',
                  style: TextStyle(
                    color: BrandColors.emerald700,
                    fontSize: 13,
                    fontWeight: FontWeight.w800,
                  )),
            ],
          ),
          const SizedBox(height: 8),
          Text((draft['body'] ?? '').toString(),
              style: const TextStyle(
                color: BrandColors.navy900,
                fontSize: 13.5,
                height: 1.7,
              )),
          const SizedBox(height: 6),
          const Text(
            'لن يُرسل شيء قبل اعتمادك. راجع النص أو عدّله أو تجاهله.',
            style: TextStyle(
              color: BrandColors.slate500,
              fontSize: 11.5,
            ),
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: GradientButton(
                  label: 'إرسال الرد',
                  icon: Icons.send_outlined,
                  onPressed: _busy ? null : () => _approveDraft(draft),
                ),
              ),
              const SizedBox(width: 8),
              OutlinedButton(
                onPressed: _busy ? null : () => _editDraft(draft),
                child: const Text('تعديل'),
              ),
              const SizedBox(width: 8),
              OutlinedButton(
                onPressed: _busy ? null : () => _rejectDraft(draft),
                child: const Text('تجاهل'),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _bubble(Map<String, dynamic> m) {
    final out = m['direction'] == 'out';
    final body = (m['body'] ??
            m['media_caption'] ??
            m['media_filename'] ??
            '')
        .toString();
    return Align(
      alignment: out ? Alignment.centerLeft : Alignment.centerRight,
      child: Container(
        constraints: const BoxConstraints(maxWidth: 320),
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.symmetric(
            horizontal: 13, vertical: 10),
        decoration: BoxDecoration(
          color: out ? BrandColors.emerald600 : Colors.white,
          border: out
              ? null
              : Border.all(color: BrandColors.slate200),
          borderRadius: BorderRadius.circular(16),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if ((m['template_name'] ?? '').toString().isNotEmpty)
              Text('رسالة قالب معتمد',
                  style: TextStyle(
                    color: out ? Colors.white70 : BrandColors.slate400,
                    fontSize: 10.5,
                    fontWeight: FontWeight.w700,
                  )),
            Text(
              body.isEmpty
                  ? 'رسالة ${enumLabelAr(m['msg_type'], 'وسائط')}'
                  : body,
              style: TextStyle(
                color: out ? Colors.white : BrandColors.navy900,
                fontSize: 13.5,
                height: 1.6,
              ),
            ),
            if ((m['button_title'] ?? '').toString().isNotEmpty)
              Text('زر: ${textOr(m['button_title'])}',
                  style: TextStyle(
                    color: out ? Colors.white70 : BrandColors.slate500,
                    fontSize: 11,
                  )),
            const SizedBox(height: 4),
            Text(
              m['_state'] == 'sending'
                  ? 'جارٍ الإرسال…'
                  : m['_state'] == 'failed'
                      ? 'فشل الإرسال'
                      : m['_state'] == 'sent'
                          ? 'تم الإرسال · ${_when(m['created_at'])}'
                          : '${_when(m['created_at'])}'
                              '${out ? ' · ${(m['status_label_ar'] ?? '').toString()}' : ''}',
              style: TextStyle(
                color: out ? Colors.white70 : BrandColors.slate400,
                fontSize: 10.5,
              ),
            ),
            if (m['_state'] == 'failed' && m['_retry'] is Function)
              TextButton.icon(
                onPressed: () => (m['_retry'] as Function)(),
                icon: const Icon(Icons.refresh,
                    size: 16, color: Colors.white),
                label: const Text('إعادة المحاولة',
                    style: TextStyle(
                        color: Colors.white,
                        fontWeight: FontWeight.w800)),
              ),
            if ((m['error_message'] ?? '').toString().isNotEmpty)
              const Text('تعذّر تسليم هذه الرسالة. راجع ربط الرقم أو أعد المحاولة.',
                  style: const TextStyle(
                    color: BrandColors.red700,
                    fontSize: 11,
                  )),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && !_hasData) {
      return const SkeletonList(rows: 5);
    }
    if (_error != null && !_hasData) {
      return ListView(
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
        children: [
          _title('المحادثة', 'تعذّر تحميل المحادثة.'),
          SectionCard(
            icon: Icons.lock_outline,
            title: 'المحادثة غير متاحة',
            subtitle: _error is ApiException &&
                    (_error as ApiException).status == 403
                ? 'صلاحيتك أو باقة شركتك لا تشمل واتساب الأعمال.'
                : _errorText(_error,
                    'قد تكون المحادثة مسندة لموظف آخر أو خارج شركتك.'),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                ModuleCard(
                  icon: Icons.chat_bubble_outline,
                  title: 'كل المحادثات',
                  subtitle: 'العودة إلى صندوق واتساب',
                  onTap: () => context.go('/whatsapp'),
                ),
                RetryButton(onRetry: _load),
              ],
            ),
          ),
                  ],
      );
    }
    final conv = _map(_data['conversation']);
    final window = _map(conv['window']);
    final windowOpen = window['open'] == true;
    final canReply = _data['can_reply'] == true;
    final integration = _map(_data['integration']);
    final serverMessages = _maps(_data['messages']);
    final messages = [
      ...serverMessages,
      for (final m in _localMessages)
        if (!(m['_state'] == 'sent' &&
            serverMessages.any((x) =>
                x['direction'] == 'out' &&
                '${x['body']}' == '${m['body']}')))
          m,
    ];
    final serverNotes = _maps(_data['notes']);
    final notes = [
      ...serverNotes,
      for (final n in _localNotes)
        if (!serverNotes.any((x) => '${x['body']}' == '${n['body']}'))
          n,
    ];
    final drafts = _maps(_data['ai_drafts'])
        .where((d) =>
            d['status'] == 'draft' &&
            !_hiddenDraftIds.contains((d['id'] as num?)?.toInt()))
        .toList();
    final lead = _map(conv['lead']);
    final customer = _map(conv['customer']);
    final assignee = _map(conv['assigned_to']);
    return Column(
      children: [
        RefreshingBar(visible: _loading && _hasData),
        Expanded(
          child: RefreshIndicator(
            onRefresh: _load,
            child: ListView(
              controller: _scrollCtrl,
              key: PageStorageKey(
                  'whatsapp-conv-${widget.conversationId}'),
              padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
              children: [
          _title(
            textOr(conv['display_name'], 'محادثة واتساب'),
            '${textOr(conv['wa_id'], 'رقم غير متاح')} · ${textOr(conv['status_label_ar'], 'حالة المحادثة')}'
            '${assignee.isNotEmpty ? ' · مع ${textOr(assignee['name'], 'مسؤول')}' : ''}',
          ),
          if (lead.isNotEmpty || customer.isNotEmpty) ...[
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                if (customer.isNotEmpty)
                  InkWell(
                    onTap: () =>
                        context.push('/customers/${customer['id']}'),
                    borderRadius: BorderRadius.circular(999),
                    child: _tag(
                        'عميل: ${(customer['name'] ?? '').toString()}',
                        BrandColors.blue100,
                        BrandColors.blue700),
                  ),
                if (lead.isNotEmpty)
                  InkWell(
                    onTap: () => context.push('/leads/${lead['id']}'),
                    borderRadius: BorderRadius.circular(999),
                    child: _tag(
                        'عميل محتمل: ${(lead['name'] ?? '').toString()}',
                        BrandColors.emerald100,
                        BrandColors.emerald700),
                  ),
              ],
            ),
            const SizedBox(height: 12),
          ],
          SectionCard(
            icon: windowOpen
                ? Icons.schedule_outlined
                : Icons.timer_off_outlined,
            title: windowOpen
                ? 'مهلة الرد الحر مفتوحة'
                : 'مهلة الرد الحر منتهية',
            subtitle: (window['label_ar'] ?? '').toString(),
            child: const SizedBox.shrink(),
          ),
          if (conv['opted_out'] == true ||
              conv['is_blocked'] == true) ...[
            const SizedBox(height: 10),
            SectionCard(
              icon: Icons.block_outlined,
              title: conv['opted_out'] == true
                  ? 'العميل طلب إيقاف الرسائل'
                  : 'هذا الرقم محظور عندك',
              subtitle: 'لن يقبل النظام إرسال رسائل لهذا الرقم '
                  'حتى يتغير وضعه.',
              child: const SizedBox.shrink(),
            ),
          ],
          if (integration['ready'] != true) ...[
            const SizedBox(height: 10),
            ModuleCard(
              icon: Icons.link_off_outlined,
              title: 'رقم واتساب غير مربوط بعد',
              subtitle: (integration['label_ar'] ?? '').toString(),
              onTap: () => context.go('/module/settings'),
            ),
          ],
          for (final draft in drafts) ...[
            const SizedBox(height: 12),
            _draftCard(draft),
          ],
          const SizedBox(height: 16),
          if (messages.isEmpty)
            SectionCard(
              icon: Icons.chat_bubble_outline,
              title: 'لا رسائل في هذه المحادثة بعد',
              subtitle: 'ابدأ بقالب معتمد، وبعد رد العميل تُفتح '
                  'مهلة الرد الحر 24 ساعة.',
              child: ModuleCard(
                icon: Icons.description_outlined,
                title: 'إرسال قالب معتمد',
                subtitle: 'اختر قالبًا واملأ قيمه',
                onTap: canReply && !_busy ? _pickTemplate : () {},
              ),
            )
          else
            for (final m in messages) _bubble(m),
          const SizedBox(height: 18),
          ModuleCard(
            icon: Icons.assignment_ind_outlined,
            title: 'المسؤول عن المحادثة',
            subtitle: assignee.isNotEmpty
                ? (assignee['name'] ?? '').toString()
                : 'غير مسندة لأحد بعد — اضغط للتعيين',
            onTap: canReply && !_busy ? _pickAssignee : () {},
          ),
          const SizedBox(height: 18),
          const Text('ملاحظات داخلية',
              style: TextStyle(
                color: BrandColors.navy900,
                fontSize: 15,
                fontWeight: FontWeight.w800,
              )),
          const SizedBox(height: 4),
          const Text('للفريق فقط — لا تصل للعميل أبدًا.',
              style: TextStyle(
                color: BrandColors.slate500,
                fontSize: 12,
              )),
          const SizedBox(height: 10),
          if (notes.isEmpty)
            const Text('لا ملاحظات داخلية بعد.',
                style: TextStyle(color: BrandColors.slate500))
          else
            for (final n in notes) ...[
              SectionCard(
                icon: Icons.sticky_note_2_outlined,
                title:
                    (_map(n['author'])['name'] ?? 'موظف').toString(),
                subtitle: n['_queued'] == true
                        ? 'في الانتظار حتى عودة الاتصال'
                        : n['_pending'] == true
                            ? 'جارٍ الحفظ…'
                            : _when(n['created_at']),
                child: Text((n['body'] ?? '').toString(),
                    style: const TextStyle(height: 1.7)),
              ),
              const SizedBox(height: 8),
            ],
          if (canReply) ...[
            const SizedBox(height: 6),
            TextField(
              controller: _noteCtrl,
              maxLines: 2,
              decoration: const InputDecoration(
                hintText: 'أضف ملاحظة داخلية للفريق…',
              ),
            ),
            const SizedBox(height: 10),
            OutlinedButton.icon(
              onPressed: _busy ? null : _addNote,
              icon: const Icon(Icons.note_add_outlined),
              label: const Text('إضافة ملاحظة داخلية'),
            ),
          ],
              ],
            ),
          ),
        ),
        _composer(canReply: canReply, windowOpen: windowOpen),
      ],
    );
  }
}
