// MARSOUD-MOBILE-AGENTS-01 — the three distinct Marsoud agents
// (batch 5), never conflated: فهيم أفندي the accountant,
// عبدالغفور البرعي the analyst (read-only), ابن الشركة the
// guide who knows Marsoud screens and company setup. Approved
// prototype identity: emerald/navy, Cairo, Material icons only
// (no emoji), every card clickable. Proposed financial/external
// actions render as confirm/cancel cards and execute only after
// an explicit confirmation dialog (server enforces agent.write,
// the daily write cap and 24h expiry). The floating «ابن الشركة»
// button can be hidden with × and restored from his own screen —
// the same per-user server preference as web.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme.dart';
import '../../data/agents_repository.dart';
import '../../data/api_client.dart';
import '../../data/realtime_surfaces.dart';
import '../../utils/format.dart';
import '../../widgets/section_card.dart';
import '../../widgets/ux_helpers.dart';

Map<String, dynamic> _map(Object? v) =>
    (v as Map?)?.cast<String, dynamic>() ?? const {};

List<Map<String, dynamic>> _maps(Object? v) =>
    ((v as List?) ?? const []).cast<Map<String, dynamic>>();

Color _agentColor(String key) {
  switch (key) {
    case 'accountant':
      return BrandColors.navy900;
    case 'insights':
      return BrandColors.blue600;
    default:
      return BrandColors.emerald600;
  }
}

IconData _agentIcon(String key) {
  switch (key) {
    case 'accountant':
      return Icons.receipt_long_outlined;
    case 'insights':
      return Icons.bar_chart_outlined;
    default:
      return Icons.explore_outlined;
  }
}

String _agentLetter(String key) {
  switch (key) {
    case 'accountant':
      return 'ف';
    case 'insights':
      return 'ع';
    default:
      return 'ا';
  }
}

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

Widget _chip(String text, Color bg, Color fg) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(text,
          style: TextStyle(
              color: fg, fontSize: 10.5, fontWeight: FontWeight.w800)),
    );

// MARSOUD-MOBILE-UX18-01 (item 12) — AI quota as a plain
// percentage with a progress bar, no raw token counts.
double? _quotaFraction(Map<String, dynamic> quota) {
  if (quota['unlimited'] == true) return null;
  final used = (quota['used_tokens'] as num?)?.toDouble() ?? 0;
  final limit = (quota['limit_tokens'] as num?)?.toDouble() ?? 0;
  if (limit <= 0) return null;
  return (used / limit).clamp(0, 1).toDouble();
}

String _quotaText(Map<String, dynamic> quota) {
  if (quota['unlimited'] == true) {
    return 'حصة الذكاء هذا الشهر: بلا حد في باقتك';
  }
  final frac = _quotaFraction(quota);
  if (quota['exhausted'] == true) {
    return 'حصة الذكاء هذا الشهر انتهت — '
        'تتجدد مع الشهر الجديد أو بترقية الباقة.';
  }
  if (frac == null) return 'حصة الذكاء هذا الشهر متاحة';
  return 'استخدمت ${(frac * 100).round()}% من حصة الذكاء هذا الشهر';
}

Widget _quotaBar(Map<String, dynamic> quota,
    {bool onDark = false}) {
  final frac = _quotaFraction(quota);
  if (frac == null) return const SizedBox.shrink();
  return Padding(
    padding: const EdgeInsets.only(top: 8),
    child: ClipRRect(
      borderRadius: BorderRadius.circular(99),
      child: LinearProgressIndicator(
        value: frac,
        minHeight: 7,
        backgroundColor:
            onDark ? Colors.white24 : BrandColors.slate100,
        color: frac >= 0.9
            ? BrandColors.red500
            : frac >= 0.7
                ? BrandColors.amber700
                : BrandColors.emerald500,
      ),
    ),
  );
}

// ─── Agents list ─────────────────────────────────────────────────
class AgentsScreen extends ConsumerStatefulWidget {
  const AgentsScreen({super.key});
  @override
  ConsumerState<AgentsScreen> createState() => _AgentsState();
}

class _AgentsState extends ConsumerState<AgentsScreen> {
  bool _loading = true;
  Object? _error;
  Map<String, dynamic> _data = const {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await ref.read(agentsRepoProvider).agents();
      if (!mounted) return;
      setState(() {
        _data = data;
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

  Future<void> _setFabHidden(bool hidden) async {
    try {
      await ref.read(agentsRepoProvider).guideFabPreference(hidden);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(hidden
              ? 'أخفينا زر «ابن الشركة» العائم. ترجّعه من هنا في أي وقت.'
              : 'رجع زر «ابن الشركة» العائم.')));
      _load();
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تعذّر حفظ التفضيل، حاول مرة أخرى.')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final agents = _maps(_data['agents']);
    final quota = _map(_data['quota']);
    final guideMatches =
        agents.where((a) => a['key'] == 'guide').toList();
    final guide = guideMatches.isEmpty ? null : guideMatches.first;
    final fabHidden = guide?['fab_hidden'] == true;
    final guideAllowed = guide?['allowed'] == true;
    return Scaffold(
      backgroundColor: Colors.transparent,
      floatingActionButton: (guideAllowed && !fabHidden)
          ? Stack(
              clipBehavior: Clip.none,
              children: [
                FloatingActionButton.extended(
                  onPressed: () => context.go('/agents/guide'),
                  icon: const Icon(Icons.explore_outlined),
                  label: const Text('ابن الشركة'),
                ),
                PositionedDirectional(
                  top: -8,
                  end: -8,
                  child: Material(
                    color: Colors.white,
                    shape: const CircleBorder(
                        side: BorderSide(color: BrandColors.slate200)),
                    child: InkWell(
                      customBorder: const CircleBorder(),
                      onTap: () => _setFabHidden(true),
                      child: const Padding(
                        padding: EdgeInsets.all(4),
                        child: Icon(Icons.close,
                            size: 14, color: BrandColors.slate500),
                      ),
                    ),
                  ),
                ),
              ],
            )
          : null,
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          padding: const EdgeInsets.fromLTRB(14, 14, 14, 28),
          children: [
            _title('مساعدوك في مرصود',
                'ثلاثة وكلاء متميزون: محاسبك، ومحللك، ودليلك في النظام. '
                'تظهر إتاحة كل واحد حسب صلاحيتك وباقة شركتك.'),
            if (_loading)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 36),
                child: Center(child: CircularProgressIndicator()),
              )
            else if (_error != null)
              SectionCard(
                icon: Icons.lock_outline,
                title: 'تعذّر تحميل الوكلاء',
                subtitle:
                    'إن استمرت المشكلة فقد لا تشمل صلاحيتك '
                    'أو باقتك وكلاء الذكاء.',
                child: RetryButton(onRetry: _load),
              )
            else ...[
              Container(
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  gradient: const LinearGradient(
                    colors: [BrandColors.navy900, BrandColors.navy700],
                  ),
                  borderRadius: BorderRadius.circular(20),
                ),
                child: Row(
                  children: [
                    const Icon(Icons.smart_toy_outlined,
                        color: Colors.white, size: 30),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text('وكلاء شركتك الثلاثة',
                              style: TextStyle(
                                color: Colors.white,
                                fontSize: 17,
                                fontWeight: FontWeight.w900,
                              )),
                          Text(_quotaText(quota),
                              style: const TextStyle(
                                color: Colors.white70,
                                fontSize: 12,
                                height: 1.6,
                              )),
                          _quotaBar(quota, onDark: true),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 14),
              if (quota['exhausted'] == true) ...[
                const SectionCard(
                  icon: Icons.hourglass_empty_outlined,
                  title: 'حصة الذكاء انتهت هذا الشهر',
                  subtitle:
                      'المحادثات السابقة متاحة للقراءة، وإرسال رسائل '
                      'جديدة يتوقف حتى تتجدد الحصة أو تُرقّى الباقة '
                      'من مدير الشركة.',
                  child: SizedBox.shrink(),
                ),
                const SizedBox(height: 14),
              ],
              if (fabHidden && guideAllowed) ...[
                SectionCard(
                  icon: Icons.explore_outlined,
                  title: 'زر «ابن الشركة» العائم مخفي',
                  subtitle:
                      'أخفيته من قبل — تقدر ترجّعه من هنا، وهو نفس '
                      'التفضيل المحفوظ على الويب.',
                  child: Align(
                    alignment: AlignmentDirectional.centerStart,
                    child: FilledButton.icon(
                      onPressed: () => _setFabHidden(false),
                      icon: const Icon(Icons.visibility_outlined),
                      label: const Text('إظهار زر «ابن الشركة» العائم'),
                    ),
                  ),
                ),
                const SizedBox(height: 14),
              ],
              for (final agent in agents) ...[
                _agentCard(context, agent),
                const SizedBox(height: 10),
              ],
            ],
                      ],
        ),
      ),
    );
  }

  Widget _agentCard(BuildContext context, Map<String, dynamic> agent) {
    final key = (agent['key'] ?? '').toString();
    final allowed = agent['allowed'] == true;
    final pending = (agent['pending_proposals'] as num?)?.toInt() ?? 0;
    final quota = _map(agent['quota']);
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(18),
      child: InkWell(
        borderRadius: BorderRadius.circular(18),
        onTap: () => context.go('/agents/$key'),
        child: Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: BrandColors.slate200),
          ),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                width: 46,
                height: 46,
                decoration: BoxDecoration(
                  color: _agentColor(key),
                  borderRadius: BorderRadius.circular(15),
                ),
                alignment: Alignment.center,
                child: Text(_agentLetter(key),
                    style: const TextStyle(
                        color: Colors.white,
                        fontSize: 18,
                        fontWeight: FontWeight.w900)),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('${agent['name_ar']} · ${agent['role_ar']}',
                        style: const TextStyle(
                            color: BrandColors.navy900,
                            fontSize: 14.5,
                            fontWeight: FontWeight.w900)),
                    const SizedBox(height: 3),
                    Text((agent['description_ar'] ?? '').toString(),
                        style: const TextStyle(
                            color: BrandColors.slate500,
                            fontSize: 12,
                            height: 1.6)),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        if (!allowed)
                          _chip('غير متاح لصلاحيتك أو باقتك',
                              BrandColors.red50, BrandColors.red700)
                        else if (quota['exhausted'] == true)
                          _chip('الحصة منتهية هذا الشهر',
                              BrandColors.amber50, BrandColors.amber700)
                        else
                          _chip('متاح الآن', BrandColors.emerald100,
                              BrandColors.emerald700),
                        if (agent['read_only'] == true)
                          _chip('قراءة وتحليل فقط', BrandColors.blue100,
                              BrandColors.blue700),
                        if (pending > 0)
                          _chip('$pending اقتراح بانتظار تأكيدك',
                              BrandColors.amber50, BrandColors.amber700),
                        if (((agent['conversations_count'] as num?)
                                    ?.toInt() ??
                                0) >
                            0)
                          _chip(
                              '${agent['conversations_count']} محادثة سابقة',
                              BrandColors.slate100,
                              BrandColors.slate700),
                      ],
                    ),
                  ],
                ),
              ),
              const Icon(Icons.chevron_left,
                  color: BrandColors.slate400),
            ],
          ),
        ),
      ),
    );
  }
}

// ─── Chat with one agent ─────────────────────────────────────────
class AgentChatScreen extends ConsumerStatefulWidget {
  final String agentKey;
  const AgentChatScreen({super.key, required this.agentKey});
  @override
  ConsumerState<AgentChatScreen> createState() => _AgentChatState();
}

class _AgentChatState extends ConsumerState<AgentChatScreen> {
  final _input = TextEditingController();
  final _scroll = ScrollController();
  bool _loading = true;
  bool _sending = false;
  // Item 17 — staged progress instead of a bare spinner for
  // up to ~2 minutes: honest «what he is doing» steps.
  int _stage = 0;
  Timer? _stageTimer;
  Object? _error;
  Map<String, dynamic> _agent = const {};
  List<Map<String, dynamic>> _conversations = const [];
  List<Map<String, dynamic>> _messages = const [];
  List<Map<String, dynamic>> _proposals = const [];
  String? _conversationId;

  String get _key => widget.agentKey;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _stageTimer?.cancel();
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  List<String> get _stages => switch (_key) {
        'accountant' => const [
            'فهيم أفندي يقرأ سؤالك…',
            'يراجع فواتيرك وحساباتك…',
            'يتحقق من الأرقام…',
            'يجهّز الرد…',
          ],
        'insights' => const [
            'عبدالغفور البرعي يقرأ سؤالك…',
            'يحلّل أرقام شركتك…',
            'يقارن الفترات…',
            'يجهّز الخلاصة…',
          ],
        _ => const [
            'ابن الشركة يقرأ سؤالك…',
            'يبحث في شاشات مرصود…',
            'يراجع إعداد شركتك…',
            'يجهّز الرد…',
          ],
      };

  void _startStages() {
    _stage = 0;
    _stageTimer?.cancel();
    _stageTimer =
        Timer.periodic(const Duration(seconds: 4), (_) {
      if (!mounted) return;
      if (_stage < _stages.length - 1) {
        setState(() => _stage++);
      }
    });
  }

  void _stopStages() {
    _stageTimer?.cancel();
    _stageTimer = null;
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data =
          await ref.read(agentsRepoProvider).conversations(_key);
      if (!mounted) return;
      // ب3 — latest messages ride along; fall back to the
      // detail request only against an older server.
      final latest = _map(data['latest']);
      setState(() {
        _agent = _map(data['agent']);
        _conversations = _maps(data['conversations']);
        _proposals = _maps(data['pending_proposals']);
        if (latest.isNotEmpty && _conversationId == null) {
          _conversationId =
              _map(latest['conversation'])['id']?.toString();
          _messages = _maps(latest['messages']);
        }
        _loading = false;
      });
      if (latest.isNotEmpty) {
        _scrollToEnd();
      } else if (_conversations.isNotEmpty &&
          _conversationId == null) {
        await _openConversation(
            _conversations.first['id'].toString());
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  Future<void> _openConversation(String id) async {
    try {
      final data =
          await ref.read(agentsRepoProvider).conversation(_key, id);
      if (!mounted) return;
      setState(() {
        _conversationId = id;
        _agent = _map(data['agent']);
        _messages = _maps(data['messages']);
        _proposals = _maps(data['pending_proposals']);
      });
      _scrollToEnd();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تعذّر فتح المحادثة، حاول مرة أخرى.')));
    }
  }

  void _newConversation() {
    setState(() {
      _conversationId = null;
      _messages = const [];
    });
  }

  void _scrollToEnd() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(_scroll.position.maxScrollExtent,
            duration: const Duration(milliseconds: 250),
            curve: Curves.easeOut);
      }
    });
  }

  Future<void> _send([String? preset]) async {
    final text = (preset ?? _input.text).trim();
    if (text.isEmpty || _sending) return;
    setState(() {
      _sending = true;
      _messages = [
        ..._messages,
        {'role': 'user', 'content': text, 'screen_links': const []},
      ];
    });
    _startStages();
    _input.clear();
    _scrollToEnd();
    try {
      final data = await ref.read(agentsRepoProvider).chat(
            _key,
            text,
            conversationId: _conversationId,
            currentPath: '/agents/$_key',
          );
      if (!mounted) return;
      _stopStages();
      setState(() {
        _conversationId =
            _map(data['conversation'])['id']?.toString();
        _messages = [..._messages, _map(data['message'])];
        _proposals = _maps(data['pending_proposals']);
        _sending = false;
      });
      _scrollToEnd();
    } on ApiException catch (e) {
      if (!mounted) return;
      _stopStages();
      _markLastFailed(text);
      setState(() => _sending = false);
      final message = e.status == 429
          ? 'حصة الذكاء انتهت هذا الشهر — تتجدد مع الشهر '
              'الجديد أو بترقية الباقة من مدير الشركة.'
          : e.userMessage;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
    } catch (_) {
      if (!mounted) return;
      _stopStages();
      _markLastFailed(text);
      setState(() => _sending = false);
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تعذّر إرسال الرسالة، حاول مرة أخرى.')));
    }
  }

  // Item 17 — a failed message stays visible AS failed with
  // tap-to-retry, never pretending it was sent.
  void _markLastFailed(String text) {
    final msgs = [..._messages];
    for (var i = msgs.length - 1; i >= 0; i--) {
      if (msgs[i]['role'] == 'user' &&
          msgs[i]['content'] == text &&
          msgs[i]['failed'] != true) {
        msgs[i] = {...msgs[i], 'failed': true};
        break;
      }
    }
    setState(() => _messages = msgs);
  }

  void _retryFailed(Map<String, dynamic> m) {
    if (_sending) return;
    setState(() {
      _messages = _messages.where((x) => x != m).toList();
    });
    _send((m['content'] ?? '').toString());
  }

  Future<void> _confirmProposal(Map<String, dynamic> proposal) async {
    final summary = textOr(proposal['summary_ar'], '');
    final amount = textOr(proposal['amount_readable'], '');
    final details = _maps(proposal['details']);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        scrollable: true,
        title: Text(textOr(
            proposal['tool_label_ar'], 'تأكيد تنفيذ الاقتراح')),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (summary.isNotEmpty)
              Text(summary, style: const TextStyle(height: 1.7)),
            if (details.isNotEmpty) ...[
              const SizedBox(height: 12),
              for (final d in details)
                Padding(
                  padding: const EdgeInsets.only(bottom: 7),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      SizedBox(
                        width: 92,
                        child: Text(textOr(d['label'], 'تفاصيل'),
                            style: const TextStyle(
                                color: BrandColors.slate500,
                                fontSize: 12,
                                fontWeight: FontWeight.w700)),
                      ),
                      Expanded(
                        child: Text(textOr(d['value']),
                            style: const TextStyle(
                                color: BrandColors.navy900,
                                fontSize: 12.5,
                                height: 1.55,
                                fontWeight: FontWeight.w600)),
                      ),
                    ],
                  ),
                ),
            ],
            if (amount.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text('المبلغ: $amount',
                  style: const TextStyle(
                      fontWeight: FontWeight.w800,
                      color: BrandColors.navy900)),
            ],
            const SizedBox(height: 12),
            const Text(
              'لن يُنفَّذ شيء قبل تأكيدك هنا، وبعد التأكيد تُسجَّل '
              'العملية باسمك في سجل التدقيق.',
              style: TextStyle(
                  color: BrandColors.slate500, height: 1.65),
            ),
          ],
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('إلغاء')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('تأكيد ونفّذ')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await ref
          .read(agentsRepoProvider)
          .executeProposal(_key, proposal['id'].toString());
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تم تنفيذ الاقتراح بنجاح.')));
      // Item 17 — local update, no two reload round-trips.
      setState(() {
        _proposals = _proposals
            .where((x) => '${x['id']}' != '${proposal['id']}')
            .toList();
      });
      // أ6 — executed proposal invalidates the surfaces it
      // touched (server-declared), so lists/badges are fresh
      // when the user navigates there.
      final surfaces = ((proposal['surfaces'] as List?) ?? const [])
          .map((e) => e.toString())
          .toList();
      bumpSurfaces(
        surfaces.isEmpty
            ? [Surfaces.tasks, Surfaces.myDay, Surfaces.badges]
            : surfaces,
        detail: {'agent_proposal': proposal['tool']},
      );
    } on ApiException catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(e.userMessage)));
    }
  }

  Future<void> _cancelProposal(Map<String, dynamic> proposal) async {
    try {
      await ref
          .read(agentsRepoProvider)
          .cancelProposal(_key, proposal['id'].toString());
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('أُلغي الاقتراح.')));
      setState(() {
        _proposals = _proposals
            .where((x) => '${x['id']}' != '${proposal['id']}')
            .toList();
      });
      bumpSurfaces([Surfaces.agents, Surfaces.badges]);
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('تعذّر إلغاء الاقتراح، حاول مرة أخرى.')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final name = (_agent['name_ar'] ?? 'الوكيل').toString();
    final role = (_agent['role_ar'] ?? '').toString();
    final quota = _map(_agent['quota']);
    final denied = _error is ApiException &&
        (_error as ApiException).status == 403;
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 14, 14, 0),
            child: Row(
              children: [
                Container(
                  width: 44,
                  height: 44,
                  decoration: BoxDecoration(
                    color: _agentColor(_key),
                    borderRadius: BorderRadius.circular(14),
                  ),
                  alignment: Alignment.center,
                  child: Text(_agentLetter(_key),
                      style: const TextStyle(
                          color: Colors.white,
                          fontSize: 17,
                          fontWeight: FontWeight.w900)),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('$name · $role',
                          style: const TextStyle(
                              color: BrandColors.navy900,
                              fontSize: 16,
                              fontWeight: FontWeight.w900)),
                      Text(
                          (_agent['description_ar'] ?? '')
                              .toString(),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                              color: BrandColors.slate500,
                              fontSize: 11.5,
                              height: 1.5)),
                    ],
                  ),
                ),
                IconButton(
                  tooltip: 'محادثة جديدة',
                  onPressed: denied ? null : _newConversation,
                  icon: const Icon(Icons.add_comment_outlined),
                ),
                if (_conversations.isNotEmpty)
                  PopupMenuButton<String>(
                    tooltip: 'محادثات سابقة',
                    icon: const Icon(Icons.history_outlined),
                    onSelected: _openConversation,
                    itemBuilder: (_) => [
                      for (final c in _conversations)
                        PopupMenuItem(
                          value: c['id'].toString(),
                          child: Text(
                              (c['title'] ?? 'محادثة').toString(),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis),
                        ),
                    ],
                  ),
              ],
            ),
          ),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : denied
                    ? ListView(
                        padding:
                            const EdgeInsets.fromLTRB(14, 14, 14, 28),
                        children: [
                          SectionCard(
                            icon: Icons.lock_outline,
                            title: '$name غير متاح لحسابك الآن',
                            subtitle:
                                'صلاحيتك أو باقة شركتك لا تشمل هذا '
                                'الوكيل. اطلب تفعيله من مدير الشركة، '
                                'وبقية الوكلاء المتاحين لك في قائمة '
                                'الوكلاء.',
                            child: Align(
                              alignment:
                                  AlignmentDirectional.centerStart,
                              child: FilledButton.icon(
                                onPressed: () =>
                                    context.go('/agents'),
                                icon: const Icon(
                                    Icons.smart_toy_outlined),
                                label:
                                    const Text('كل الوكلاء'),
                              ),
                            ),
                          ),
                                                  ],
                      )
                    : ListView(
                        controller: _scroll,
                        padding:
                            const EdgeInsets.fromLTRB(14, 14, 14, 20),
                        children: [
                          if (quota['exhausted'] == true) ...[
                            const SectionCard(
                              icon: Icons.hourglass_empty_outlined,
                              title: 'حصة الذكاء انتهت هذا الشهر',
                              subtitle:
                                  'تقدر تقرأ محادثاتك السابقة، '
                                  'وإرسال رسائل جديدة يتوقف حتى '
                                  'تتجدد الحصة أو تُرقّى الباقة.',
                              child: SizedBox.shrink(),
                            ),
                            const SizedBox(height: 12),
                          ],
                          if (_messages.isEmpty) ...[
                            SectionCard(
                              icon: _agentIcon(_key),
                              title: 'ابدأ محادثة مع $name',
                              subtitle:
                                  'اكتب سؤالك بالعربي، أو اختر '
                                  'اقتراحًا جاهزًا من تحت. '
                                  '${_key == 'insights' ? 'البرعي يقرأ ويحلّل فقط ولا ينفّذ عمليات.' : 'أي عملية يقترحها لا تُنفَّذ إلا بتأكيدك الصريح.'}',
                              child: Wrap(
                                spacing: 8,
                                runSpacing: 8,
                                children: [
                                  for (final s in ((_agent[
                                              'suggestions'] as List?) ??
                                          const []))
                                    ActionChip(
                                      label: Text(s.toString()),
                                      onPressed: _sending
                                          ? null
                                          : () => _send(s.toString()),
                                    ),
                                ],
                              ),
                            ),
                            const SizedBox(height: 12),
                          ],
                          for (final m in _messages) ...[
                            _bubble(m),
                            const SizedBox(height: 10),
                          ],
                          if (_sending)
                            Padding(
                              padding: const EdgeInsets.symmetric(
                                  vertical: 8),
                              child: Column(
                                crossAxisAlignment:
                                    CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      const SizedBox(
                                        width: 18,
                                        height: 18,
                                        child:
                                            CircularProgressIndicator(
                                                strokeWidth: 2),
                                      ),
                                      const SizedBox(width: 10),
                                      Expanded(
                                        child: AnimatedSwitcher(
                                          duration: const Duration(
                                              milliseconds: 300),
                                          child: Text(
                                            _stages[_stage],
                                            key: ValueKey(_stage),
                                            style: const TextStyle(
                                                color: BrandColors
                                                    .slate500,
                                                fontSize: 12.5,
                                                fontWeight:
                                                    FontWeight.w700),
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 8),
                                  ClipRRect(
                                    borderRadius:
                                        BorderRadius.circular(99),
                                    child: LinearProgressIndicator(
                                      value: (_stage + 1) /
                                          _stages.length,
                                      minHeight: 5,
                                      color:
                                          BrandColors.emerald600,
                                      backgroundColor:
                                          BrandColors.emerald50,
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  const Text(
                                    'الردود العميقة قد تأخذ دقيقة — '
                                    'تقدر تسيب الشاشة وترجع.',
                                    style: TextStyle(
                                        color: BrandColors.slate400,
                                        fontSize: 11),
                                  ),
                                ],
                              ),
                            ),
                          for (final p in _proposals) ...[
                            _proposalCard(p),
                            const SizedBox(height: 10),
                          ],
                                                  ],
                      ),
          ),
          if (!denied)
            SafeArea(
              top: false,
              child: Padding(
                padding: const EdgeInsets.fromLTRB(14, 8, 14, 12),
                child: Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _input,
                        minLines: 1,
                        maxLines: 4,
                        textInputAction: TextInputAction.send,
                        onSubmitted: (_) => _send(),
                        decoration: InputDecoration(
                          hintText: 'اسأل $name...',
                          prefixIcon: Icon(_agentIcon(_key)),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    FilledButton.icon(
                      onPressed: _sending ? null : () => _send(),
                      icon: const Icon(Icons.send_outlined),
                      label: const Text('إرسال'),
                    ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _bubble(Map<String, dynamic> m) {
    final mine = m['role'] == 'user';
    final failed = m['failed'] == true;
    final links = _maps(m['screen_links']);
    return Align(
      alignment:
          mine ? AlignmentDirectional.centerEnd : AlignmentDirectional.centerStart,
      child: Container(
        constraints: BoxConstraints(
            maxWidth: MediaQuery.of(context).size.width * 0.85),
        padding: const EdgeInsets.all(13),
        decoration: BoxDecoration(
          color: failed
              ? BrandColors.red50
              : mine
                  ? BrandColors.emerald600
                  : Colors.white,
          borderRadius: BorderRadius.circular(18),
          border: failed
              ? Border.all(
                  color: BrandColors.red700.withValues(alpha: 0.4))
              : mine
                  ? null
                  : Border.all(color: BrandColors.slate200),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SelectableText(
              textOr(m['content'], ''),
              style: TextStyle(
                color: failed
                    ? BrandColors.slate900
                    : mine
                        ? Colors.white
                        : BrandColors.slate900,
                fontSize: 13.5,
                height: 1.7,
              ),
            ),
            if (failed) ...[
              const SizedBox(height: 8),
              InkWell(
                onTap: () => _retryFailed(m),
                borderRadius: BorderRadius.circular(8),
                child: const Padding(
                  padding: EdgeInsets.symmetric(vertical: 4),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(Icons.error_outline,
                          size: 16, color: BrandColors.red700),
                      SizedBox(width: 6),
                      Text('لم تُرسل — اضغط للإعادة',
                          style: TextStyle(
                            color: BrandColors.red700,
                            fontSize: 12,
                            fontWeight: FontWeight.w800,
                          )),
                    ],
                  ),
                ),
              ),
            ],
            if (links.isNotEmpty) ...[
              const SizedBox(height: 10),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final link in links)
                    if (link['mobile_route'] != null)
                      ActionChip(
                        avatar: const Icon(Icons.open_in_new,
                            size: 15, color: BrandColors.emerald700),
                        label: Text(
                            textOr(link['label_ar'], 'فتح الشاشة')),
                        onPressed: () => context
                            .go(link['mobile_route'].toString()),
                      )
                    else
                      Chip(
                        avatar: const Icon(Icons.language_outlined,
                            size: 15, color: BrandColors.slate500),
                        label: Text(
                            '${textOr(link['label_ar'], 'شاشة')} · على الويب'),
                      ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _proposalCard(Map<String, dynamic> p) {
    final canWrite = _agent['can_write'] == true;
    final details = _maps(p['details']);
    final expiresAt = DateTime.tryParse(textOr(p['expires_at'], ''));
    final expired = textOr(p['status'], '').toUpperCase() ==
            'EXPIRED' ||
        (expiresAt != null && expiresAt.isBefore(DateTime.now()));
    final statusLabel = expired
        ? 'انتهت صلاحية هذا الاقتراح'
        : textOr(p['status_label_ar'], 'بانتظار تأكيدك');
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: expired ? BrandColors.slate50 : Colors.white,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(
            color: expired
                ? BrandColors.slate200
                : const Color(0xFFFDE68A)),
        boxShadow: expired
            ? null
            : [
                BoxShadow(
                  color: BrandColors.navy900.withValues(alpha: 0.06),
                  blurRadius: 18,
                  offset: const Offset(0, 8),
                ),
              ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: expired
                      ? BrandColors.slate100
                      : BrandColors.amber50,
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Icon(
                  expired
                      ? Icons.hourglass_disabled_outlined
                      : Icons.fact_check_outlined,
                  color: expired
                      ? BrandColors.slate500
                      : BrandColors.amber700,
                  size: 20,
                ),
              ),
              const SizedBox(width: 11),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      textOr(p['tool_label_ar'], 'اقتراح من الوكيل'),
                      style: const TextStyle(
                          color: BrandColors.navy900,
                          fontSize: 15,
                          fontWeight: FontWeight.w900),
                    ),
                    const SizedBox(height: 3),
                    Text(statusLabel,
                        style: TextStyle(
                            color: expired
                                ? BrandColors.slate500
                                : BrandColors.amber700,
                            fontSize: 12,
                            fontWeight: FontWeight.w800)),
                  ],
                ),
              ),
              if (p['is_financial'] == true)
                _chip('عملية مالية', BrandColors.blue100,
                    BrandColors.blue700),
              if (p['is_external'] == true)
                _chip('إرسال خارجي', BrandColors.amber50,
                    BrandColors.amber700),
            ],
          ),
          if (hasText(p['summary_ar'])) ...[
            const SizedBox(height: 12),
            Text(textOr(p['summary_ar']),
                style: const TextStyle(
                    color: BrandColors.slate700,
                    fontSize: 13,
                    height: 1.7)),
          ],
          if (details.isNotEmpty) ...[
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: BrandColors.slate50,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: BrandColors.slate200),
              ),
              child: Column(
                children: [
                  for (var i = 0; i < details.length; i++) ...[
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        SizedBox(
                          width: 92,
                          child: Text(
                            textOr(details[i]['label'], 'تفاصيل'),
                            style: const TextStyle(
                                color: BrandColors.slate500,
                                fontSize: 12,
                                fontWeight: FontWeight.w800,
                                height: 1.5),
                          ),
                        ),
                        Expanded(
                          child: Text(
                            textOr(details[i]['value']),
                            style: const TextStyle(
                                color: BrandColors.navy900,
                                fontSize: 12.5,
                                height: 1.6,
                                fontWeight: FontWeight.w600),
                          ),
                        ),
                      ],
                    ),
                    if (i != details.length - 1)
                      const Divider(height: 16),
                  ],
                ],
              ),
            ),
          ],
          if (hasText(p['amount_readable'])) ...[
            const SizedBox(height: 10),
            Row(
              children: [
                const Icon(Icons.payments_outlined,
                    size: 17, color: BrandColors.emerald700),
                const SizedBox(width: 6),
                Expanded(
                  child: Text('المبلغ: ${textOr(p['amount_readable'])}',
                      style: const TextStyle(
                          color: BrandColors.navy900,
                          fontWeight: FontWeight.w800)),
                ),
              ],
            ),
          ],
          const SizedBox(height: 10),
          Text(
            expired
                ? 'مرّ أكثر من 24 ساعة على إنشاء الاقتراح، لذلك لا يمكن '
                    'تأكيده أو تنفيذه. اطلب من الوكيل إنشاء اقتراح جديد '
                    'إذا ما زلت تحتاجه.'
                : canWrite
                    ? 'راجع التفاصيل جيدًا. لن يُنفَّذ شيء قبل ضغط '
                        '«تأكيد ونفّذ» ثم تأكيد الملخص.'
                    : 'عندك صلاحية المحادثة فقط — التنفيذ يحتاج صلاحية '
                        'كتابة الوكيل من مدير الشركة.',
            style: const TextStyle(
                color: BrandColors.slate500,
                fontSize: 11.5,
                height: 1.65),
          ),
          if (!expired) ...[
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: FilledButton.icon(
                    onPressed:
                        canWrite ? () => _confirmProposal(p) : null,
                    icon: const Icon(Icons.check_circle_outline),
                    label: const Text('تأكيد ونفّذ'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: () => _cancelProposal(p),
                    icon: const Icon(Icons.cancel_outlined),
                    label: const Text('إلغاء الاقتراح'),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }

}
