// MARSOUD-MOBILE-REALTIME-SCREENS-01 (Abdelhamid 2026-12-18) —
// surface keys + a tiny invalidation bus for the screens batch.
//
// Coordination note: the central invalidation/SWR/tab-keep-alive
// layer is being built in a parallel branch. This file is the
// deliberately small, mergeable interface this batch uses: the
// SAME surface keys named in the realtime plan (tasks, leads,
// customers, invoices, contracts, whatsapp, approvals, myDay,
// badges, notifications) plus the personal surfaces this batch
// writes to. When the central layer lands, `bumpSurfaces` maps
// 1:1 onto its invalidate(keys) and listeners map onto its
// providers — no screen logic changes.
//
// Rule used by every write in this batch: merge the server
// response into the visible screen immediately (optimistically
// when safely reversible), then bump the affected surfaces so
// lists/badges/«يومي» under or beside it are never stale. No
// POST-then-full-GET round trip.
import 'package:flutter/foundation.dart';

/// Surface keys (plan أ1 naming, verbatim where the plan names
/// them).
abstract final class Surfaces {
  static const tasks = 'tasks';
  static const leads = 'leads';
  static const customers = 'customers';
  static const invoices = 'invoices';
  static const contracts = 'contracts';
  static const whatsapp = 'whatsapp';
  static const approvals = 'approvals';
  static const myDay = 'myDay';
  static const badges = 'badges';
  static const notifications = 'notifications';
  // Personal / secondary surfaces written by this batch.
  static const attendance = 'attendance';
  static const custody = 'custody';
  static const meetings = 'meetings';
  static const schedule = 'schedule';
  static const archive = 'archive';
  static const dailyReports = 'dailyReports';
  static const support = 'support';
  static const agents = 'agents';
  static const home = 'home';
}

/// Minimal pub/sub: each surface has a version counter; bumping
/// notifies only that surface's listeners.
class SurfaceBus {
  SurfaceBus._();
  static final SurfaceBus instance = SurfaceBus._();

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
  /// screen itself already shows the merged result.
  void bump(Iterable<String> keys,
      {Map<String, dynamic>? detail}) {
    for (final k in keys) {
      _lastDetail[k] = detail;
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
