// MARSOUD-MOBILE-REALTIME-SCREENS-01 (Abdelhamid 2026-12-18) —
// surface keys + a tiny invalidation bus for the screens batch.
//
// MERGE INTEGRATION (2026-12-18): this bus and the central
// Riverpod layer in realtime.dart are now ONE system, not two.
// - Keys are canonical and identical on both sides (my_day /
//   daily_reports, matching the backend change feed and the
//   offline cache surface names).
// - bumpSurfaces() notifies local listeners (with the merged-row
//   detail payload) AND, through [SurfaceBus.onBump] registered
//   by realtime.dart's surfaceBusBridgeProvider, bumps the
//   central surfaceProvider — so providers watching a surface
//   refetch and «جديد»/badges stay consistent.
// - A central bump (write hook, foreground push, /changes poll,
//   resume) echoes back into this bus via bumpFromCentral(), so
//   screens listening here refresh/merge too. A re-entrancy
//   guard in realtime.dart stops the echo looping or firing
//   local listeners twice for one write.
//
// Rule used by every write: merge the server response into the
// visible screen immediately (optimistically when safely
// reversible), then bump the affected surfaces so lists/badges/
// «يومي» under or beside it are never stale. No POST-then-full-
// GET round trip.
import 'package:flutter/foundation.dart';

/// Surface keys — canonical values shared with realtime.dart's
/// Surface, the backend change feed and offline cache names.
abstract final class Surfaces {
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
  // Personal / secondary surfaces written by this batch.
  static const attendance = 'attendance';
  static const custody = 'custody';
  static const meetings = 'meetings';
  static const schedule = 'schedule';
  static const archive = 'archive';
  static const dailyReports = 'daily_reports';
  static const support = 'support';
  static const agents = 'agents';
  static const home = 'home';
  static const crm = 'crm';
}

/// Minimal pub/sub: each surface has a version counter; bumping
/// notifies only that surface's listeners.
class SurfaceBus {
  SurfaceBus._();
  static final SurfaceBus instance = SurfaceBus._();

  /// Bridge into the central layer (realtime.dart). Set by
  /// surfaceBusBridgeProvider while the shell is alive; null
  /// before login, when local listeners are all that exist.
  static void Function(Set<String> keys)? onBump;

  final Map<String, ValueNotifier<int>> _versions = {};
  final Map<String, Map<String, dynamic>?> _lastDetail = {};

  /// Optional payload of the last bump (e.g. the merged invoice
  /// brief or a deleted customer id) so a list underneath can
  /// update its row locally instead of refetching.
  Map<String, dynamic>? lastDetail(String key) => _lastDetail[key];

  ValueNotifier<int> _of(String key) =>
      _versions.putIfAbsent(key, () => ValueNotifier<int>(0));

  int versionOf(String key) => _of(key).value;

  /// Mark surfaces changed after a successful (or optimistic)
  /// write. Listeners refresh silently / merge; the writing
  /// screen itself already shows the merged result. Also bumps
  /// the central surfaceProvider through the bridge.
  void bump(Iterable<String> keys,
      {Map<String, dynamic>? detail}) {
    final set = keys.toSet();
    for (final k in set) {
      _lastDetail[k] = detail;
      final v = _of(k);
      v.value = v.value + 1;
    }
    onBump?.call(set);
  }

  /// Echo of a central bump (write hook / push / changes poll /
  /// resume) into local listeners. No detail payload: listeners
  /// fall back to a silent reload. Never re-enters the bridge.
  void bumpFromCentral(Iterable<String> keys) {
    for (final k in keys) {
      _lastDetail[k] = null;
      final v = _of(k);
      v.value = v.value + 1;
    }
  }

  /// Listen to one surface; returns a dispose callback.
  VoidCallback listen(String key, VoidCallback onBump) {
    final v = _of(key);
    var seen = v.value;
    void handler() {
      if (v.value != seen) {
        seen = v.value;
        onBump();
      }
    }

    v.addListener(handler);
    return () => v.removeListener(handler);
  }
}

/// Shorthand used at write sites.
void bumpSurfaces(Iterable<String> keys,
        {Map<String, dynamic>? detail}) =>
    SurfaceBus.instance.bump(keys, detail: detail);
