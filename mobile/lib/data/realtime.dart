// MARSOUD-MOBILE-REALTIME-01 (Abdelhamid 2026-12-18) — central
// surface invalidation + smart changes polling (plan items
// أ1/ج1/ج2). One vocabulary of surfaces; every successful write
// (via ApiClient.onWrite), every foreground push and every
// /api/v1/changes poll bumps the affected surfaces, and screens
// watch their surface version instead of refetching blindly on
// return. «جديد» marks let a busy user keep reading: the screen
// is never yanked from under a scroll/typing user.
import 'dart:async';
import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'realtime_surfaces.dart';

/// Surface keys (plan أ1). Cache surface names in offline.dart
/// share most of these; detail caches are `<surface>_<id>`.
class Surface {
  static const tasks = 'tasks';
  static const leads = 'leads';
  static const customers = 'customers';
  static const invoices = 'invoices';
  static const contracts = 'contracts';
  static const whatsapp = 'whatsapp';
  static const approvals = 'approvals';
  static const myDay = 'my_day';
  static const badges = 'badges';
  static const notifications = 'notifications';
  static const meetings = 'meetings';
  static const projects = 'projects';
  static const support = 'support';
  static const archive = 'archive';
  static const dailyReports = 'daily_reports';
  static const requests = 'requests';
  static const custody = 'custody';
  static const items = 'items';
  static const files = 'files';
  static const activity = 'activity';
  static const attendance = 'attendance';
  static const schedule = 'schedule';
  static const agents = 'agents';
  static const crm = 'crm';
  static const home = 'home';

  static const all = <String>{
    tasks,
    leads,
    customers,
    invoices,
    contracts,
    whatsapp,
    approvals,
    myDay,
    badges,
    notifications,
    meetings,
    projects,
    support,
    archive,
    dailyReports,
    requests,
    custody,
    items,
    files,
    activity,
    attendance,
    schedule,
    agents,
    crm,
    home,
  };
}

/// MERGE INTEGRATION (2026-12-18) — one vocabulary across the
/// central layer, the screens-batch SurfaceBus, the backend
/// change feed and offline cache names. Legacy camelCase keys
/// map to canonical snake_case; composite surfaces expand to
/// the surfaces they summarise (home = يومي+badges, CRM hub
/// counts follow leads/customers).
Set<String> canonicalSurfaces(Iterable<String> surfaces) {
  const aliases = <String, String>{
    'myDay': Surface.myDay,
    'dailyReports': Surface.dailyReports,
  };
  final out = <String>{};
  for (final raw in surfaces) {
    final s = aliases[raw] ?? raw;
    if (!Surface.all.contains(s)) continue;
    out.add(s);
    if (s == Surface.home) {
      out.addAll([Surface.myDay, Surface.badges]);
    }
    if (s == Surface.customers || s == Surface.leads) {
      out.add(Surface.crm);
    }
  }
  return out;
}

/// True while a SurfaceBus bump is being forwarded into the
/// central layer, so the central echo does not fire local
/// listeners a second time for the same write.
bool _bridgingFromBus = false;

class SurfaceState {
  final Map<String, int> versions;
  final Set<String> newSurfaces;
  final Map<String, int> badges;
  const SurfaceState({
    this.versions = const {},
    this.newSurfaces = const {},
    this.badges = const {},
  });
  int versionOf(String s) => versions[s] ?? 0;
  bool hasNew(String s) => newSurfaces.contains(s);
}

class SurfaceNotifier extends StateNotifier<SurfaceState> {
  SurfaceNotifier() : super(const SurfaceState());

  /// Bump versions so watchers refetch in background (stale data
  /// stays on screen meanwhile — SWR). Also clears «جديد».
  void bump(Iterable<String> surfaces) {
    final set = canonicalSurfaces(surfaces);
    if (set.isEmpty) return;
    final versions = {...state.versions};
    for (final s in set) {
      versions[s] = (versions[s] ?? 0) + 1;
    }
    state = SurfaceState(
      versions: versions,
      newSurfaces: state.newSurfaces.difference(set),
      badges: state.badges,
    );
    // Echo into the screens-batch bus so its listeners (local
    // merge / silent reload) react to write-hook, push, poll
    // and resume bumps too — one system, both directions.
    if (!_bridgingFromBus) {
      SurfaceBus.instance.bumpFromCentral(set);
    }
  }

  /// Mark «جديد» without refetching (user is scrolling/typing).
  void markNew(Iterable<String> surfaces) {
    final set = canonicalSurfaces(surfaces);
    if (set.isEmpty || set.every(state.newSurfaces.contains)) return;
    state = SurfaceState(
      versions: state.versions,
      newSurfaces: {...state.newSurfaces, ...set},
      badges: state.badges,
    );
  }

  void setBadges(Map<String, int> badges) {
    if (badges.isEmpty) return;
    state = SurfaceState(
      versions: state.versions,
      newSurfaces: state.newSurfaces,
      badges: {...state.badges, ...badges},
    );
  }

  void reset() => state = const SurfaceState();
}

final surfaceProvider = StateNotifierProvider<SurfaceNotifier, SurfaceState>(
    (ref) => SurfaceNotifier());

/// MERGE INTEGRATION (2026-12-18) — forwards every screens-batch
/// bumpSurfaces() into the central surfaceProvider. Watched by
/// the home shell for the whole logged-in session; disposing it
/// (logout) detaches the bridge.
final surfaceBusBridgeProvider = Provider<void>((ref) {
  SurfaceBus.onBump = (keys) {
    _bridgingFromBus = true;
    try {
      ref.read(surfaceProvider.notifier).bump(keys);
    } finally {
      _bridgingFromBus = false;
    }
  };
  ref.onDispose(() => SurfaceBus.onBump = null);
});

/// Watch one surface's version inside a provider/screen.
int watchSurface(Ref ref, String surface) =>
    ref.watch(surfaceProvider.select((s) => s.versionOf(surface)));

/// Live provider with a short grace period instead of instant
/// autoDispose (plan أ1/ب1): tab data survives quick detours,
/// then disposes so nothing stale lives forever.
extension KeepAliveFor on Ref {
  void keepAliveFor([Duration ttl = const Duration(seconds: 90)]) {
    final link = keepAlive();
    Timer? timer;
    onCancel(() {
      timer?.cancel();
      timer = Timer(ttl, link.close);
    });
    onResume(() => timer?.cancel());
    onDispose(() => timer?.cancel());
  }
}

/// Which surfaces a successful write to [path] invalidates.
/// Central so screens never forget (plan أ1/أ5/أ6 spirit for the
/// write side); unknown writes still refresh badges + يومي.
Set<String> surfacesForWritePath(String path) {
  final p = path.toLowerCase();
  final out = <String>{Surface.badges, Surface.myDay};
  bool has(String s) => p.contains(s);
  if (has('/tasks') || has('/me/tasks')) out.add(Surface.tasks);
  if (has('/leads')) {
    out.addAll([Surface.leads, Surface.crm, Surface.customers]);
  }
  if (has('/customers')) out.addAll([Surface.customers, Surface.crm]);
  if (has('/invoices')) out.add(Surface.invoices);
  if (has('/contracts')) {
    out.addAll([Surface.contracts, Surface.invoices, Surface.tasks]);
  }
  if (has('/whatsapp')) out.addAll([Surface.whatsapp, Surface.leads]);
  if (has('/approvals') || has('/requests')) {
    out.addAll([Surface.approvals, Surface.requests]);
  }
  if (has('/notifications')) out.add(Surface.notifications);
  if (has('/meetings')) out.addAll([Surface.meetings, Surface.leads]);
  if (has('/projects')) out.addAll([Surface.projects, Surface.tasks]);
  if (has('/support')) out.add(Surface.support);
  if (has('/archive')) out.addAll([Surface.archive, Surface.tasks]);
  if (has('/daily-reports') || has('/daily_reports')) {
    out.add(Surface.dailyReports);
  }
  if (has('/custody')) out.add(Surface.custody);
  if (has('/items')) out.add(Surface.items);
  if (has('/files') || has('/documents')) out.add(Surface.files);
  if (has('/attendance')) out.add(Surface.attendance);
  if (has('/schedules')) out.add(Surface.schedule);
  if (has('/agents') || has('/agent')) {
    // أ6: an executed proposal can touch anything.
    out.addAll([
      Surface.agents,
      Surface.tasks,
      Surface.leads,
      Surface.invoices,
      Surface.whatsapp,
    ]);
  }
  if (has('/offline/actions')) {
    out.addAll([Surface.tasks, Surface.whatsapp]);
  }
  return out;
}

/// Push kind/link → surfaces (plan ج1). Kinds are server codes;
/// unknown kinds still refresh notifications + badges + يومي.
Set<String> surfacesForPush(String? kind, String? link) {
  final k = (kind ?? '').toUpperCase();
  final l = (link ?? '').toLowerCase();
  final out = <String>{
    Surface.notifications,
    Surface.badges,
    Surface.myDay,
  };
  if (k.contains('TASK') || l.startsWith('/tasks')) {
    out.add(Surface.tasks);
  }
  if (k.contains('LEAD') || l.startsWith('/leads')) {
    out.addAll([Surface.leads, Surface.crm]);
  }
  if (k.contains('WHATSAPP') ||
      k.contains('WA_') ||
      l.startsWith('/whatsapp')) {
    out.add(Surface.whatsapp);
  }
  if (k.contains('INVOICE') || l.startsWith('/invoices')) {
    out.add(Surface.invoices);
  }
  if (k.contains('CONTRACT') || l.startsWith('/contracts')) {
    out.add(Surface.contracts);
  }
  if (k.contains('APPROVAL') ||
      k.contains('REQUEST') ||
      l.startsWith('/approvals')) {
    out.addAll([Surface.approvals, Surface.requests]);
  }
  if (k.contains('MEETING') || l.startsWith('/meetings')) {
    out.add(Surface.meetings);
  }
  if (k.contains('CUSTOMER') || l.startsWith('/customers')) {
    out.add(Surface.customers);
  }
  if (k.contains('SUPPORT') || l.startsWith('/support')) {
    out.add(Surface.support);
  }
  if (k.contains('DAILY') ||
      k.contains('REPORT') ||
      l.startsWith('/daily')) {
    out.add(Surface.dailyReports);
  }
  // MARSOUD-PUSH-COMPLETE-01 — new/expanded push sources.
  if (k.contains('ATTENDANCE') || l.startsWith('/attendance')) {
    out.add(Surface.attendance);
  }
  if (l.startsWith('/custody')) out.add(Surface.custody);
  if (k.contains('PROJECT') || l.startsWith('/projects')) {
    out.add(Surface.projects);
  }
  if (k.contains('MENTION')) out.add(Surface.tasks);
  return out;
}

/// One change row from GET /api/v1/changes → surface. Accepts
/// the plan contract plus tolerant variants (entity/type/
/// surface fields, singular/plural names) so the app degrades
/// gracefully while the backend lands.
String? surfaceForChange(Map<String, dynamic> row) {
  final raw =
      '${row['surface'] ?? row['entity'] ?? row['entity_type'] ?? row['type'] ?? row['kind'] ?? ''}'
          .trim()
          .toLowerCase();
  if (raw.isEmpty) return null;
  const aliases = <String, String>{
    'task': Surface.tasks,
    'tasks': Surface.tasks,
    'lead': Surface.leads,
    'leads': Surface.leads,
    'customer': Surface.customers,
    'customers': Surface.customers,
    'invoice': Surface.invoices,
    'invoices': Surface.invoices,
    'contract': Surface.contracts,
    'contracts': Surface.contracts,
    'whatsapp': Surface.whatsapp,
    'whatsapp_conversation': Surface.whatsapp,
    'conversation': Surface.whatsapp,
    'approval': Surface.approvals,
    'approvals': Surface.approvals,
    'notification': Surface.notifications,
    'notifications': Surface.notifications,
    'meeting': Surface.meetings,
    'meetings': Surface.meetings,
    'project': Surface.projects,
    'projects': Surface.projects,
    'my_day': Surface.myDay,
    'myday': Surface.myDay,
    'badge': Surface.badges,
    'badges': Surface.badges,
    'support': Surface.support,
    'ticket': Surface.support,
    'daily_report': Surface.dailyReports,
    'daily_reports': Surface.dailyReports,
    'request': Surface.requests,
    'requests': Surface.requests,
    'custody': Surface.custody,
    'item': Surface.items,
    'items': Surface.items,
    'file': Surface.files,
    'files': Surface.files,
    'document': Surface.files,
    'attendance': Surface.attendance,
    'schedule': Surface.schedule,
    'agent': Surface.agents,
  };
  return aliases[raw] ?? (Surface.all.contains(raw) ? raw : null);
}

class ChangesResult {
  final String? cursor;
  final String? etag;
  final Set<String> surfaces;
  final Map<String, int> badges;
  final bool notModified;
  final bool unavailable;
  const ChangesResult({
    this.cursor,
    this.etag,
    this.surfaces = const {},
    this.badges = const {},
    this.notModified = false,
    this.unavailable = false,
  });
}

ChangesResult parseChangesPayload(
    Map<String, dynamic> data, String? etagHeader) {
  final surfaces = <String>{};
  final rawList = data['changes'] ?? data['items'] ?? data['events'];
  if (rawList is List) {
    for (final row in rawList) {
      if (row is Map) {
        final s = surfaceForChange(row.cast<String, dynamic>());
        if (s != null) surfaces.add(s);
      } else if (row is String) {
        final s = surfaceForChange({'surface': row});
        if (s != null) surfaces.add(s);
      }
    }
  }
  final rawSurfaces = data['surfaces'];
  if (rawSurfaces is List) {
    for (final row in rawSurfaces) {
      final s = surfaceForChange({'surface': '$row'});
      if (s != null) surfaces.add(s);
    }
  }
  if (surfaces.isNotEmpty) {
    surfaces.addAll([Surface.badges, Surface.myDay]);
  }
  final badges = <String, int>{};
  final rawBadges = data['badges'];
  if (rawBadges is Map) {
    for (final e in rawBadges.entries) {
      final v = (e.value as num?)?.toInt();
      if (v != null) badges['${e.key}'] = v;
    }
  }
  final cursor =
      data['cursor'] ?? data['next_cursor'] ?? data['next'] ?? data['since'];
  return ChangesResult(
    cursor: cursor?.toString(),
    etag: etagHeader ?? data['etag']?.toString(),
    surfaces: surfaces,
    badges: badges,
  );
}

/// Poll cadence (plan ج2): 15–30s while active, adaptive
/// back-off to 60s when polls keep coming back empty, jitter
/// so a fleet of phones never stampedes in lockstep.
Duration pollInterval({required int idlePolls, Random? random}) {
  final r = random ?? Random();
  final base = idlePolls >= 6
      ? 60
      : idlePolls >= 3
          ? 40
          : 20;
  final jitter = r.nextInt(11) - 5; // ±5s
  return Duration(seconds: max(15, base + jitter));
}

/// The single foreground changes poller (plan ج2). Owned by the
/// home shell: started on login/resume, stopped in background.
/// A missing endpoint (404/501 while the backend ships) backs
/// off hard and never surfaces an error to the user.
class ChangesPoller {
  final ApiClient _api;
  final void Function(Set<String> surfaces) onSurfaces;
  final void Function(Map<String, int> badges) onBadges;
  ChangesPoller(this._api, {required this.onSurfaces, required this.onBadges});

  Timer? _timer;
  bool _running = false;
  bool _inFlight = false;
  bool _primed = false;
  int _idlePolls = 0;
  int _unavailablePolls = 0;
  String? _cursor;
  String? _etag;

  bool get running => _running;

  void start() {
    if (_running) return;
    _running = true;
    _schedule(const Duration(seconds: 2));
  }

  void stop() {
    _running = false;
    _timer?.cancel();
    _timer = null;
  }

  /// Poll now (resume / push arrived / write succeeded).
  void poke() {
    if (!_running) return;
    _idlePolls = 0;
    _schedule(const Duration(milliseconds: 600));
  }

  void _schedule(Duration d) {
    _timer?.cancel();
    if (!_running) return;
    _timer = Timer(d, _tick);
  }

  Future<void> _tick() async {
    if (!_running || _inFlight) return;
    _inFlight = true;
    var next = pollInterval(idlePolls: _idlePolls);
    try {
      final result = await _api.getChanges(since: _cursor, etag: _etag);
      if (result.unavailable) {
        _unavailablePolls++;
        // Endpoint not there yet: check rarely, stay silent.
        next = Duration(seconds: min(300, 60 * _unavailablePolls));
      } else {
        _unavailablePolls = 0;
        if (result.cursor != null && result.cursor!.isNotEmpty) {
          _cursor = result.cursor;
        }
        if (result.etag != null && result.etag!.isNotEmpty) {
          _etag = result.etag;
        }
        if (!_primed) {
          // First poll only establishes the cursor — history
          // must not flood the user with «جديد» marks.
          _primed = true;
        } else if (result.surfaces.isNotEmpty) {
          _idlePolls = 0;
          onSurfaces(result.surfaces);
        } else {
          _idlePolls++;
        }
        if (result.badges.isNotEmpty) onBadges(result.badges);
      }
    } catch (_) {
      // Network hiccup: keep cadence, never bother the user.
      _idlePolls++;
    } finally {
      _inFlight = false;
      if (_running) _schedule(next);
    }
  }
}
